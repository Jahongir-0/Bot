"""Passiv daromad: kartalar vaqt o'tishi bilan coin to'playdi, foydalanuvchi «yig'ib oladi».

Iqtisodiyotni buzmaslik uchun:
• to'planish vaqti cheklangan (max_hours) — kirmagan odamga cheksiz yig'ilmaydi;
• faqat eng daromadli N ta karta hisoblanadi (top_cards);
• kunlik yig'ish chegarasi (daily_cap);
• hammasi admin paneldan o'zgartiriladi, o'chirib qo'yish mumkin.
Ma'lumot `User.stats["passive"]` ichida saqlanadi (yangi jadval/migratsiya shart emas).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.base import utcnow
from models.card import Card
from models.user import User
from models.user_card import UserCard
from services.gameplay_service import GameplayService
from services.settings_service import SettingsService
from services.user_service import UserService

logger = logging.getLogger(__name__)

KEY = "passive_config"
DEFAULT_CFG: Dict[str, Any] = {
    "enabled": True,
    "max_hours": 8,
    "daily_cap": 2000,
    "top_cards": 15,
    "level_bonus_pct": 10,
    "rate_mult": 1.0,
    "rank_hourly": [1, 2, 4, 8, 15, 30],
}


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class PassiveIncomeService:
    @staticmethod
    async def get_config(session: AsyncSession) -> Dict[str, Any]:
        cfg = dict(DEFAULT_CFG)
        stored = await SettingsService.get_value(session, KEY, None)
        if isinstance(stored, dict):
            for k in DEFAULT_CFG:
                if k in stored:
                    cfg[k] = stored[k]
        try:
            cfg["max_hours"] = max(1, min(72, int(cfg["max_hours"])))
            cfg["daily_cap"] = max(0, int(cfg["daily_cap"]))
            cfg["top_cards"] = max(1, min(100, int(cfg["top_cards"])))
            cfg["level_bonus_pct"] = max(0, min(200, int(cfg["level_bonus_pct"])))
            cfg["rate_mult"] = max(0.0, min(20.0, float(cfg["rate_mult"])))
        except (TypeError, ValueError):
            return dict(DEFAULT_CFG)
        rh = cfg.get("rank_hourly")
        cfg["rank_hourly"] = [max(0, int(x)) for x in rh] if isinstance(rh, list) and rh else list(DEFAULT_CFG["rank_hourly"])
        cfg["enabled"] = bool(cfg["enabled"])
        return cfg

    @staticmethod
    async def set_config(session: AsyncSession, **fields) -> Dict[str, Any]:
        cfg = await PassiveIncomeService.get_config(session)
        cfg.update(fields)
        await SettingsService.set_value(session, KEY, cfg)
        return cfg

    # ------------------------------------------------------------------ hisob-kitob
    @staticmethod
    async def hourly_rate(session: AsyncSession, user_id: int, cfg: Dict[str, Any]) -> Tuple[int, int, List[Tuple[str, int, int]]]:
        """(soatiga coin, hisoblangan kartalar soni, [(ism, daraja, soatlik)] eng yaxshi 5 ta)"""
        ranks = await GameplayService.get_rank_definitions(session)
        order_by_name = {str(r["name"]).lower(): int(r.get("order", 1)) for r in ranks}
        rows = (
            await session.execute(
                select(Card.character_name, Card.rarity, UserCard.level)
                .join(UserCard, UserCard.card_id == Card.id)
                .where(UserCard.user_id == user_id, Card.is_deleted.is_(False))
            )
        ).all()
        table = cfg["rank_hourly"]
        items: List[Tuple[str, int, int]] = []
        for name, rarity, level in rows:
            order = order_by_name.get(str(rarity).lower(), 1)
            base = table[min(max(order, 1), len(table)) - 1]
            lvl = max(1, int(level or 1))
            hourly = base * cfg["rate_mult"] * (1 + cfg["level_bonus_pct"] / 100 * (lvl - 1))
            items.append((name, lvl, int(round(hourly))))
        items.sort(key=lambda x: -x[2])
        top = items[: cfg["top_cards"]]
        return sum(h for _n, _l, h in top), len(top), top[:5]

    @staticmethod
    def _state(user: User) -> dict:
        st = user.stats if isinstance(user.stats, dict) else {}
        p = st.get("passive") if isinstance(st.get("passive"), dict) else {}
        return dict(p)

    @staticmethod
    def _save_state(user: User, p: dict) -> None:
        st = dict(user.stats) if isinstance(user.stats, dict) else {}
        st["passive"] = p
        user.stats = st  # yangi obyekt: JSON o'zgarishi saqlanadi

    @staticmethod
    async def status(session: AsyncSession, user: User, bot=None) -> Dict[str, Any]:
        cfg = await PassiveIncomeService.get_config(session)
        hourly, counted, top = await PassiveIncomeService.hourly_rate(session, user.id, cfg)
        p = PassiveIncomeService._state(user)
        now = utcnow()
        last = _aware(datetime.fromisoformat(p["last"])) if p.get("last") else None
        if last is None:  # birinchi marta: shu paytdan boshlab to'planadi
            PassiveIncomeService._save_state(user, {**p, "last": now.isoformat()})
            last = now
        hours = min(max((now - last).total_seconds() / 3600.0, 0.0), float(cfg["max_hours"]))
        # Kanal a'zolari bonusi: FAQAT a'zo bo'lgan vaqt uchun (chiqib ketsa to'xtaydi, qayta kirsa yangidan boshlanadi)
        sub_pct, sub_amount, sub_active = 0, 0.0, False
        if bot is not None:
            from services.hub_service import HubService

            hub = await HubService.get_config(session)
            since = await HubService.membership_since(session, bot, user, hub)
            if since is not None and int(hub["sub_bonus_pct"]) > 0:
                sub_pct, sub_active = int(hub["sub_bonus_pct"]), True
                overlap = max(0.0, min(hours, (now - max(last, since)).total_seconds() / 3600.0))
                sub_amount = hourly * overlap * sub_pct / 100.0
        sub_offer_pct = 0
        if bot is not None and not sub_active:
            from services.hub_service import HubService as _H

            _cfg = await _H.get_config(session)
            if _cfg["sub_bonus_enabled"] and _cfg["channels"]:
                sub_offer_pct = int(_cfg["sub_bonus_pct"])
        pending = int(hourly * hours + sub_amount)
        today = now.date().isoformat()
        used = int(p.get("day_total", 0)) if p.get("day") == today else 0
        remaining = max(0, cfg["daily_cap"] - used) if cfg["daily_cap"] > 0 else None
        if remaining is not None:
            pending = min(pending, remaining)
        return {
            "cfg": cfg, "hourly": hourly, "counted": counted, "top": top, "hours": hours,
            "pending": pending, "used_today": used, "remaining": remaining,
            "sub_pct": sub_pct, "sub_active": sub_active, "sub_amount": int(sub_amount), "sub_offer_pct": sub_offer_pct,
            "full_in_hours": max(0.0, cfg["max_hours"] - hours),
        }

    @staticmethod
    async def collect(session: AsyncSession, user: User, bot=None) -> Tuple[bool, str, int]:
        """(ok, xabar, olingan coin)"""
        user = await UserService.lock_user(session, user.id)
        info = await PassiveIncomeService.status(session, user, bot)
        cfg = info["cfg"]
        if not cfg["enabled"]:
            return False, "Passiv daromad hozircha o‘chirilgan.", 0
        amount = int(info["pending"])
        if amount <= 0:
            if info["remaining"] == 0:
                return False, "Bugungi kunlik chegaraga yetdingiz. Ertaga davom etasiz.", 0
            return False, "Hozircha yig‘adigan coin yo‘q. Birozdan so‘ng qayting.", 0
        now = utcnow()
        p = PassiveIncomeService._state(user)
        today = now.date().isoformat()
        day_total = (int(p.get("day_total", 0)) if p.get("day") == today else 0) + amount
        PassiveIncomeService._save_state(user, {"last": now.isoformat(), "day": today, "day_total": day_total})
        await UserService.credit_coins(
            session, user.id, amount, "passive_income", "Passiv daromad (kartalar)", meta={"hours": round(info["hours"], 2), "hourly": info["hourly"]}
        )
        return True, "ok", amount
