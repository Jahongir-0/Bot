"""Sovrin kartalari: sezon top-10 mukofotlari va kunlik bonus (N kun ketma-ket) kartalari.

Sovrin sifatida qo'shilgan kartalar «PRIZE» holatiga o'tadi: guruh drop, event, auksion, paket, do'kon,
qidiruv va boshqa ommaviy ro'yxatlarda chiqmaydi — faqat shu yerda belgilangan vaqtda beriladi.
"""
from __future__ import annotations

import logging
import random
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import get_settings
from models.base import ensure_utc, utcnow
from models.card import Card
from models.season_prize import SeasonPrizeCard
from models.user import User
from models.user_card import UserCard
from services.settings_service import SettingsService

logger = logging.getLogger(__name__)

DAILY_CARD_KEY = "daily_streak_card"
WARNED_KEY = "season_prize_warned_season"
CHAMPION_TITLE = "🏆 Sezon chempioni"
PLACES = 10


class PrizeService:
    # ------------------------------------------------------------------ umumiy
    @staticmethod
    def hide_card(card: Card) -> None:
        """Kartani barcha ommaviy hovuzlardan yashiradi."""
        card.card_state = "PRIZE"
        card.is_available = False
        card.is_event_card = False
        card.drop_weight = 0

    @staticmethod
    async def _in_any_pool(session: AsyncSession, card_id: int) -> bool:
        n = int(
            (await session.execute(select(func.count(SeasonPrizeCard.id)).where(SeasonPrizeCard.card_id == card_id, SeasonPrizeCard.status == "pending"))).scalar_one()
            or 0
        )
        if n:
            return True
        cfg = await PrizeService.get_daily_cfg(session)
        return int(card_id) in [int(x) for x in cfg.get("card_ids", [])]

    @staticmethod
    async def release_card_if_unused(session: AsyncSession, card_id: int) -> None:
        """Sovrin ro'yxatidan olib tashlangan karta boshqa hovuzda ham bo'lmasa — «yopiq» (hali chiqmagan) holatga qaytadi."""
        if await PrizeService._in_any_pool(session, card_id):
            return
        card = await session.get(Card, card_id)
        if card is not None and str(card.rarity or "").lower() != "eternal":
            card.card_state = "UNRELEASED"
            card.is_available = False

    @staticmethod
    async def grant_card(session: AsyncSession, user_id: int, card_id: int, via: str) -> Optional[Card]:
        """Kartani foydalanuvchiga beradi (bor bo'lsa — darajasi ko'tariladi)."""
        from services.card_level_service import CardLevelService
        from services.user_service import UserService

        card = await session.get(Card, card_id)
        user = await session.get(User, user_id)
        if card is None or user is None:
            return None
        if await UserService.owns_card(session, user_id, card_id):
            await CardLevelService.apply_duplicate(session, user.id, card)
        else:
            rcfg = await SettingsService.get_rarity_config(session)
            uc = UserCard(
                user_id=user.id,
                card_id=card.id,
                level=max(1, int(getattr(card, "preset_level", 1) or 1)),
                acquired_via=via,
                acquired_price_coins=CardLevelService.rank_value_for_card(card, rcfg),
            )
            session.add(uc)
            await session.flush()
            uc.serial_number = 10000 + uc.id
        await UserService.recompute_card_counts(session, user.id, add_xp=10)
        await session.flush()
        return card

    # ------------------------------------------------------------------ sezon mukofoti
    @staticmethod
    async def add_season_card(session: AsyncSession, card_id: int, place: int) -> Tuple[bool, str]:
        place = int(place)
        if not 1 <= place <= PLACES:
            return False, "O‘rin 1 dan 10 gacha bo‘lishi kerak."
        card = await session.get(Card, card_id)
        if card is None or card.is_deleted:
            return False, "Karta topilmadi."
        dup = (
            await session.execute(
                select(SeasonPrizeCard.id).where(SeasonPrizeCard.card_id == card_id, SeasonPrizeCard.status == "pending")
            )
        ).first()
        if dup:
            return False, "Bu karta allaqachon sezon mukofotlari ro‘yxatida."
        session.add(SeasonPrizeCard(card_id=card_id, place=place, status="pending"))
        PrizeService.hide_card(card)
        await session.flush()
        return True, f"✅ {card.character_name} — {place}-o‘rin mukofotiga qo‘shildi."

    @staticmethod
    async def remove_season_card(session: AsyncSession, row_id: int) -> bool:
        row = await session.get(SeasonPrizeCard, row_id)
        if row is None or row.status != "pending":
            return False
        cid = row.card_id
        await session.delete(row)
        await session.flush()
        await PrizeService.release_card_if_unused(session, cid)
        return True

    @staticmethod
    async def list_season_cards(
        session: AsyncSession, status: str = "pending", page: int = 1, page_size: int = 8
    ) -> Tuple[List[Tuple[SeasonPrizeCard, Card, Optional[User]]], int]:
        total = int((await session.execute(select(func.count(SeasonPrizeCard.id)).where(SeasonPrizeCard.status == status))).scalar_one() or 0)
        order = (SeasonPrizeCard.place.asc(), SeasonPrizeCard.id.asc()) if status == "pending" else (SeasonPrizeCard.awarded_at.desc(),)
        rows = (
            await session.execute(
                select(SeasonPrizeCard, Card, User)
                .join(Card, Card.id == SeasonPrizeCard.card_id)
                .outerjoin(User, User.id == SeasonPrizeCard.awarded_user_id)
                .where(SeasonPrizeCard.status == status)
                .order_by(*order)
                .offset((max(1, page) - 1) * page_size)
                .limit(page_size)
            )
        ).all()
        return [(r[0], r[1], r[2]) for r in rows], total

    @staticmethod
    async def pending_places(session: AsyncSession) -> Dict[int, int]:
        rows = (
            await session.execute(
                select(SeasonPrizeCard.place, func.count(SeasonPrizeCard.id)).where(SeasonPrizeCard.status == "pending").group_by(SeasonPrizeCard.place)
            )
        ).all()
        return {int(p): int(n) for p, n in rows}

    @staticmethod
    async def award_top10(session: AsyncSession, season) -> List[Dict[str, Any]]:
        """Sezon yakunida top-10 ga o'rni bo'yicha bitta tasodifiy kartadan beradi, top-10 ga «Sezon chempioni» unvoni."""
        from services.community_service import CommunityService
        from services.gameplay_service import GameplayService

        top = await GameplayService.get_season_leaderboard(session, season.id, limit=PLACES)
        results: List[Dict[str, Any]] = []
        for idx, (sp, user) in enumerate(top, start=1):
            pool = list(
                (
                    await session.execute(
                        select(SeasonPrizeCard).where(SeasonPrizeCard.place == idx, SeasonPrizeCard.status == "pending")
                    )
                ).scalars().all()
            )
            card = None
            if pool:
                choice = random.choice(pool)
                card = await PrizeService.grant_card(session, user.id, choice.card_id, "season_prize")
                if card is not None:
                    choice.status = "awarded"
                    choice.season_number = int(season.season_number)
                    choice.awarded_user_id = user.id
                    choice.awarded_at = utcnow()
            user.equipped_title = CHAMPION_TITLE
            body = f"Siz #{season.season_number} sezonda {idx}-o‘rinni egalladingiz va «{CHAMPION_TITLE}» unvonini oldingiz!"
            if card is not None:
                body += f"\n🎴 Sovrin karta: {card.character_name} ({card.rarity})"
            await CommunityService.notify_user(session, user.id, "season_prize", f"🏆 Sezon #{season.season_number} natijasi", body)
            results.append({"place": idx, "user_id": user.id, "tg_id": int(user.telegram_id), "name": user.display_name, "card": card.character_name if card else None})
        await session.flush()
        return results

    @staticmethod
    async def season_warning_text(session: AsyncSession) -> Optional[Tuple[int, str]]:
        """Sezon tugashiga ≤ 1 kun qolgan va ba'zi o'rinlarga karta qo'shilmagan bo'lsa — ogohlantirish matni."""
        from services.gameplay_service import GameplayService

        s = await GameplayService.get_active_season(session)
        if s is None:
            return None
        left = (ensure_utc(s.ends_at) - utcnow()).total_seconds()
        if left > 86400 or left <= 0:
            return None
        warned = await SettingsService.get_value(session, WARNED_KEY, 0)
        if int(warned or 0) == int(s.id):
            return None
        have = await PrizeService.pending_places(session)
        top_n = len(await GameplayService.get_season_leaderboard(session, s.id, limit=PLACES))
        missing = [p for p in range(1, max(1, top_n) + 1) if p not in have]
        if not missing:
            return None
        text = (
            f"⏰ <b>Sezon #{s.season_number} tugashiga 1 kun qoldi!</b>\n\n"
            f"Quyidagi o‘rinlar uchun sovrin karta tanlanmagan: <b>{', '.join(str(p) for p in missing)}</b>.\n"
            "Karta bo‘limi → 🏆 Sezon kartalari orqali qo‘shing."
        )
        return int(s.id), text

    # ------------------------------------------------------------------ kunlik bonus (N kun ketma-ket) kartasi
    @staticmethod
    async def get_daily_cfg(session: AsyncSession) -> Dict[str, Any]:
        raw = await SettingsService.get_value(session, DAILY_CARD_KEY, None)
        raw = raw if isinstance(raw, dict) else {}
        return {
            "enabled": bool(raw.get("enabled", False)),
            "every": max(2, int(raw.get("every", 10) or 10)),
            "card_ids": [int(x) for x in raw.get("card_ids", [])],
        }

    @staticmethod
    async def save_daily_cfg(session: AsyncSession, cfg: Dict[str, Any]) -> None:
        await SettingsService.set_value(session, DAILY_CARD_KEY, cfg)

    @staticmethod
    async def add_daily_card(session: AsyncSession, card_id: int) -> Tuple[bool, str]:
        card = await session.get(Card, card_id)
        if card is None or card.is_deleted:
            return False, "Karta topilmadi."
        cfg = await PrizeService.get_daily_cfg(session)
        if card_id in cfg["card_ids"]:
            return False, "Bu karta allaqachon ro‘yxatda."
        cfg["card_ids"].append(int(card_id))
        await PrizeService.save_daily_cfg(session, cfg)
        PrizeService.hide_card(card)
        await session.flush()
        return True, f"✅ {card.character_name} kunlik bonus kartalariga qo‘shildi."

    @staticmethod
    async def remove_daily_card(session: AsyncSession, card_id: int) -> None:
        cfg = await PrizeService.get_daily_cfg(session)
        cfg["card_ids"] = [c for c in cfg["card_ids"] if c != int(card_id)]
        await PrizeService.save_daily_cfg(session, cfg)
        await PrizeService.release_card_if_unused(session, card_id)

    @staticmethod
    async def maybe_award_streak_card(session: AsyncSession, user_id: int, streak: int) -> Optional[Card]:
        """Funksiya yoqilgan bo'lsa va seriya N ning karralisi bo'lsa — ro'yxatdan tasodifiy kartani beradi
        (avval foydalanuvchida yo'qlari)."""
        cfg = await PrizeService.get_daily_cfg(session)
        if not cfg["enabled"] or not cfg["card_ids"] or streak <= 0 or streak % cfg["every"] != 0:
            return None
        owned = set(
            (await session.execute(select(UserCard.card_id).where(UserCard.user_id == user_id, UserCard.card_id.in_(cfg["card_ids"])))).scalars().all()
        )
        fresh = [c for c in cfg["card_ids"] if c not in owned]
        card_id = random.choice(fresh or cfg["card_ids"])
        return await PrizeService.grant_card(session, user_id, card_id, "daily_streak")
