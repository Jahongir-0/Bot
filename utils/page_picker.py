"""Sahifa raqami tugmasi: «3/12» bosilsa barcha sahifalar raqami chiqadi.

Har bir ro'yxatga alohida kod yozilmaydi: chiqayotgan klaviaturadagi «p/N» tugmasi va yonidagi
strelkalardan sahifa maydoni aniqlanadi. Raqam tanlanganda asl ro'yxatning o'z callback'i ishlaydi,
shuning uchun filtr va saralash saqlanib qoladi.
"""
from __future__ import annotations

import re
from typing import List, Optional

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

PREFIX = "pg"
CHUNK = 30
PER_ROW = 5
_INDICATOR = re.compile(r"^(?:📄\s*)?(\d+)\s*/\s*(\d+)$")
_NUMBER = re.compile(r"^(?:·\s*)?\d+(?:\s*·)?$")
_PREV, _NEXT = ("⬅", "◀"), ("➡", "▶")


def _page_field(indicator: str, row, page: int) -> Optional[tuple[str, int]]:
    """(strelka callback'i, sahifa turgan maydon raqami)."""
    found: Optional[set] = None
    template = None
    for button in row:
        data = button.callback_data or ""
        if button.text.startswith(_PREV):
            wanted = str(page - 1)
        elif button.text.startswith(_NEXT):
            wanted = str(page + 1)
        else:
            continue
        fields = {i for i, part in enumerate(data.split(":")) if i >= 2 and part == wanted}
        found = fields if found is None else found & fields
        template = data
    if not found or template is None:
        return None
    own = indicator.split(":")
    exact = {i for i in found if len(own) == len(template.split(":")) and own[i] == str(page)}
    return template, max(exact or found)


def attach_picker(markup: InlineKeyboardMarkup) -> Optional[InlineKeyboardMarkup]:
    """«p/N» tugmasini sahifa tanlashga ulaydi. O'zgarish bo'lmasa None."""
    rows: List[List[InlineKeyboardButton]] = [list(r) for r in markup.inline_keyboard]
    changed = False
    for row in rows:
        for index, button in enumerate(row):
            match = _INDICATOR.match(button.text or "")
            data = button.callback_data or ""
            # «jump» tugmalari raqamni yozib o'tishni o'zi qiladi
            if not match or not data or data.startswith(PREFIX + ":") or ":jump:" in data:
                continue
            page, pages = int(match[1]), int(match[2])
            found = _page_field(data, row, page) if pages > 2 else None
            if found is None:
                continue
            template, field = found
            owner = template.split(":")[1]
            if not owner.isdigit():
                continue
            row[index] = button.model_copy(update={"callback_data": f"{PREFIX}:{owner}:{page}:{pages}:{field}"})
            changed = True
    return InlineKeyboardMarkup(inline_keyboard=rows) if changed else None


def picker_grid(markup: InlineKeyboardMarkup, owner: int, page: int, pages: int, field: int) -> Optional[InlineKeyboardMarkup]:
    """Joriy klaviaturadan raqamlar jadvalini tuzadi."""
    template = None
    for row in markup.inline_keyboard:
        for button in row:
            data = button.callback_data or ""
            text = button.text or ""
            if data.startswith(PREFIX + ":") or not (text.startswith(_PREV + _NEXT) or _NUMBER.match(text)):
                continue
            parts = data.split(":")
            if len(parts) > field and parts[1] == str(owner) and parts[field].isdigit():
                template = parts
                break
        if template:
            break
    if template is None:
        return None

    def target(number: int) -> str:
        parts = list(template)
        parts[field] = str(number)
        return ":".join(parts)

    page = min(max(1, page), pages)
    start = (page - 1) // CHUNK * CHUNK + 1
    end = min(pages, start + CHUNK - 1)
    numbers = [
        InlineKeyboardButton(text=f"· {n} ·" if n == page else str(n), callback_data=target(n))
        for n in range(start, end + 1)
    ]
    rows = [numbers[i : i + PER_ROW] for i in range(0, len(numbers), PER_ROW)]
    nav = []
    if start > 1:
        first = max(1, start - CHUNK)
        nav.append(InlineKeyboardButton(text=f"⏪ {first}–{start - 1}", callback_data=f"{PREFIX}:{owner}:{first}:{pages}:{field}"))
    if end < pages:
        nav.append(InlineKeyboardButton(text=f"{end + 1}–{min(pages, end + CHUNK)} ⏩", callback_data=f"{PREFIX}:{owner}:{end + 1}:{pages}:{field}"))
    if nav:
        rows.append(nav)
    return InlineKeyboardMarkup(inline_keyboard=rows)
