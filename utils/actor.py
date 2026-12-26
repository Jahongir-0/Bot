"""Joriy amalni bajarayotgan admin (Telegram ID). Har bir update o'z vazifasida ishlagani uchun ContextVar xavfsiz.

Karta yaratilganda «kim qo'shgani» avtomatik yoziladi (barcha qo'shish yo'llari uchun: qo'lda, tezkor, ZIP, JSON).
"""
from __future__ import annotations

from contextvars import ContextVar
from typing import Optional

CURRENT_ADMIN: ContextVar[Optional[int]] = ContextVar("current_admin", default=None)


def set_current_admin(tg_id: Optional[int]) -> None:
    CURRENT_ADMIN.set(tg_id)


def get_current_admin() -> Optional[int]:
    return CURRENT_ADMIN.get()
