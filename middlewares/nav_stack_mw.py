"""«⬅️ Orqaga» tugmasini aynan kirilgan ekranga qaytaradigan middleware (utils/nav_stack.py bilan ishlaydi)."""
from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable, Dict, Optional

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from utils import nav_stack

logger = logging.getLogger(__name__)

_ADMIN_PREFIXES = ("adm:", "av2:")


def _pressed_button_text(event: CallbackQuery) -> Optional[str]:
    msg = event.message
    markup = getattr(msg, "reply_markup", None) if msg is not None else None
    if markup is None:
        return None
    try:
        for row in markup.inline_keyboard:
            for btn in row:
                if btn.callback_data == event.data:
                    return btn.text
    except Exception:
        return None
    return None


class NavStackMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        try:
            if isinstance(event, Message):
                u = event.from_user
                if u is not None and not u.is_bot:
                    text = event.text or ""
                    if event.chat.type == "private" or text.startswith("/"):
                        nav_stack.note_message(event.chat.id, u.id)
                return await handler(event, data)

            if isinstance(event, CallbackQuery) and event.message is not None and event.data:
                chat_id = event.message.chat.id
                user_id = event.from_user.id
                raw = event.data
                if raw.startswith("pg:") or raw == "noop":  # sahifa tanlash yangi ekran emas
                    return await handler(event, data)
                if nav_stack.is_back_text(_pressed_button_text(event)):
                    target = nav_stack.resolve_back(chat_id, user_id)
                    if target:
                        if not target.startswith(_ADMIN_PREFIXES):
                            state = data.get("state")
                            if state is not None:
                                try:
                                    await state.clear()
                                except Exception:
                                    pass
                        event = event.model_copy(update={"data": target})
                        return await handler(event, data)
                    # tarixda yo'q: eski (qattiq) manzil ishlaydi, lekin u ham tarixga yoziladi
                    nav_stack.note_callback(chat_id, user_id, raw)
                    return await handler(event, data)
                nav_stack.note_callback(chat_id, user_id, raw)
        except Exception as exc:  # pragma: no cover - navigatsiya xatosi botni to'xtatmasin
            logger.warning("NavStackMiddleware xatosi: %s", exc)
        return await handler(event, data)
