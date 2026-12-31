"""Chiqayotgan matnli oynalarga yagona sarlavha uslubini beradi."""
from __future__ import annotations

from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.methods import EditMessageText, SendMessage

from utils.screen_style import style_header


class ScreenStyleRequestMiddleware(BaseRequestMiddleware):
    async def __call__(self, make_request, bot, method):
        if isinstance(method, (SendMessage, EditMessageText)) and not method.entities:
            styled = style_header(method.text)
            if styled:
                method = method.model_copy(update={"text": styled})
        return await make_request(bot, method)
