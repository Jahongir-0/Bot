"""Guruhga drop xabarini yuborishning yagona joyi (jadval va qo'lda tashlash uchun bir xil)."""
from __future__ import annotations

import asyncio

from aiogram import Bot
from aiogram.exceptions import TelegramMigrateToChat, TelegramRetryAfter
from aiogram.types import Message
from sqlalchemy import update

from database.session import get_session
from models.schedule import ActiveDrop
from services.drop_service import DropService
from services.group_migration import apply_group_migrations
from utils.tg_helpers import send_card_message


async def deliver_drop(bot: Bot, chat_id: int, card, drop_id: int, caption: str) -> Message:
    """Xabarni yuboradi va drop'ga bog'laydi.

    Yuborib bo'lmasa drop bekor qilinadi (karta nusxasi qaytariladi) va xato yuqoriga uzatiladi.
    """
    target = chat_id
    try:
        try:
            message = await send_card_message(bot, target, card, caption)
        except TelegramRetryAfter as exc:
            await asyncio.sleep(float(exc.retry_after) + 0.5)
            message = await send_card_message(bot, target, card, caption)
        except TelegramMigrateToChat as exc:
            target = int(exc.migrate_to_chat_id)
            async with get_session() as session:
                await apply_group_migrations(session, [(chat_id, target)])
                await session.commit()
            message = await send_card_message(bot, target, card, caption)
    except Exception:
        async with get_session() as session:
            await DropService.discard_failed_drop(session, drop_id)
            await session.commit()
        raise

    async with get_session() as session:
        await session.execute(
            update(ActiveDrop)
            .where(ActiveDrop.id == drop_id)
            .values(telegram_message_id=message.message_id, telegram_chat_id=target)
        )
        await session.commit()
    return message
