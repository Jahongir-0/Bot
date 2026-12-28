"""Chiqayotgan har bir klaviaturadagi sahifa raqamini bosiladigan qiladi."""
from __future__ import annotations

import logging

from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.types import InlineKeyboardMarkup

from utils.page_picker import attach_picker

logger = logging.getLogger(__name__)


class PagePickerRequestMiddleware(BaseRequestMiddleware):
    async def __call__(self, make_request, bot, method):
        markup = getattr(method, "reply_markup", None)
        if isinstance(markup, InlineKeyboardMarkup):
            try:
                updated = attach_picker(markup)
                if updated is not None:
                    method = method.model_copy(update={"reply_markup": updated})
            except Exception:  # pragma: no cover - sahifalash xatosi xabar yuborishni to'xtatmasin
                logger.warning("Sahifa tugmasini ulashda xato", exc_info=True)
        return await make_request(bot, method)
