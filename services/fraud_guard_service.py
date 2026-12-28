"""Firibgarlikka qarshi himoya: soxta («nakrutka») guruhlar va referal fermalari.

Guruh baholash belgilari (har biri ball beradi, jami >= `suspicious_score` bo'lsa guruh SHUBHALI):
  • a'zolar soni talab qilinganidan kam;  • botlar ulushi yuqori;
  • bir foydalanuvchi 24 soatda bir nechta guruh qo'shgan;  • yangi (24 soatdan yosh) akkaunt;
  • guruh nomida «obuna/nakrutka/follow» kabi so'zlar.
Shubhali guruh uchun MUKOFOT AVTOMATIK BERILMAYDI — adminga tasdiqlash/rad etish tugmalari bilan xabar boradi.
"""
from __future__ import annotations

import html
import logging
import re
from datetime import timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.base import ensure_utc, utcnow
from models.group import Group
from models.user import User
from services.settings_service import SettingsService

logger = logging.getLogger(__name__)

CFG_KEY = "fraud_config"
FLAGS_KEY = "group_flags"
DEFAULT_CFG: Dict[str, Any] = {
    "enabled": True,
    "suspicious_score": 3,      # shu balldan boshlab guruh shubhali
    "referral_daily_cap": 15,   # bir foydalanuvchi 24 soatda eng ko'pi bilan nechta referal oladi (0 = cheklovsiz)
    "multi_group_24h": 3,       # 24 soatda shuncha guruh qo'shsa — shubhali
    "bot_share_pct": 25,        # botlar ulushi (%)
}
_SPAM_TITLE = re.compile(
    r"(nakrutka|накрутк|obuna\s*bo|obunachi|sub\s*4\s*sub|sub\s*for\s*sub|follow|подпис|взаимн|vzaimn|раскрутк|\bsub\b)", re.I
)


