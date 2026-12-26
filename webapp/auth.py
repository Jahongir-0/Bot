"""Telegram Mini App initData tekshiruvi, imzolangan havolalar va yuklama xavfsizligi."""
import hashlib
import hmac
import ipaddress
import json
import time
from typing import Optional
from urllib.parse import parse_qsl, urlparse


def verify_init_data(init_data: str, bot_token: str, max_age: int = 86400) -> Optional[dict]:
    """Imzo to'g'ri va yangi bo'lsa Telegram foydalanuvchisini qaytaradi."""
    if not init_data or not bot_token:
        return None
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
    except (KeyError, ValueError, TypeError):
        return None


def sign(card_id: int, bot_token: str) -> str:
    return hmac.new(bot_token.encode(), f"img:{card_id}".encode(), hashlib.sha256).hexdigest()[:24]


def sign_upload(filename: str, bot_token: str) -> str:
    return hmac.new(bot_token.encode(), f"upl:{filename}".encode(), hashlib.sha256).hexdigest()[:24]


_LAST: dict[str, float] = {}


def too_fast(key: str, now: float, gap: float = 0.65) -> bool:
    """Bitta foydalanuvchi so'rovlari orasida kamida `gap` soniya bo'lishi kerak."""
    if now - _LAST.get(key, float("-inf")) < gap:
        return True
    if len(_LAST) > 5000:
        for old in [k for k, seen in _LAST.items() if now - seen >= 10.0]:
            del _LAST[old]
    _LAST[key] = now
    return False


def detect_image_ext(data: bytes) -> Optional[str]:
    """Magic-byte bo'yicha rasm formatini aniqlaydi (soxta fayllarni rad etadi)."""
    if len(data) < 12:
        return None
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    return None


def content_type_for_ext(ext: str) -> str:
    return {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".gif": "image/gif",
    }.get(ext.lower(), "image/jpeg")


def safe_http_url(url: str) -> bool:
    """Faqat xavfsiz tashqi http/https havolalarga ruxsat beradi."""
    if not url or len(url) > 512:
        return False
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.strip().lower()
    if host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith(".local"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast:
            return False
    except ValueError:
        pass
    return True
