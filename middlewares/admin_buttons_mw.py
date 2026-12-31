"""Admin klaviaturalaridan huquqi yo'q tugmalarni olib tashlaydi (barcha oynalar uchun bitta joy)."""
from __future__ import annotations

import logging

from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.types import InlineKeyboardMarkup

from database.session import get_session
from keyboards.panel import button_allowed
from services.community_service import CommunityService

logger = logging.getLogger(__name__)

_ADMIN_PREFIXES = ("av2:", "adm:", "sug:", "bst:")


def _owner_of(markup: InlineKeyboardMarkup) -> int | None:
    for row in markup.inline_keyboard:
        for button in row:
            data = button.callback_data or ""
            parts = data.split(":")
            if data.startswith(_ADMIN_PREFIXES) and len(parts) > 2 and parts[1].isdigit():
                return int(parts[1])
    return None


def filter_markup(markup: InlineKeyboardMarkup, perms: set) -> InlineKeyboardMarkup | None:
    """Ruxsatsiz tugmalarsiz klaviatura; hech narsa o'zgarmasa None."""
    rows, changed = [], False
    for row in markup.inline_keyboard:
        kept = [
            b for b in row
            if not (b.callback_data or "").startswith(_ADMIN_PREFIXES) or button_allowed(b.callback_data, perms)
        ]
        changed = changed or len(kept) != len(row)
        if kept:
            rows.append(kept)
    return InlineKeyboardMarkup(inline_keyboard=rows) if changed else None


class AdminButtonsRequestMiddleware(BaseRequestMiddleware):
    async def __call__(self, make_request, bot, method):
        markup = getattr(method, "reply_markup", None)
        if isinstance(markup, InlineKeyboardMarkup):
            owner = _owner_of(markup)
            if owner is not None:
                try:
                    async with get_session() as session:
                        is_admin, perms = await CommunityService.get_admin_permissions(session, owner)
                    # Admin bo'lmaganlarning oddiy tugmalari (masalan taklif yuborish) o'zgarmaydi
                    updated = filter_markup(markup, perms) if is_admin else None
                    if updated is not None:
                        method = method.model_copy(update={"reply_markup": updated})
                except Exception:  # pragma: no cover - filtr xatosi xabarni to'xtatmaydi; server baribir tekshiradi
                    logger.warning("Admin tugmalarini filtrlashda xato", exc_info=True)
        return await make_request(bot, method)
