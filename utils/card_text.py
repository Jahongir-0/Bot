"""Karta matnlari uchun tozalash va moslik yordamchilari."""
from __future__ import annotations

import re

_FIELDS = (
    "character_name|media_name|media_type|rank_id|aliases|description|birthday|age|height|weight|"
    "personality|abilities|history|score|rank_reason"
)
# Tavsif oxiriga JSON'ning qolgan qismi yopishib qolgan joy: ...gapi.", "age": "16 ...
_JSON_TAIL = re.compile(rf'["”]?\s*,?\s*["“](?:{_FIELDS})["”]\s*:', re.IGNORECASE)


def clean_description(value: str) -> str:
    """Tavsifdan xom JSON qoldig'ini kesib tashlaydi (toza matn o'zgarmaydi)."""
    text = str(value or "").strip()
    found = _JSON_TAIL.search(text)
    if not found:
        return text
    text = text[: found.start()]
    text = re.sub(r'^\s*["“]?description["”]?\s*:\s*["“]?', "", text)
    return text.strip().rstrip('",{[ ').strip()


def same_character(first: str, second: str) -> bool:
    """«Gojo» va «Gojo Satoru» bir personaj; «Mem Cho» va «Aqua Hoshino» emas."""
    a = set(re.split(r"[\s\-]+", str(first or "").casefold().strip())) - {""}
    b = set(re.split(r"[\s\-]+", str(second or "").casefold().strip())) - {""}
    return bool(a and b) and (a <= b or b <= a)
