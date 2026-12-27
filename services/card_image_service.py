"""WebApp orqali yuklangan rasmlarni Telegram'da saqlab qo'yish.

Railway diski vaqtinchalik: qayta deploy bo'lganda ``webapp/uploads`` tozalanadi. Shu sabab har bir
«local:» rasm Telegram'ga bir marta yuborilib, ``file_id`` bazaga yoziladi (rasm endi yo'qolmaydi).
"""
from __future__ import annotations

import asyncio
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramRetryAfter
from aiogram.types import FSInputFile
from sqlalchemy import select, update

from database.session import get_session
from models.card import Card
from utils.tg_helpers import _resolve_local_upload, safe_delete

logger = logging.getLogger(__name__)

_lock = asyncio.Lock()


async def persist_local_images(bot: Bot, chat_id: int) -> int:
    """file_id si yo'q «local:» rasmlarni saqlaydi. Saqlanganlar sonini qaytaradi."""
    async with _lock:
        async with get_session() as session:
            rows = (
                await session.execute(
                    select(Card.id, Card.image).where(Card.image.like("local:%"), Card.image_file_id.is_(None))
                )
            ).all()
        saved = missing = 0
        for card_id, image in rows:
            path = _resolve_local_upload(image)
            if path is None:
                missing += 1
                continue
            try:
                try:
                    message = await bot.send_photo(chat_id, FSInputFile(str(path)), disable_notification=True)
                except TelegramRetryAfter as exc:
                    await asyncio.sleep(exc.retry_after)
                    message = await bot.send_photo(chat_id, FSInputFile(str(path)), disable_notification=True)
                async with get_session() as session:
                    await session.execute(
                        update(Card)
                        .where(Card.id == card_id, Card.image == image, Card.image_file_id.is_(None))
                        .values(image_file_id=message.photo[-1].file_id)
                    )
                    await session.commit()
                saved += 1
                await safe_delete(bot, chat_id, message.message_id)
            except Exception:
                logger.warning("Karta #%s rasmini Telegram'da saqlab bo'lmadi", card_id, exc_info=True)
            await asyncio.sleep(0.5)
        if missing:
            logger.warning("%s ta kartaning rasm fayli diskda yo'q — rasmini qayta yuklash kerak", missing)
        return saved
