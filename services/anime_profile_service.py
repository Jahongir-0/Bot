import asyncio
import html
import logging
import re
import time
from typing import Any, Optional

import aiohttp

from services.card_service import normalize_name

logger = logging.getLogger(__name__)

_ENDPOINT = "https://graphql.anilist.co"
_TIMEOUT = aiohttp.ClientTimeout(total=8)
_CACHE_TTL_SECONDS = 6 * 60 * 60
_CACHE: dict[str, tuple[float, Optional[list[dict[str, Any]]]]] = {}
_PROFILE_CACHE: dict[tuple[str, str], tuple[float, Optional[dict[str, Any]]]] = {}
_LOOKUP_LOCK = asyncio.Lock()
_REQUEST_LOCK = asyncio.Lock()
_LAST_REQUEST_AT = 0.0

_LOOKUP_QUERY = """
query ($title: String!) {
  Media(search: $title, type: ANIME) {
    id
    title { romaji english native }
    characters(perPage: 50, sort: [ROLE, RELEVANCE]) {
      nodes {
        id
        name { full native alternative }
        description(asHtml: false)
      }
    }
  }
}
"""

_CHARACTER_QUERY = """
query ($name: String!) {
  Character(search: $name) {
    id
    name { full native alternative }
    description(asHtml: false)
    media(type: ANIME, perPage: 25, sort: POPULARITY_DESC) {
      nodes { title { romaji english native } }
    }
  }
}
"""


def _name_key(value: str) -> str:
    text = normalize_name(html.unescape(str(value or ""))).casefold()
    return re.sub(r"[^\w]+", " ", text, flags=re.UNICODE).strip()


def _name_matches(requested: str, names: list[str]) -> bool:
    wanted = _name_key(requested)
    wanted_tokens = wanted.split()
    for candidate in names:
        actual = _name_key(candidate)
        if actual == wanted:
            return True
        actual_tokens = actual.split()
        if wanted_tokens and len(wanted_tokens) == len(actual_tokens):
            if sorted(wanted_tokens) == sorted(actual_tokens):
                return True
    return False


def _clean_description(value: Any) -> str:
    text = html.unescape(str(value or ""))
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"[*_`~]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:1000]


def _aliases(node: dict[str, Any]) -> list[str]:
    name = node.get("name") if isinstance(node.get("name"), dict) else {}
    values = [name.get("full"), name.get("native"), *(name.get("alternative") or [])]
    aliases: list[str] = []
    seen: set[str] = set()
    for raw in values:
        value = normalize_name(str(raw or ""))[:64]
        key = value.casefold()
        if value and key not in seen:
            seen.add(key)
            aliases.append(value)
    return aliases


async def _wait_for_rate_limit() -> None:
    global _LAST_REQUEST_AT

    async with _REQUEST_LOCK:
        now = time.monotonic()
        delay = 0.35 - (now - _LAST_REQUEST_AT)
        if delay > 0:
            await asyncio.sleep(delay)
        _LAST_REQUEST_AT = time.monotonic()


