"""Event turlari (nom + qiymat). Karta qo'shishda rank o'rniga event turi tanlanadi."""
from __future__ import annotations

import logging
import re
from typing import List, Optional, Tuple

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from models.card import Card
from models.event_category import EventCategory

logger = logging.getLogger(__name__)

MAX_VALUE = 100_000_000
DEFAULT_TYPES = (("New Year", 5000, "🎄"),)


def _clean_name(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())[:64]


class EventTypeService:
    @staticmethod
    async def list_all(session: AsyncSession, only_active: bool = False) -> List[EventCategory]:
        q = select(EventCategory).order_by(EventCategory.id.asc())
        if only_active:
            q = q.where(EventCategory.is_active.is_(True))
        return list((await session.execute(q)).scalars().all())

    @staticmethod
    async def counts(session: AsyncSession) -> dict:
        rows = (
            await session.execute(
                select(Card.event_category_id, func.count(Card.id))
                .where(Card.event_category_id.is_not(None), Card.is_deleted.is_(False))
                .group_by(Card.event_category_id)
            )
        ).all()
        return {int(k): int(v) for k, v in rows}

    @staticmethod
    async def create(session: AsyncSession, name: str, value: int, created_by: Optional[int], emoji: str = "🎯") -> Tuple[bool, str, Optional[EventCategory]]:
        name = _clean_name(name)
        if len(name) < 2:
            return False, "Nom kamida 2 belgi bo‘lsin.", None
        if not (0 <= int(value) <= MAX_VALUE):
            return False, f"Qiymat 0 dan {MAX_VALUE:,} gacha bo‘lsin.", None
        exists = (await session.execute(select(EventCategory.id).where(func.lower(EventCategory.name) == name.lower()))).first()
        if exists:
            return False, "Bunday nomli event turi allaqachon bor.", None
        cat = EventCategory(name=name, value=int(value), emoji=emoji or "🎯", created_by=created_by, is_active=True)
        session.add(cat)
        await session.flush()
        return True, "Event turi yaratildi.", cat

    @staticmethod
    async def rename(session: AsyncSession, cat_id: int, name: str) -> Tuple[bool, str]:
        cat = await session.get(EventCategory, cat_id)
        name = _clean_name(name)
        if cat is None or len(name) < 2:
            return False, "Nom noto‘g‘ri."
        dup = (await session.execute(select(EventCategory.id).where(func.lower(EventCategory.name) == name.lower(), EventCategory.id != cat_id))).first()
        if dup:
            return False, "Bunday nom band."
        cat.name = name
        cards = (await session.execute(select(Card).where(Card.event_category_id == cat_id))).scalars().all()
        for c in cards:  # kartalardagi ko'rinadigan nom ham yangilanadi
            c.metadata_json = {**(c.metadata_json or {}), "event_name": name, "event_emoji": cat.emoji}
        await session.flush()
        return True, "Nom o‘zgartirildi."

    @staticmethod
    async def set_value(session: AsyncSession, cat_id: int, value: int) -> Tuple[bool, str]:
        cat = await session.get(EventCategory, cat_id)
        if cat is None or not (0 <= int(value) <= MAX_VALUE):
            return False, "Qiymat noto‘g‘ri."
        cat.value = int(value)
        # Shu turdagi barcha kartalar qiymati ham yangilanadi (iqtisod bir xil bo'lsin)
        await session.execute(update(Card).where(Card.event_category_id == cat_id).values(base_value=int(value)))
        await session.flush()
        return True, "Qiymat o‘zgartirildi (kartalar ham yangilandi)."

    @staticmethod
    async def toggle_active(session: AsyncSession, cat_id: int) -> Optional[bool]:
        cat = await session.get(EventCategory, cat_id)
        if cat is None:
            return None
        cat.is_active = not cat.is_active
        await session.flush()
        return cat.is_active

    @staticmethod
    async def delete(session: AsyncSession, cat_id: int) -> Tuple[bool, str]:
        cat = await session.get(EventCategory, cat_id)
        if cat is None:
            return False, "Event turi topilmadi."
        n = int((await session.execute(select(func.count(Card.id)).where(Card.event_category_id == cat_id, Card.is_deleted.is_(False)))).scalar_one() or 0)
        if n:
            return False, f"Bu turda {n} ta karta bor. Avval ularni o‘chiring yoki boshqa rankka o‘tkazing."
        await session.delete(cat)
        await session.flush()
        return True, "Event turi o‘chirildi."

    @staticmethod
    async def ensure_defaults(session: AsyncSession) -> None:
        """Bot birinchi ishga tushganda «New Year» turini tayyorlab qo'yadi (bir marta, keyin o'chirsangiz qaytmaydi)."""
        from services.settings_service import SettingsService

        flag = "event_types_seeded_v1"
        try:
            if await SettingsService.get_value(session, flag, None):
                return
        except Exception:
            return
        if not await EventTypeService.list_all(session):
            for name, value, emoji in DEFAULT_TYPES:
                await EventTypeService.create(session, name, value, None, emoji)
        await SettingsService.set_value(session, flag, True)
