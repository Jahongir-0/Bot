"""Telegram Mini App initData tekshiruvi va imzolangan havolalar."""
import hashlib
import hmac
import json
import time
from typing import Optional
from urllib.parse import parse_qsl


def verify_init_data(init_data: str, bot_token: str, max_age: int = 86400) -> Optional[dict]:
    """Imzo to'g'ri va yangi bo'lsa Telegram foydalanuvchisini qaytaradi."""
    try:
        data = dict(parse_qsl(init_data, strict_parsing=True))
        received = data.pop("hash")
        check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
        secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
        expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected.encode(), received.encode()):
            return None
        if time.time() - int(data["auth_date"]) > max_age:
            return None
        return json.loads(data["user"])
    except (KeyError, ValueError):
        return None


def sign(card_id: int, bot_token: str) -> str:
    return hmac.new(bot_token.encode(), f"img:{card_id}".encode(), hashlib.sha256).hexdigest()[:24]


_LAST: dict[str, float] = {}


def too_fast(key: str, now: float, gap: float = 0.7) -> bool:
    """Bitta foydalanuvchi so'rovlari orasida kamida `gap` soniya bo'lishi kerak."""
    if now - _LAST.get(key, float("-inf")) < gap:
        return True
    if len(_LAST) > 5000:  # xotira o'smasligi uchun eskilarini tozalaymiz
        for old in [k for k, seen in _LAST.items() if now - seen >= gap]:
            del _LAST[old]
    _LAST[key] = now
    return False