class AnimeProfileService:
    @staticmethod
    async def _fetch_media(title: str) -> Optional[dict[str, Any]]:
        await _wait_for_rate_limit()
        async with aiohttp.ClientSession(timeout=_TIMEOUT) as session:
            async with session.post(
                _ENDPOINT,
                json={"query": _LOOKUP_QUERY, "variables": {"title": title}},
                headers={"Accept": "application/json"},
            ) as response:
                if response.status != 200:
                    raise RuntimeError(f"AniList HTTP {response.status}")
                payload = await response.json()
        errors = payload.get("errors")
        if errors:
            raise RuntimeError("AniList javobida xato")
        media = payload.get("data", {}).get("Media")
        return media if isinstance(media, dict) else None

    @staticmethod
    async def _fetch_character(name: str) -> Optional[dict[str, Any]]:
        await _wait_for_rate_limit()
        async with aiohttp.ClientSession(timeout=_TIMEOUT) as session:
            async with session.post(
                _ENDPOINT,
                json={"query": _CHARACTER_QUERY, "variables": {"name": name}},
                headers={"Accept": "application/json"},
            ) as response:
                if response.status != 200:
                    raise RuntimeError(f"AniList HTTP {response.status}")
                payload = await response.json()
        errors = payload.get("errors")
        if errors:
            raise RuntimeError("AniList javobida xato")
        character = payload.get("data", {}).get("Character")
        return character if isinstance(character, dict) else None

    @classmethod
    async def _characters_for_media(cls, anime_name: str) -> list[dict[str, Any]]:
        cache_key = _name_key(anime_name)
        now = time.monotonic()
        cached = _CACHE.get(cache_key)
        if cached and cached[0] > now:
            return cached[1] or []

        async with _LOOKUP_LOCK:
            cached = _CACHE.get(cache_key)
            now = time.monotonic()
            if cached and cached[0] > now:
                return cached[1] or []
            media = await cls._fetch_media(anime_name)
            characters = []
            if media:
                nodes = (media.get("characters") or {}).get("nodes") or []
                characters = [node for node in nodes if isinstance(node, dict)]
            _CACHE[cache_key] = (time.monotonic() + _CACHE_TTL_SECONDS, characters)
            return characters

    @classmethod
    async def find_profile(cls, anime_name: str, character_name: str) -> Optional[dict[str, Any]]:
        profile_key = (_name_key(anime_name), _name_key(character_name))
        now = time.monotonic()
        cached_profile = _PROFILE_CACHE.get(profile_key)
        if cached_profile and cached_profile[0] > now:
            return cached_profile[1]

        try:
            characters = await cls._characters_for_media(anime_name)
        except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError, ValueError) as exc:
            logger.warning("AniList profil qidiruvi muvaffaqiyatsiz: anime=%r character=%r: %s",
                           anime_name, character_name, exc)
            return None

        for node in characters:
            aliases = _aliases(node)
            if not _name_matches(character_name, aliases):
                continue
            description = _clean_description(node.get("description"))
            if not description and not aliases:
                return None
            profile = {
                "character_name": normalize_name(str((node.get("name") or {}).get("full") or character_name))[:128],
                "description": description,
                "aliases": aliases[:20],
                "source": f"AniList:{node.get('id')}" if node.get("id") else "AniList",
            }
            _PROFILE_CACHE[profile_key] = (time.monotonic() + _CACHE_TTL_SECONDS, profile)
            return profile

        try:
            node = await cls._fetch_character(character_name)
        except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError, ValueError) as exc:
            logger.warning(
                "AniList personaj qidiruvi muvaffaqiyatsiz: anime=%r character=%r: %s",
                anime_name,
                character_name,
                exc,
            )
            _PROFILE_CACHE[profile_key] = (time.monotonic() + 15 * 60, None)
            return None
        if node:
            wanted = _name_key(anime_name)
            media_titles = []
            for media in (node.get("media") or {}).get("nodes") or []:
                titles = media.get("title") if isinstance(media.get("title"), dict) else {}
                media_titles.extend(_name_key(str(value)) for value in titles.values() if value)
            aliases = _aliases(node)
            if _name_matches(character_name, aliases) and any(
                title == wanted or title.startswith(f"{wanted} ") for title in media_titles
            ):
                profile = {
                    "character_name": normalize_name(
                        str((node.get("name") or {}).get("full") or character_name)
                    )[:128],
                    "description": _clean_description(node.get("description")),
                    "aliases": aliases[:20],
                    "source": f"AniList:{node.get('id')}" if node.get("id") else "AniList",
                }
                _PROFILE_CACHE[profile_key] = (time.monotonic() + _CACHE_TTL_SECONDS, profile)
                return profile
        _PROFILE_CACHE[profile_key] = (time.monotonic() + _CACHE_TTL_SECONDS, None)
        return None
