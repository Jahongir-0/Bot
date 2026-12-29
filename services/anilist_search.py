"""Tez qo'shish uchun AniList qidiruvi: ism bo'yicha personajlar, o'zbekcha profil, rank tavsiyasi."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

import aiohttp

from services.anime_profile_service import AnimeProfileService, _build_profile, _name_key

logger = logging.getLogger(__name__)

_SEARCH_QUERY = """
query ($name: String!) {
  Page(perPage: 12) {
    characters(search: $name, sort: [SEARCH_MATCH, FAVOURITES_DESC]) {
      id
      favourites
      name { full native alternative }
      description(asHtml: false)
      dateOfBirth { year month day }
      age
      gender
      bloodType
      media(perPage: 6, sort: POPULARITY_DESC) {
        nodes { type countryOfOrigin title { romaji english } }
      }
    }
  }
}
"""

# Sevimlilar soni -> rank pog'onasi (6 ta rank uchun; kam bo'lsa oxirgisida to'xtaydi)
_FAVOURITE_STEPS = (300, 1_000, 3_000, 9_000, 25_000)


def parse_caption(text: str) -> tuple[str, str, str]:
    """«Personaj | Anime | rank» -> uch qism (yetishmagani bo'sh)."""
    parts = [" ".join(p.split()) for p in str(text or "").split("|")]
    parts += ["", "", ""]
    return parts[0][:128], parts[1][:128], parts[2][:32]


def suggest_rank_index(favourites: int, rank_count: int) -> int:
    level = sum(1 for step in _FAVOURITE_STEPS if int(favourites or 0) >= step)
    return max(0, min(level, rank_count - 1))


def media_type_of(media: dict[str, Any]) -> str:
    if str(media.get("type") or "").upper() != "MANGA":
        return "Anime"
    return {"KR": "Manhwa", "CN": "Manhua"}.get(str(media.get("countryOfOrigin") or ""), "Manga")


def _media_titles(media: dict[str, Any]) -> list[str]:
    title = media.get("title") or {}
    return [t for t in (title.get("english"), title.get("romaji")) if t]


def pick_media(node: dict[str, Any], anime_hint: str) -> Optional[dict[str, Any]]:
    """Admin yozgan asarga mos media; bo'lmasa eng mashhur anime, keyin birinchi media."""
    nodes = [m for m in ((node.get("media") or {}).get("nodes") or []) if _media_titles(m)]
    hint = _name_key(anime_hint)
    if hint:
        for media in nodes:
            if any(hint in _name_key(t) or _name_key(t) in hint for t in _media_titles(media)):
                return media
        return None
    return next((m for m in nodes if str(m.get("type")).upper() == "ANIME"), nodes[0] if nodes else None)


async def search_characters(name: str, anime_hint: str = "", limit: int = 6) -> list[dict[str, Any]]:
    """Mos personajlar ro'yxati. Tarmoq xatosida bo'sh ro'yxat."""
    try:
        payload = await AnimeProfileService._post_anilist(_SEARCH_QUERY, {"name": name})
    except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError, ValueError) as exc:
        logger.warning("AniList qidiruvi muvaffaqiyatsiz (%r): %s", name, exc)
        return []
    nodes = (((payload.get("data") or {}).get("Page") or {}).get("characters")) or []
    found = []
    for node in nodes:
        media = pick_media(node, anime_hint)
        full = str((node.get("name") or {}).get("full") or "").strip()
        if media is None or not full:
            continue
        found.append({"node": node, "name": full, "titles": _media_titles(media),
                      "media_type": media_type_of(media), "favourites": int(node.get("favourites") or 0)})
    return found[:limit]


async def build_profile(node: dict[str, Any], name: str) -> dict[str, Any]:
    """O'zbekcha tavsif, aliaslar va faktlar."""
    return await _build_profile(node, name)
