"""Karta turlari (elementlar) va ularning ustunlik munosabati (jang uchun).

Tur karta metadatasida `element` kaliti bilan saqlanadi (admin o'zgartira oladi). Belgilanmagan bo'lsa,
personaj ID sidan barqaror tarzda avtomatik tanlanadi (har doim bir xil natija).
Ustunlik:  🔥 Olov > 🌍 Yer > 🌊 Suv > 🔥 Olov   |   ✨ Nur ⇄ 🌑 Qorong'u (bir-biriga ustun)
"""
from __future__ import annotations

import hashlib

ELEMENTS = ("fire", "earth", "water", "light", "dark")
LABELS = {
    "fire": "🔥 Olov",
    "earth": "🌍 Yer",
    "water": "🌊 Suv",
    "light": "✨ Nur",
    "dark": "🌑 Qorong‘u",
}
# kim kimdan ustun: key > value
BEATS = {"fire": "earth", "earth": "water", "water": "fire", "light": "dark", "dark": "light"}


def element_of(card) -> str:
    meta = getattr(card, "metadata_json", None)
    if isinstance(meta, dict) and meta.get("element") in ELEMENTS:
        return meta["element"]
    key = str(getattr(card, "character_id", None) or getattr(card, "character_name", "") or getattr(card, "id", 0))
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()
    return ELEMENTS[int(digest[:8], 16) % len(ELEMENTS)]


def element_label(card) -> str:
    return LABELS[element_of(card)]


def type_multiplier(attacker: str, defender: str, bonus_pct: int) -> float:
    """Ustun bo'lsa +bonus, ustun kelgan bo'lsa -bonus (taxminan teskari)."""
    bonus = max(0, int(bonus_pct)) / 100.0
    if BEATS.get(attacker) == defender:
        return 1.0 + bonus
    if BEATS.get(defender) == attacker:
        return 1.0 / (1.0 + bonus)
    return 1.0


def next_element(current: str) -> str:
    idx = ELEMENTS.index(current) if current in ELEMENTS else -1
    return ELEMENTS[(idx + 1) % len(ELEMENTS)]
