"""Kunlik va haftalik vazifalar: foydalanuvchini har kuni qaytarib olib keladigan, lekin iqtisodiyotni buzmaydigan
kichik mukofotlar (kuniga ko'pi bilan ~165 coin, haftasiga ~550 coin)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import get_settings
from models.base import utcnow
from models.group import GroupDayActivity
from models.transaction import CoinTransaction, DailyReward
from models.user import User
from models.user_card import UserCard
from services.battle_service import BattleService, week_key
from services.user_service import UserService

DAILY_QUESTS = [
    {"id": "d_login", "title": "🎁 Kunlik bonusni oling", "desc": "«Kunlik bonus» bo‘limidan bugungi bonusni oling", "metric": "daily_claim", "target": 1, "reward": 15},
    {"id": "d_drops", "title": "🎴 Guruhdan 2 ta karta oling", "desc": "Guruhga tushgan kartalarni birinchi bo‘lib oling", "metric": "drops_today", "target": 2, "reward": 25},
    {"id": "d_battle", "title": "⚔️ 1 ta jang qiling", "desc": "Jang bo‘limida bitta jang o‘tkazing", "metric": "battles_today", "target": 1, "reward": 25},
    {"id": "d_trade", "title": "🛒 1 ta savdo qiling", "desc": "Bozor, do‘kon yoki taklif orqali bitta karta oling/soting", "metric": "trades_today", "target": 1, "reward": 20},
    {"id": "d_chat", "title": "💬 Guruhda 10 ta xabar yozing", "desc": "Bot bor guruhda faol bo‘ling", "metric": "group_msgs_today", "target": 10, "reward": 20},
]
DAILY_ALL_BONUS = 60

WEEKLY_QUESTS = [
    {"id": "w_streak", "title": "🔥 Haftada 5 kun bonus oling", "desc": "Hafta ichida kunlik bonusni 5 marta oling", "metric": "week_daily_claims", "target": 5, "reward": 100},
    {"id": "w_wins", "title": "🏆 Haftada 5 ta jangda g‘alaba", "desc": "Jangda 5 marta g‘alaba qozoning", "metric": "week_battle_wins", "target": 5, "reward": 120},
    {"id": "w_cards", "title": "🎴 Haftada 15 ta karta to‘plang", "desc": "Har qanday yo‘l bilan 15 ta yangi karta", "metric": "week_cards", "target": 15, "reward": 100},
    {"id": "w_active", "title": "👥 Haftada 5 kun guruhda faol bo‘ling", "desc": "Kamida 5 xil kuni guruhda yozing", "metric": "week_active_days", "target": 5, "reward": 80},
]
WEEKLY_ALL_BONUS = 150

_TRADE_TX = ("market_buy", "market_sell", "bot_store_buy", "bot_market_sell", "offer_accepted_sale", "paid_transfer_buy", "paid_transfer_sell")


@dataclass
class QItem:
    quest_id: str
    title: str
    desc: str
    current: int
    target: int
    reward: int
    completed: bool
    claimed: bool


def _tz() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


def today_local() -> date:
    return datetime.now(_tz()).date()


def _day_start_utc(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=_tz()).astimezone(timezone.utc)


def week_start_local() -> date:
    t = today_local()
    return t - timedelta(days=t.weekday())


class DailyQuestService:
    @staticmethod
    def _state(user: User) -> Dict:
        st = user.stats if isinstance(user.stats, dict) else {}
        dq = dict(st.get("dq") or {})
        d, w = today_local().isoformat(), week_key()
        if dq.get("d") != d:
            dq["d"], dq["c"] = d, []
        if dq.get("w") != w:
            dq["w"], dq["wc"] = w, []
        dq.setdefault("c", [])
        dq.setdefault("wc", [])
        return dq

    @staticmethod
    async def _metrics(session: AsyncSession, user: User) -> Dict[str, int]:
        today = today_local()
        t0 = _day_start_utc(today)
        wk0 = week_start_local()
        w0 = _day_start_utc(wk0)

        async def cnt(stmt) -> int:
            return int((await session.execute(stmt)).scalar_one() or 0)

        b = BattleService.state(user)
        return {
            "daily_claim": await cnt(select(func.count(DailyReward.id)).where(DailyReward.user_id == user.id, DailyReward.reward_date == today)),
            "drops_today": await cnt(select(func.count(UserCard.id)).where(UserCard.user_id == user.id, UserCard.acquired_via == "drop", UserCard.created_at >= t0)),
            "battles_today": int(b.get("fights", 0)),
            "trades_today": await cnt(select(func.count(CoinTransaction.id)).where(CoinTransaction.user_id == user.id, CoinTransaction.tx_type.in_(_TRADE_TX), CoinTransaction.created_at >= t0)),
            "group_msgs_today": await cnt(select(func.coalesce(func.sum(GroupDayActivity.msgs), 0)).where(GroupDayActivity.user_id == user.id, GroupDayActivity.day == today)),
            "week_daily_claims": await cnt(select(func.count(DailyReward.id)).where(DailyReward.user_id == user.id, DailyReward.reward_date >= wk0)),
            "week_battle_wins": int(b.get("week_wins", 0)),
            "week_cards": await cnt(select(func.count(UserCard.id)).where(UserCard.user_id == user.id, UserCard.created_at >= w0)),
            "week_active_days": await cnt(select(func.count(func.distinct(GroupDayActivity.day))).where(GroupDayActivity.user_id == user.id, GroupDayActivity.day >= wk0, GroupDayActivity.msgs > 0)),
        }

    @staticmethod
    async def get(session: AsyncSession, user: User, kind: str) -> Tuple[List[QItem], bool, bool, int]:
        """(vazifalar, hammasi bajarilganmi, qo'shimcha bonus olinganmi, qo'shimcha bonus summasi)."""
        defs = DAILY_QUESTS if kind == "d" else WEEKLY_QUESTS
        key = "c" if kind == "d" else "wc"
        dq = DailyQuestService._state(user)
        metrics = await DailyQuestService._metrics(session, user)
        done_ids = set(dq[key])
        items = []
        for q in defs:
            val = int(metrics.get(q["metric"], 0))
            items.append(QItem(q["id"], q["title"], q["desc"], min(val, q["target"]), q["target"], q["reward"], val >= q["target"], q["id"] in done_ids))
        all_done = all(i.completed for i in items)
        bonus_id = "d_all" if kind == "d" else "w_all"
        return items, all_done, bonus_id in done_ids, (DAILY_ALL_BONUS if kind == "d" else WEEKLY_ALL_BONUS)

    @staticmethod
    async def claim(session: AsyncSession, user_id: int, kind: str) -> Tuple[int, int]:
        """Bajarilgan vazifalar mukofotini (+hammasi bajarilsa qo'shimcha bonusni) beradi. (jami coin, vazifalar soni)."""
        user = await session.get(User, user_id)
        if user is None:
            return 0, 0
        key = "c" if kind == "d" else "wc"
        items, all_done, bonus_taken, bonus = await DailyQuestService.get(session, user, kind)
        dq = DailyQuestService._state(user)
        claim_items = [i for i in items if i.completed and not i.claimed]
        total = sum(i.reward for i in claim_items)
        ids = [i.quest_id for i in claim_items]
        if all_done and not bonus_taken:
            total += bonus
            ids.append("d_all" if kind == "d" else "w_all")
        if total <= 0:
            return 0, 0
        dq[key] = list(dq[key]) + ids
        st = dict(user.stats or {})
        st["dq"] = dq
        user.stats = st
        await UserService.credit_coins(
            session=session,
            user_id=user.id,
            amount=total,
            tx_type="quest_reward",
            description=f"{'Kunlik' if kind == 'd' else 'Haftalik'} vazifalar: {', '.join(ids)}",
            reference_id=f"dq:{kind}:{user.id}:{dq['d'] if kind == 'd' else dq['w']}:{'-'.join(ids)}",
        )
        await session.flush()
        return total, len(claim_items)
