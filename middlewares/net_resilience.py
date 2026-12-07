"""Tarmoq chidamliligi.

1) TelegramNetworkError ("Cannot connect to host api.telegram.org ... Connection reset by peer")
   odatda vaqtinchalik: eski (keep-alive) ulanish uzilgan yoki hosting tarmog'ida bir lahzalik uzilish.
   - Ulanish bosqichidagi xatolar (so'rov Telegramga umuman yetib bormagan) HAR QANDAY metod uchun
     2-3 marta qayta uriniladi (dublikat xavfi yo'q).
   - Boshqa tarmoq xatolari faqat o'qish metodlari (get*) uchun qayta uriniladi.
2) `harden_session` — eski ulanishlarni tezroq yopadi va IPv4 ni afzal ko'radi.
3) Inaccessible (48 soatdan eski) xabardan kelgan callback uchun `message` ni oddiy Message ga aylantiradi.
"""
from __future__ import annotations

import asyncio
import logging
import socket
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramNetworkError
from aiogram.types import CallbackQuery, Message, TelegramObject

logger = logging.getLogger(__name__)

_CONNECT_MARKERS = (
    "cannot connect to host",
    "clientconnectorerror",
    "connection reset by peer",
    "connection refused",
    "temporary failure in name resolution",
    "name or service not known",
    "server disconnected",
    "connection aborted",
    "broken pipe",
)
_RETRY_DELAYS = (0.4, 1.2, 2.5)

try:
    from aiogram.client.session.middlewares.base import BaseRequestMiddleware

    class NetworkRetryRequestMiddleware(BaseRequestMiddleware):
        async def __call__(self, make_request, bot, method):
            last_exc: Exception | None = None
            for attempt in range(len(_RETRY_DELAYS) + 1):
                try:
                    return await make_request(bot, method)
                except TelegramNetworkError as exc:
                    last_exc = exc
                    text = str(exc).lower()
                    name = type(method).__name__.lower()
                    is_connect = any(m in text for m in _CONNECT_MARKERS)
                    is_read = name.startswith("get")
                    if attempt >= len(_RETRY_DELAYS) or not (is_connect or is_read):
                        raise
                    logger.warning(
                        "Telegram tarmoq xatosi (%s), qayta urinish %s/%s: %s",
                        type(method).__name__, attempt + 1, len(_RETRY_DELAYS), exc,
                    )
                    await asyncio.sleep(_RETRY_DELAYS[attempt])
            if last_exc is not None:  # pragma: no cover
                raise last_exc

    RETRY_AVAILABLE = True
except Exception as exc:  # pragma: no cover
    logger.warning("Network retry middleware o'chirildi: %s", exc)
    NetworkRetryRequestMiddleware = None  # type: ignore
    RETRY_AVAILABLE = False


def harden_session(session: Any) -> None:
    """AiohttpSession ulanish sozlamalarini mustahkamlaydi (xato bo'lsa jim o'tadi)."""
    try:
        init = getattr(session, "_connector_init", None)
        if isinstance(init, dict):
            init.setdefault("family", socket.AF_INET)  # IPv6 muammolarini chetlab o'tadi
            init["keepalive_timeout"] = 15  # Telegram/proksi yopadigan eski ulanishni qayta ishlatmaslik
            init["enable_cleanup_closed"] = True
            init.setdefault("ttl_dns_cache", 120)
    except Exception as exc:  # pragma: no cover
        logger.debug("harden_session: %s", exc)


class InaccessibleMessageMiddleware(BaseMiddleware):
    """48 soatdan eski xabardan kelgan callback'da `callback.message` InaccessibleMessage bo'ladi
    (photo/answer/delete/edit_text yo'q). Uni oddiy Message ga aylantiramiz: chat va message_id bir xil,
    shuning uchun delete/answer/edit_text ishlayveradi."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        if isinstance(event, CallbackQuery):
            msg = event.message
            if msg is not None and not isinstance(msg, Message):
                try:
                    stub = Message(
                        message_id=msg.message_id,
                        date=datetime.now(timezone.utc),
                        chat=msg.chat,
                    )
                    bot = event.bot or data.get("bot")
                    if bot is not None:
                        stub = stub.as_(bot)
                    event = event.model_copy(update={"message": stub})
                except Exception as exc:  # pragma: no cover
                    logger.debug("InaccessibleMessage aylantirilmadi: %s", exc)
        return await handler(event, data)


# --- Tarmoq xatolari haqida adminga xabar: spam bo'lmasligi uchun cheklanadi ---------------------
_last_net_alert = 0.0
_net_error_count = 0


def register_network_error() -> int:
    """Tarmoq xatosini sanaydi; adminga xabar yuborish kerak bo'lsa (15 daqiqada 1 marta) soni qaytaradi, aks holda 0."""
    global _last_net_alert, _net_error_count
    _net_error_count += 1
    now = time.monotonic()
    if now - _last_net_alert >= 900:
        cnt = _net_error_count
        _net_error_count = 0
        _last_net_alert = now
        return cnt
    return 0
