"""Ishga tushishdagi jim tekshiruv: ma'lumotlarni to'ldiradi va adminga bitta qisqa hisobot yuboradi."""
from __future__ import annotations

import logging

from aiogram import Bot
from sqlalchemy import select

from database.session import get_session
from models.card import Card
from services.admin_staff_service import AdminNotifier
from services.card_quality_service import build_report
from services.card_service import CardService
from services.fair_rating import resync_card_counts
from utils.card_text import clean_description

logger = logging.getLogger(__name__)


async def repair_descriptions() -> None:
    """Oldin buzilib saqlangan tavsiflarni tozalaydi (kanal posti o'zi yangilanadi)."""
    try:
        async with get_session() as session:
            cards = (await session.execute(select(Card))).scalars().all()
            for card in cards:
                md = card.metadata_json if isinstance(card.metadata_json, dict) else {}
                text = str(md.get("description") or "").strip()
                if text and clean_description(text) != text:
                    card.metadata_json = {**md, "description": clean_description(text)}
            await session.commit()
    except Exception:
        logger.exception("Tavsiflarni tozalashda xato")


async def repair_card_counts() -> None:
    """Profil va reytingdagi karta sonlari haqiqiy kartalarga tenglashtiriladi."""
    try:
        async with get_session() as session:
            await resync_card_counts(session)
            await session.commit()
    except Exception:
        logger.exception("Karta sonlarini tiklashda xato")


async def refresh_profiles() -> dict:
    """Ma'lumoti chala anime kartalarni AniList'dan o'zbekcha to'ldiradi."""
    try:
        async with get_session() as session:

            async def _save_step(*_args) -> None:
                # Har qadamda saqlanadi: API kutilayotganda kartalar bazada qulflanib qolmasin
                await session.commit()

            stats = await CardService.refresh_shared_profiles_from_api(
                session,
                progress=_save_step,
            )
            await session.commit()
        return stats
    except Exception:
        logger.exception("Startupda karta ma'lumotlarini yangilashda xato")
        return {"error": True}


async def send_report(
    bot: Bot,
    profiles: dict,
    removed: int,
    sync: dict,
    sync_error: bool,
) -> None:
    """Faqat o'zgarish yoki muammo bo'lsa yuboriladi."""
    try:
        async with get_session() as session:
            quality = await build_report(session)
        updated = int(profiles.get("updated_cards", 0))
        failed = int(sync.get("failed", 0))
        posted = int(sync.get("posted", 0))
        edited = int(sync.get("updated_posts", 0))
        problem = sync_error or bool(profiles.get("error")) or failed > 0
        if not (problem or quality or updated or removed or posted or edited):
            return
        heading = (
            "⚠️ <b>Karta tekshiruvi: xatolar bor</b>"
            if problem
            else "✅ <b>Karta tekshiruvi tugadi</b>"
        )
        text = (
            f"{heading}\n\n"
            f"📝 Ma’lumoti yangilandi: <b>{updated}</b>\n"
            f"📢 Kanalga yangi post: <b>{posted}</b>\n"
            f"✏️ Tahrirlangan post: <b>{edited}</b>\n"
            f"🗑 Takror post o‘chirildi: <b>{removed}</b>\n"
            f"❌ Xato bo‘lgan karta: <b>{failed}</b>"
            f"{quality}"
        )
        for admin_id in await AdminNotifier.recipients("card_sync"):
            try:
                await bot.send_message(admin_id, text)
            except Exception as exc:
                logger.warning("Karta hisoboti yuborilmadi (%s): %s", admin_id, exc)
    except Exception:
        logger.exception("Startup karta hisobotida xato")
