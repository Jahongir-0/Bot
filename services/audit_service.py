"""Qattiq tekshiruv: nakrutka (soxta) guruhlar va ko'p akkauntdan foydalanuvchilarni aniqlash.

MUHIM CHEKLOV: Telegram Bot API foydalanuvchining telefon raqami, IP manzili yoki qurilmasini
BERMAYDI. Shuning uchun "bitta odam — bir nechta akkaunt" bevosita aniqlanmaydi; uning o'rniga
XATTI-HARAKATLAR bo'yicha dalillar (karta/coin oqimi, referal zanjiri, bir vaqtda ochilgan akkauntlar,
bir xil nomlar, bir xil guruhlar, kunlik bonusni bir vaqtda olish) to'planadi va ball beriladi.
Natija — 100% isbot emas, balki adminga tekshirish uchun SHUBHALI ro'yxat.
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import get_settings
from models.base import ensure_utc, utcnow
from models.group import Group, GroupDayActivity, GroupMember, active_group_conditions
from models.market import PendingTransfer
from models.schedule import ActiveDrop
from models.transaction import CoinTransaction, DailyReward
from models.user import User
from services.fraud_guard_service import _SPAM_TITLE
from services.settings_service import SettingsService

logger = logging.getLogger(__name__)

GROUP_AUDIT_KEY = "group_audit_cache"
USER_AUDIT_KEY = "user_audit_cache"


def _today() -> date:
    return datetime.now(ZoneInfo(get_settings().timezone)).date()


# =====================================================================================
# GURUHLAR
# =====================================================================================
class GroupAuditService:
    @staticmethod
    def verdict(score: int) -> Tuple[str, str]:
        if score >= 60:
            return "🔴", "nakrutka ehtimoli yuqori"
        if score >= 30:
            return "🟡", "shubhali"
        return "🟢", "sog‘lom"

    @staticmethod
    async def _tracking_days(session: AsyncSession) -> int:
        first = (await session.execute(select(func.min(GroupDayActivity.day)))).scalar_one_or_none()
        if first is None:
            return 0
        return max(0, (_today() - first).days + 1)

    @staticmethod
    async def audit_group(
        session: AsyncSession,
        group: Group,
        days: int = 7,
        live: Optional[dict] = None,
        tracking_days: int = 0,
    ) -> Dict[str, Any]:
        """Bitta guruh uchun ko'rsatkichlar va shubha bali. `live` = Telegramdan olingan jonli ma'lumot."""
        since_day = _today() - timedelta(days=days - 1)
        yesterday = _today() - timedelta(days=1)

        act_rows = (
            await session.execute(
                select(
                    GroupDayActivity.user_id,
                    func.sum(GroupDayActivity.msgs),
                    func.sum(GroupDayActivity.bot_actions),
                    func.max(GroupDayActivity.day),
                )
                .where(GroupDayActivity.group_id == group.id, GroupDayActivity.day >= since_day)
                .group_by(GroupDayActivity.user_id)
            )
        ).all()
        writers = {int(uid) for uid, msgs, _a, _d in act_rows if int(msgs or 0) > 0}
        total_msgs = sum(int(m or 0) for _u, m, _a, _d in act_rows)
        bot_users: Set[int] = {int(uid) for uid, _m, acts, _d in act_rows if int(acts or 0) > 0}
        writers_1d = int(
            (
                await session.execute(
                    select(func.count(func.distinct(GroupDayActivity.user_id))).where(
                        GroupDayActivity.group_id == group.id,
                        GroupDayActivity.day >= _today(),
                        GroupDayActivity.msgs > 0,
                    )
                )
            ).scalar_one()
            or 0
        )

        since_dt = utcnow() - timedelta(days=days)
        drop_rows = (
            await session.execute(
                select(ActiveDrop.is_claimed, ActiveDrop.claimed_by_user_id, ActiveDrop.claimed_at, ActiveDrop.created_at)
                .where(ActiveDrop.group_id == group.id, ActiveDrop.created_at >= since_dt)
            )
        ).all()
        drops_sent = len(drop_rows)
        claimers: Dict[int, int] = defaultdict(int)
        fast_claims = 0
        for is_claimed, uid, claimed_at, created_at in drop_rows:
            if is_claimed and uid:
                claimers[int(uid)] += 1
                try:
                    if claimed_at and created_at and (ensure_utc(claimed_at) - ensure_utc(created_at)).total_seconds() <= 2:
                        fast_claims += 1
                except Exception:
                    pass
        claimed = sum(claimers.values())
        bot_users |= set(claimers.keys())
        top_share = (max(claimers.values()) / claimed) if claimed else 0.0
        top2_share = (sum(sorted(claimers.values(), reverse=True)[:2]) / claimed) if claimed else 0.0

        members_total = members_real = None
        can_write: Optional[bool] = None
        if live:
            members_total = live.get("total")
            members_real = live.get("real")
            can_write = live.get("can_write")
        if members_real is None:
            members_real = group.member_count
        members = int(members_real or 0)

        reasons: List[str] = []
        score = 0
        have_data = tracking_days >= 2
        if members >= 20 and have_data:
            if not writers:
                score += 40
                reasons.append(f"{days} kunda hech kim yozmagan (a’zo: {members})")
            else:
                ratio = len(writers) / max(1, members)
                if members >= 100 and ratio < 0.02:
                    score += 30
                    reasons.append(f"faol yozuvchilar juda kam: {len(writers)}/{members} ({ratio * 100:.1f}%)")
                elif members >= 50 and ratio < 0.05:
                    score += 15
                    reasons.append(f"faol yozuvchilar kam: {len(writers)}/{members} ({ratio * 100:.1f}%)")
        if members >= 50 and have_data and len(bot_users) <= 1:
            score += 15
            reasons.append(f"botdan deyarli hech kim foydalanmaydi ({len(bot_users)} kishi)")
        if can_write is False:
            score += 35
            reasons.append("a’zolar guruhda yoza olmaydi (yozish taqiqlangan)")
        if claimed >= 5 and top_share >= 0.7:
            score += 25
            reasons.append(f"kartalarning {top_share * 100:.0f}% ini bitta akkaunt oladi")
        elif claimed >= 6 and top2_share >= 0.85:
            score += 15
            reasons.append(f"kartalarning {top2_share * 100:.0f}% ini 2 akkaunt oladi")
        if claimed >= 3 and len(writers) <= 1 and have_data:
            score += 20
            reasons.append("karta olinadi, lekin guruhda yozuvchi yo‘q")
        if claimed >= 5 and fast_claims * 100 >= claimed * 60:
            score += 10
            reasons.append(f"kartalarning {fast_claims}/{claimed} tasi ≤2 soniyada olingan (avtomat?)")
        if _SPAM_TITLE.search(group.title or ""):
            score += 20
            reasons.append("guruh nomida «obuna/nakrutka» belgisi")
        if group.added_by_user_id:
            recent_added = int(
                (
                    await session.execute(
                        select(func.count(Group.id)).where(
                            Group.added_by_user_id == group.added_by_user_id,
                            Group.created_at >= utcnow() - timedelta(days=7),
                        )
                    )
                ).scalar_one()
                or 0
            )
            if recent_added >= 4:
                score += 10
                reasons.append(f"qo‘shgan odam 7 kunda {recent_added} ta guruh qo‘shgan")
        score = min(100, score)
        emoji, label = GroupAuditService.verdict(score)
        return {
            "gid": group.id,
            "chat_id": group.telegram_chat_id,
            "title": group.title,
            "username": group.username,
            "members": members,
            "members_total": members_total,
            "writers_7d": len(writers),
            "writers_1d": writers_1d,
            "msgs_per_day": round(total_msgs / max(1, days), 1),
            "bot_users": len(bot_users),
            "drops": drops_sent,
            "claimed": claimed,
            "claimers": len(claimers),
            "top_share": round(top_share, 2),
            "can_write": can_write,
            "score": score,
            "emoji": emoji,
            "label": label,
            "reasons": reasons,
            "have_data": have_data,
            "added_by": group.added_by_user_id,
        }

    @staticmethod
    async def run_audit(bot, session: AsyncSession, days: int = 7, live: bool = True, limit: int = 400) -> Dict[str, Any]:
        """Barcha FAOL guruhlarni tekshiradi (chiqib ketganlar kirmaydi). Natija keshga ham yoziladi."""
        from services.group_policy_service import GroupPolicyService

        groups = (
            await session.execute(
                select(Group).where(*active_group_conditions()).order_by(func.coalesce(Group.member_count, 0).desc()).limit(limit)
            )
        ).scalars().all()
        tracking_days = await GroupAuditService._tracking_days(session)
        rows: List[Dict[str, Any]] = []
        for g in groups:
            info = None
            if live and bot is not None:
                info = {}
                stats = await GroupPolicyService.fetch_member_stats(bot, g.telegram_chat_id)
                if stats is not None:
                    info["total"], info["real"] = stats.total, stats.real
                    g.member_count = int(stats.real)
                    g.member_count_updated_at = utcnow()
                try:
                    chat = await bot.get_chat(g.telegram_chat_id)
                    perms = getattr(chat, "permissions", None)
                    if perms is not None and getattr(perms, "can_send_messages", None) is not None:
                        info["can_write"] = bool(perms.can_send_messages)
                except Exception as exc:
                    logger.debug("get_chat(%s) bo'lmadi: %s", g.telegram_chat_id, exc)
                await asyncio.sleep(0.06)  # Telegram limitlariga hurmat
            rows.append(await GroupAuditService.audit_group(session, g, days=days, live=info, tracking_days=tracking_days))
        rows.sort(key=lambda r: (-r["score"], -r["members"]))
        result = {
            "at": utcnow().isoformat(),
            "days": days,
            "tracking_days": tracking_days,
            "live": bool(live),
            "rows": rows,
        }
        await SettingsService.set_value(session, GROUP_AUDIT_KEY, result)
        return result

    @staticmethod
    async def get_cached(session: AsyncSession) -> Optional[Dict[str, Any]]:
        raw = await SettingsService.get_value(session, GROUP_AUDIT_KEY, None)
        return raw if isinstance(raw, dict) and raw.get("rows") is not None else None


# =====================================================================================
# FOYDALANUVCHILAR: ko'p akkaunt
# =====================================================================================
_DIGITS = re.compile(r"[\d_\.\-\s]+")


def _base_name(username: Optional[str]) -> str:
    return _DIGITS.sub("", (username or "").lower())


class _DSU:
    def __init__(self) -> None:
        self.p: Dict[int, int] = {}

    def find(self, x: int) -> int:
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


class UserAuditService:
    MIN_EDGE_SCORE = 3

    @staticmethod
    async def find_clusters(session: AsyncSession, days: int = 30, max_users: int = 30000) -> Dict[str, Any]:
        now = utcnow()
        since = now - timedelta(days=days)
        users = (
            await session.execute(
                select(User)
                .where((User.created_at >= since) | (User.last_activity >= since))
                .order_by(User.id.desc())
                .limit(max_users)
            )
        ).scalars().all()
        by_id: Dict[int, User] = {u.id: u for u in users}
        edges: Dict[Tuple[int, int], Dict[str, Any]] = {}

        def add(a: int, b: int, pts: int, why: str) -> None:
            if a == b or a not in by_id or b not in by_id:
                return
            k = (a, b) if a < b else (b, a)
            e = edges.setdefault(k, {"score": 0, "why": []})
            e["score"] += pts
            if why not in e["why"]:
                e["why"].append(why)

        # 1) Karta o'tkazmalari (sovg'a/sotuv) — eng kuchli dalil: akkauntlar orasida karta oqimi
        trf_rows = (
            await session.execute(
                select(PendingTransfer.from_user_id, PendingTransfer.to_user_id, func.count(PendingTransfer.id), func.max(PendingTransfer.price))
                .where(PendingTransfer.status == "completed", PendingTransfer.created_at >= since)
                .group_by(PendingTransfer.from_user_id, PendingTransfer.to_user_id)
            )
        ).all()
        for fr, to, n, mx in trf_rows:
            n = int(n or 0)
            if n >= 3:
                add(int(fr), int(to), 3, f"{n} ta karta o‘tkazgan")
            elif n >= 1:
                add(int(fr), int(to), 1, f"{n} ta karta o‘tkazgan")

        # 2) Coin sovg'alari
        gift_sum: Dict[Tuple[int, int], int] = defaultdict(int)
        gift_rows = (
            await session.execute(
                select(CoinTransaction.user_id, CoinTransaction.amount, CoinTransaction.meta)
                .where(CoinTransaction.tx_type == "coin_gift_sent", CoinTransaction.created_at >= since)
                .limit(50000)
            )
        ).all()
        for uid, amount, meta in gift_rows:
            try:
                to = int((meta or {}).get("to_user_id") or 0)
            except (TypeError, ValueError):
                continue
            if to:
                gift_sum[(int(uid), to)] += abs(int(amount or 0))
        for (fr, to), total in gift_sum.items():
            if total >= 5000:
                add(fr, to, 2, f"{total:,} coin sovg‘a qilgan")
            elif total > 0:
                add(fr, to, 1, f"{total:,} coin sovg‘a qilgan")

        # 3) Referal zanjiri: taklif qilingan akkaunt «o'lik» (deyarli faol emas) bo'lsa — referal ferma belgisi
        inviter_children: Dict[int, List[User]] = defaultdict(list)
        for u in users:
            if u.referred_by_id and u.referred_by_id in by_id:
                inviter_children[int(u.referred_by_id)].append(u)
        for inv, kids in inviter_children.items():
            dead = [k for k in kids if int(k.total_cards or 0) <= 2 and (ensure_utc(k.last_activity) - ensure_utc(k.created_at)) < timedelta(hours=6)]
            for k in kids:
                if k in dead:
                    add(inv, k.id, 2, "taklif qilgan akkaunt deyarli faol emas (referal ferma)")
                else:
                    add(inv, k.id, 1, "referal orqali kelgan")
            if len(kids) >= 5:
                span = max(ensure_utc(k.created_at) for k in kids) - min(ensure_utc(k.created_at) for k in kids)
                if span <= timedelta(hours=24):
                    for k in kids:
                        add(inv, k.id, 1, f"24 soatda {len(kids)} ta referal")

        # 4) Bir vaqtda ochilgan akkauntlar: Telegram ID yaqin + botga yaqin vaqtda kirgan (zaif dalil)
        ordered = sorted(users, key=lambda u: int(u.telegram_id))
        for a, b in zip(ordered, ordered[1:]):
            if abs(int(b.telegram_id) - int(a.telegram_id)) <= 150_000 and abs(
                (ensure_utc(b.created_at) - ensure_utc(a.created_at)).total_seconds()
            ) <= 3 * 3600:
                add(a.id, b.id, 1, "Telegram ID yaqin va bir vaqtda kirgan")

        # 5) Bir xil/o'xshash nomlar (user123, user124)
        buckets: Dict[str, List[User]] = defaultdict(list)
        for u in users:
            base = _base_name(u.username)
            if len(base) >= 4:
                buckets[base].append(u)
        for base, lst in buckets.items():
            if 2 <= len(lst) <= 8:
                for i in range(len(lst)):
                    for j in range(i + 1, len(lst)):
                        add(lst[i].id, lst[j].id, 2, f"o‘xshash username: «{base}…»")

        # 6) Nomzod juftliklar uchun qo'shimcha: umumiy guruhlar va kunlik bonusni bir vaqtda olish
        cand = sorted(edges.items(), key=lambda kv: -kv[1]["score"])[:4000]
        cand_users = {x for (a, b), _ in cand for x in (a, b)}
        if cand_users:
            gm_rows = (
                await session.execute(select(GroupMember.user_id, GroupMember.group_id).where(GroupMember.user_id.in_(cand_users)))
            ).all()
            groups_of: Dict[int, Set[int]] = defaultdict(set)
            for uid, gid in gm_rows:
                groups_of[int(uid)].add(int(gid))
            dr_rows = (
                await session.execute(
                    select(DailyReward.user_id, DailyReward.reward_date, DailyReward.created_at)
                    .where(DailyReward.user_id.in_(cand_users), DailyReward.created_at >= since)
                )
            ).all()
            claims_of: Dict[int, Dict[date, datetime]] = defaultdict(dict)
            for uid, d, t in dr_rows:
                claims_of[int(uid)][d] = ensure_utc(t)
            for (a, b), _e in cand:
                shared = groups_of.get(a, set()) & groups_of.get(b, set())
                if len(shared) >= 3 and len(shared) >= 0.8 * min(len(groups_of[a]) or 1, len(groups_of[b]) or 1):
                    add(a, b, 1, f"{len(shared)} ta umumiy guruh (deyarli bir xil guruhlar)")
                sync = 0
                for d, ta in claims_of.get(a, {}).items():
                    tb = claims_of.get(b, {}).get(d)
                    if tb is not None and abs((ta - tb).total_seconds()) <= 90:
                        sync += 1
                if sync >= 3:
                    add(a, b, 2, f"kunlik bonusni {sync} marta bir vaqtda (±90s) olgan")

        # Klasterlar
        dsu = _DSU()
        strong: List[Tuple[int, int]] = []
        for (a, b), e in edges.items():
            if e["score"] >= UserAuditService.MIN_EDGE_SCORE:
                dsu.union(a, b)
                strong.append((a, b))
        groups: Dict[int, Set[int]] = defaultdict(set)
        for a, b in strong:
            groups[dsu.find(a)].update((a, b))
        clusters: List[Dict[str, Any]] = []
        for root, members in groups.items():
            if len(members) < 2:
                continue
            evid: List[str] = []
            top_score = 0
            for (a, b) in strong:
                if a in members:
                    e = edges[(a, b)]
                    top_score = max(top_score, e["score"])
                    for w in e["why"]:
                        if w not in evid:
                            evid.append(w)
            mem_rows = []
            for uid in sorted(members, key=lambda x: by_id[x].created_at):
                u = by_id[uid]
                mem_rows.append(
                    {
                        "id": u.id,
                        "tg": int(u.telegram_id),
                        "name": u.display_name,
                        "cards": int(u.total_cards or 0),
                        "coins": int(u.coins or 0),
                        "created": ensure_utc(u.created_at).isoformat(),
                        "banned": bool(u.is_banned),
                    }
                )
            clusters.append(
                {
                    "size": len(members),
                    "score": top_score,
                    "members": mem_rows,
                    "evidence": evid[:8],
                    "cards": sum(m["cards"] for m in mem_rows),
                }
            )
        clusters.sort(key=lambda c: (-c["size"], -c["score"]))
        result = {
            "at": now.isoformat(),
            "days": days,
            "scanned": len(users),
            "clusters": clusters[:60],
            "accounts_flagged": sum(c["size"] for c in clusters),
        }
        await SettingsService.set_value(session, USER_AUDIT_KEY, result)
        return result

    @staticmethod
    async def get_cached(session: AsyncSession) -> Optional[Dict[str, Any]]:
        raw = await SettingsService.get_value(session, USER_AUDIT_KEY, None)
        return raw if isinstance(raw, dict) and raw.get("clusters") is not None else None
