import hashlib
import logging
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, TelegramObject

from database.redis_client import get_lock_manager

logger = logging.getLogger(__name__)


def callback_replay_key(user_id: int, raw_data: str) -> str:
    cb_hash = hashlib.sha1((raw_data or "").encode("utf-8")).hexdigest()[:12]
    return f"cb_replay:{int(user_id)}:{cb_hash}"


# Coin/karta harakatlantiradigan amallar: tugagandan keyin ham biroz uzoqroq himoyalanadi.
_RISKY_ACTIONS = frozenset(
    {"go", "buy", "confirm", "accept", "claim", "bid", "open", "buy_coins", "buy_stars", "mines_cash", "ok", "appr", "pay"}
)
_RISKY_SUFFIXES = ("_go", "_do", "_exec")
RISKY_DEBOUNCE_SECONDS = 3.0
DEFAULT_DEBOUNCE_SECONDS = 0.8
_IN_FLIGHT_TTL_MS = 60_000


def debounce_seconds(raw_data: str) -> float:
    """Tugma turiga qarab takroriy bosishdan himoya vaqti."""
    for part in (raw_data or "").split(":")[1:4]:
        if part in _RISKY_ACTIONS or part.endswith(_RISKY_SUFFIXES):
            return RISKY_DEBOUNCE_SECONDS
    return DEFAULT_DEBOUNCE_SECONDS


class CallbackSecurityMiddleware(BaseMiddleware):
    """
    Protects against:
    1. Duplicate callback / double-tap replay.
    2. Unauthorized users clicking another user's inline buttons (owner_id verification).
    """

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        if not isinstance(event, CallbackQuery):
            return await handler(event, data)

        raw_data = event.data or ""
        user_id = event.from_user.id

        # Ownership enforcement for callbacks formatted with prefix:owner_id:...
        # Public callbacks (like `drop:claim:<drop_id>`) do not start with a user owner_id.
        parts = raw_data.split(":")
        public_prefixes = {"drop", "evt"}
        if len(parts) >= 2 and parts[0] not in public_prefixes and parts[1].isdigit():
            owner_id = int(parts[1])
            if owner_id != user_id:
                logger.warning(
                    "Blocked unauthorized callback click: actor=%s owner=%s data=%s",
                    user_id,
                    owner_id,
                    raw_data,
                )
                await event.answer(
                    "⛔ Bu tugma faqat egasi uchun! O‘z profilingizni /me orqali oching.",
                    show_alert=True,
                )
                return None

        # The same callback may be present in several messages/chats. Use the
        # callback and actor as the identity so a cross-chat double tap cannot
        # execute the same mutating operation concurrently.
        dedupe_key = callback_replay_key(user_id, raw_data)
        limiter = get_lock_manager()
        # Qulf faqat amal bajarilayotgan paytda ushlanadi va tugashi bilan bo'shaydi.
        async with limiter.lock(dedupe_key, ttl_ms=_IN_FLIGHT_TTL_MS) as acquired:
            if not acquired or not await limiter.check_and_set_cooldown(dedupe_key, seconds=debounce_seconds(raw_data)):
                await event.answer("⏳ So‘rov bajarilmoqda...", show_alert=False)
                return None
            return await handler(event, data)
