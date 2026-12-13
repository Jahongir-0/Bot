"""Karta nomlari va tavsifini boshqa tillarga moslash (Card.i18n) va tarjimon lug'atini yangilash."""
from __future__ import annotations

import logging
from typing import Dict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.card import Card
from utils.translator import set_card_names

logger = logging.getLogger(__name__)


async def refresh_card_names(session: AsyncSession) -> int:
    """Tarjimasi bor kartalarning (personaj, anime, tavsif) asl nomi → tarjimasi xaritasini yangilaydi."""
    rows = (
        await session.execute(
            select(Card.character_name, Card.anime_name, Card.metadata_json, Card.i18n).where(Card.i18n.is_not(None), Card.is_deleted.is_(False))
        )
    ).all()
    maps: Dict[str, Dict[str, str]] = {"en": {}, "ru": {}}
    for char, anime, meta, i18n in rows:
        if not isinstance(i18n, dict):
            continue
        desc = (meta or {}).get("description") if isinstance(meta, dict) else None
        for lang in ("en", "ru"):
            tr = i18n.get(lang)
            if not isinstance(tr, dict):
                continue
            for src, key in ((char, "character_name"), (anime, "anime_name")):
                val = (tr.get(key) or "").strip()
                if src and val and val != src:
                    maps[lang][src] = val
            tdesc = (tr.get("description") or "").strip()
            if desc and tdesc:
                maps[lang][desc.strip()] = tdesc
                a, b = desc.strip().split("\n"), tdesc.split("\n")
                if len(a) == len(b):
                    for x, y in zip(a, b):
                        if len(x.strip()) >= 6 and x.strip() != y.strip():
                            maps[lang][x.strip()] = y.strip()
    for lang, m in maps.items():
        set_card_names(lang, m)
    return len(rows)


def parse_translation_input(text: str) -> Dict[str, str]:
    """1-qator personaj, 2-qator media/anime nomi, 3-qatordan keyin tavsif (ixtiyoriy)."""
    lines = [ln.strip() for ln in (text or "").split("\n")]
    lines = [ln for ln in lines]
    out: Dict[str, str] = {}
    if lines and lines[0]:
        out["character_name"] = lines[0][:128]
    if len(lines) > 1 and lines[1]:
        out["anime_name"] = lines[1][:128]
    if len(lines) > 2:
        desc = "\n".join(lines[2:]).strip()
        if desc:
            out["description"] = desc[:1500]
    return out