class FraudGuardService:
    @staticmethod
    async def get_config(session: AsyncSession) -> Dict[str, Any]:
        cfg = dict(DEFAULT_CFG)
        stored = await SettingsService.get_value(session, CFG_KEY, None)
        if isinstance(stored, dict):
            for k in DEFAULT_CFG:
                if k in stored:
                    cfg[k] = stored[k]
        try:
            for k in ("suspicious_score", "referral_daily_cap", "multi_group_24h", "bot_share_pct"):
                cfg[k] = max(0, int(cfg[k]))
        except (TypeError, ValueError):
            return dict(DEFAULT_CFG)
        cfg["enabled"] = bool(cfg["enabled"])
        return cfg

    @staticmethod
    async def set_config(session: AsyncSession, **fields) -> Dict[str, Any]:
        cfg = await FraudGuardService.get_config(session)
        cfg.update(fields)
        await SettingsService.set_value(session, CFG_KEY, cfg)
        return cfg

    # ------------------------------------------------------------------ bayroqlar
    @staticmethod
    async def get_flags(session: AsyncSession) -> Dict[str, dict]:
        raw = await SettingsService.get_value(session, FLAGS_KEY, {})
        return dict(raw) if isinstance(raw, dict) else {}

    @staticmethod
    async def set_flag(session: AsyncSession, group_id: int, **data) -> dict:
        flags = await FraudGuardService.get_flags(session)
        cur = dict(flags.get(str(group_id), {}))
        cur.update(data)
        flags[str(group_id)] = cur
        if len(flags) > 500:  # eng eskilarini tashlaymiz
            for k in sorted(flags, key=lambda x: flags[x].get("at", ""))[: len(flags) - 500]:
                flags.pop(k, None)
        await SettingsService.set_value(session, FLAGS_KEY, flags)
        return cur

    # ------------------------------------------------------------------ guruh baholash
    @staticmethod
    async def assess_group(
        session: AsyncSession,
        group: Group,
        stats,
        adder: Optional[User],
        title: str,
        min_members: int,
    ) -> Dict[str, Any]:
        cfg = await FraudGuardService.get_config(session)
        score = 0
        reasons: List[str] = []
        if stats is not None:
            if min_members and stats.real < min_members:
                score += 2
                reasons.append(f"a’zolar kam: {stats.real} (talab {min_members}+)")
            if stats.total >= 5 and stats.bots * 100 >= stats.total * cfg["bot_share_pct"]:
                score += 2
                reasons.append(f"botlar ko‘p: {stats.bots}/{stats.total}")
        if adder is not None:
            since = utcnow() - timedelta(hours=24)
            recent = int(
                (
                    await session.execute(
                        select(func.count(Group.id)).where(
                            Group.added_by_user_id == adder.id, Group.id != group.id, Group.created_at >= since
                        )
                    )
                ).scalar_one()
                or 0
            )
            if recent + 1 >= cfg["multi_group_24h"]:
                score += 2
                reasons.append(f"24 soatda {recent + 1} ta guruh qo‘shgan")
            elif recent >= 1:
                score += 1
                reasons.append(f"24 soatda yana {recent} ta guruh qo‘shgan")
            if adder.created_at and (utcnow() - ensure_utc(adder.created_at)) < timedelta(hours=24):
                score += 1
                reasons.append("qo‘shgan akkaunt yangi (24 soatdan yosh)")
        if _SPAM_TITLE.search(title or ""):
            score += 2
            reasons.append("guruh nomida «obuna/nakrutka» belgisi")
        suspicious = cfg["enabled"] and score >= cfg["suspicious_score"]
        return {"score": score, "reasons": reasons, "suspicious": suspicious, "caution": bool(reasons) and not suspicious}

    # ------------------------------------------------------------------ referal
    @staticmethod
    async def referral_over_limit(session: AsyncSession, referrer_id: int) -> bool:
        """Referal fermasiga qarshi: bir kishi 24 soatda belgilangan sondan ko'p referal ololmaydi."""
        cfg = await FraudGuardService.get_config(session)
        cap = cfg["referral_daily_cap"]
        if not cfg["enabled"] or cap <= 0:
            return False
        since = utcnow() - timedelta(hours=24)
        n = int(
            (
                await session.execute(
                    select(func.count(User.id)).where(User.referred_by_id == referrer_id, User.created_at >= since)
                )
            ).scalar_one()
            or 0
        )
        return n >= cap


    # ------------------------------------------------------------------ davriy qayta tekshirish
    @staticmethod
    async def recheck_rewarded_groups(bot, limit: int = 30) -> int:
        """Mukofot olingan (oxirgi 7 kun) guruhlarni qayta tekshiradi: a'zolar mukofot talabidan pastga tushib ketgan
        bo'lsa (nakrutka belgisi) — guruhni belgilab, adminlarga bir marta xabar yuboradi."""
        from database.session import get_session
        from services.group_policy_service import GroupPolicyService

        notified = 0
        async with get_session() as session:
            cfg = await FraudGuardService.get_config(session)
            if not cfg["enabled"]:
                return 0
            gcfg = await SettingsService.get_group_reward_config(session)
            min_m = int(gcfg.get("min_members", 0) or 0)
            if min_m <= 0:
                return 0
            since = utcnow() - timedelta(days=7)
            groups = (
                await session.execute(
                    select(Group)
                    .where(Group.add_reward_claimed.is_(True), Group.is_active.is_(True), Group.updated_at >= since)
                    .order_by(Group.updated_at.desc())
                    .limit(limit)
                )
            ).scalars().all()
            flags = await FraudGuardService.get_flags(session)
            from services.admin_staff_service import AdminNotifier

            admin_ids = await AdminNotifier.recipients("fraud")
            for g in groups:
                fl = flags.get(str(g.id), {})
                if fl.get("drop_alerted"):
                    continue
                stats = await GroupPolicyService.fetch_member_stats(bot, g.telegram_chat_id)
                if stats is None or stats.real >= min_m:
                    continue
                await FraudGuardService.set_flag(
                    session, g.id, drop_alerted=True, status=fl.get("status", "rewarded"), at=utcnow().isoformat(),
                    title=g.title, reasons=[f"mukofotdan keyin a’zolar kamaydi: {stats.real} (talab {min_m}+)"], score=fl.get("score", 0),
                )
                text = (
                    "🚩 <b>NAKRUTKA EHTIMOLI</b>\n━━━━━━━━━━━━━━━\n"
                    f"🏘 <b>{html.escape(g.title)}</b> guruhi mukofot olganidan keyin a’zolari kamaydi: "
                    f"hozir <b>{stats.real}</b> (talab: {min_m}+).\n"
                    "Qo‘shgan foydalanuvchini tekshiring (Foydalanuvchilar → profil)."
                )
                for aid in admin_ids:
                    try:
                        await bot.send_message(aid, text)
                    except Exception:
                        pass
                notified += 1
            await session.commit()
        return notified
