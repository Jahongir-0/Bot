"""Ilova bo'ylab ulashiladigan aiohttp kalitlari (aylanma import bo'lmasligi uchun alohida fayl)."""
from aiogram import Bot
from aiohttp import web

BOT = web.AppKey("bot", Bot)
TOKEN = web.AppKey("token", str)


def public_url() -> str:
    """Mini App'ning https manzili (WEBAPP_URL yoki Railway domeni). Bo'lmasa bo'sh qator."""
    import os

    url = os.getenv("WEBAPP_URL", "").strip().rstrip("/")
    if not url and os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip():
        url = f"https://{os.getenv('RAILWAY_PUBLIC_DOMAIN').strip()}"
    return url if url.startswith("https://") else ""
