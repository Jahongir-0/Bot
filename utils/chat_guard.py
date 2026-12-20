"""Guruhdagi "bot haydalgan" va "xabar yuborish huquqi yo'q" xatolarini markazlashtirilgan boshqarish.

Muammo: bot guruhdan haydalsa yoki yozish huquqi olib tashlansa, har bir buyruqda Telegram xato qaytaradi
va super adminlarga har safar "BOTDA XATOLIK ANIQLANDI" xabari borardi.

Yechim:
  - haydalgan guruh bazada darhol "kicked" deb belgilanadi (drop/e'lon yuborilmaydi);
  - yozish huquqi yo'q guruh vaqtincha "mute" qilinadi (buyruqlar jim o'tkazib yuboriladi, xato spam bo'lmaydi);
  - huquq qaytarilsa (my_chat_member) mute bekor qilinadi, bo'lmasa MUTE_TTL dan keyin qayta uriniladi.
"""
from __future__ import annotations

import logging
import time
from typing import Dict, Optional

from aiogram import Bot

logger = logging.getLogger(__name__)

MUTE_TTL = 30 * 60  # soniya: yozish huquqi yo'q guruhga shuncha vaqt javob berilmaydi

_MUTED: Dict[int, float] = {}

_KICKED_MARKERS = (
    "bot was kicked from the",
    "bot is not a member of the",
    "chat not found",
    "the group chat was deleted",
    "group chat was upgraded",
)

_NO_RIGHTS_MARKERS = (
    "not enough rights to send",
    "have no rights to send",
    "chat_write_forbidden",
    "need administrator rights in the channel chat",
    "bot is not allowed to send",
)


def is_kicked_error(exc: BaseException) -> bool:
    low = str(exc).lower()
    return any(m in low for m in _KICKED_MARKERS)


def is_no_rights_error(exc: BaseException) -> bool:
    low = str(exc).lower()
    return any(m in low for m in _NO_RIGHTS_MARKERS)


def mute_chat(chat_id: int, seconds: float = MUTE_TTL) -> None:
    _MUTED[chat_id] = time.monotonic() + seconds


def unmute_chat(chat_id: int) -> None:
    _MUTED.pop(chat_id, None)


def is_muted(chat_id: Optional[int]) -> bool:
    if chat_id is None:
        return False
    until = _MUTED.get(chat_id)
    if until is None:
        return False
    if until <= time.monotonic():
        _MUTED.pop(chat_id, None)
        return False
    return True


def muted_chat_ids() -> list:
    now = time.monotonic()
    return [cid for cid, until in list(_MUTED.items()) if until > now]


async def _set_group_state(chat_id: int, *, kicked: bool, reason: str) -> None:
    """Guruh holatini bazaga yozadi (xato bo'lsa jim o'tadi)."""
    try:
        from sqlalchemy import select

        from database.session import get_session
        from models.base import utcnow
        from models.group import Group

        async with get_session() as session:
            group = (
                await session.execute(select(Group).where(Group.telegram_chat_id == chat_id))
            ).scalar_one_or_none()
            if group is None:
                return
            group.status_reason = reason[:255]
            if kicked:
                group.is_active = False
                group.bot_status = "kicked"
                group.left_at = utcnow()
            await session.commit()
        if kicked:
            try:
                from services.ranking_service import RankingService

                RankingService.invalidate_cache()
            except Exception:  # pragma: no cover
                pass
    except Exception as exc:  # pragma: no cover
        logger.warning("Guruh holatini yozib bo'lmadi (%s): %s", chat_id, exc)


async def handle_chat_access_error(exc: BaseException, chat_id: Optional[int]) -> Optional[str]:
    """Xato guruhga kirish muammosi bo'lsa — qayta ishlaydi va 'kicked' / 'no_rights' qaytaradi, aks holda None."""
    if chat_id is None or chat_id >= 0:  # faqat guruh/supergroup/kanal (manfiy ID)
        return None
    if is_kicked_error(exc):
        logger.warning("Bot guruhdan haydalgan (%s): %s", chat_id, exc)
        await _set_group_state(chat_id, kicked=True, reason="Bot guruhdan chiqarilgan (Telegram xatosi)")
        unmute_chat(chat_id)
        return "kicked"
    if is_no_rights_error(exc):
        logger.warning("Guruhda yozish huquqi yo'q (%s): %s", chat_id, exc)
        mute_chat(chat_id)
        await _set_group_state(chat_id, kicked=False, reason="Botda xabar yuborish huquqi yo'q")
        return "no_rights"
    return None


NO_RIGHTS_HELP = (
    "⚠️ <b>Botda bu guruhga yozish huquqi yo‘q.</b>\n\n"
    "Guruh adminiga ayting: guruh sozlamalari → Administratorlar → botni tanlab, "
    "«Xabarlarni yuborish» (agar guruh cheklangan bo‘lsa) va «Xabarlarni o‘chirish» ruxsatlarini yoqsin. "
    "Huquq berilgach bot avtomatik ishga tushadi, tekshirish uchun guruhda /huquq yozing."
)


async def tell_user_privately(bot: Bot, user_id: Optional[int], text: str) -> None:
    """Guruhga yozib bo'lmasa, buyruq bergan foydalanuvchiga shaxsiyda xabar (u botni /start qilgan bo'lsa)."""
    if not user_id:
        return
    try:
        await bot.send_message(user_id, text)
    except Exception:
        pass
