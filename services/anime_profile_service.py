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
_TRANSLATE_ENDPOINT = "https://translate.googleapis.com/translate_a/single"
_FALLBACK_TRANSLATE_ENDPOINT = "https://api.mymemory.translated.net/get"
_TIMEOUT = aiohttp.ClientTimeout(total=8)
_CACHE_TTL_SECONDS = 6 * 60 * 60
_CACHE: dict[str, tuple[float, Optional[list[dict[str, Any]]]]] = {}
_PROFILE_CACHE: dict[tuple[str, str], tuple[float, Optional[dict[str, Any]]]] = {}
_TRANSLATION_CACHE: dict[str, tuple[float, str]] = {}
_LOOKUP_LOCK = asyncio.Lock()
_REQUEST_LOCK = asyncio.Lock()
_TRANSLATION_LOCK = asyncio.Lock()
_LAST_REQUEST_AT = 0.0
_LAST_TRANSLATION_AT = 0.0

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
        dateOfBirth { year month day }
        age
        gender
        bloodType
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
    dateOfBirth { year month day }
    age
    gender
    bloodType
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


_UZ_WORDS = re.compile(
    r"\b(va|bilan|uchun|uning|bo[‘’ʻ']lib|qahramon|qahramoni|o[‘’ʻ']rta|tug[‘’ʻ']ilgan|hisoblanadi|esa|ham|yilda|edi)\b"
)


def _looks_uzbek(value: str) -> bool:
    """Matn lotin yozuvidagi o'zbekchami (inglizcha/ruscha matn adashib o'tmasin)."""
    text = str(value or "").casefold()
    markers = len(_UZ_WORDS.findall(text))
    if re.search(r"[og][‘’ʻ']", text):
        return markers >= 1
    return markers >= 2


def _translation_chunks(value: str, limit: int = 430) -> list[str]:
    chunks: list[str] = []
    current = ""
    for sentence in re.split(r"(?<=[.!?;])\s+", value):
        if len(sentence) <= limit and len(current) + len(sentence) + 1 <= limit:
            current = f"{current} {sentence}".strip()
            continue
        if current:
            chunks.append(current)
            current = ""
        while len(sentence) > limit:
            split_at = sentence.rfind(" ", 0, limit)
            if split_at < limit // 2:
                split_at = limit
            chunks.append(sentence[:split_at].strip())
            sentence = sentence[split_at:].strip()
        current = sentence
    if current:
        chunks.append(current)
    return chunks


async def _mymemory_translate(session: aiohttp.ClientSession, value: str) -> str:
    translated_parts: list[str] = []
    for chunk in _translation_chunks(value):
        async with session.get(
            _FALLBACK_TRANSLATE_ENDPOINT,
            params={"q": chunk, "langpair": "en|uz"},
            headers={"Accept": "application/json"},
        ) as response:
            if response.status != 200:
                raise RuntimeError(f"zaxira tarjima HTTP {response.status}")
            payload = await response.json(content_type=None)
        if not isinstance(payload, dict) or int(payload.get("responseStatus") or 0) != 200:
            raise RuntimeError(str(payload.get("responseDetails") or "zaxira tarjima javobida xato"))
        if payload.get("quotaFinished"):
            raise RuntimeError("zaxira tarjima kunlik limiti tugadi")
        response_data = payload.get("responseData")
        translated = html.unescape(
            str(response_data.get("translatedText") or "").strip()
            if isinstance(response_data, dict)
            else ""
        )
        if not translated or translated == "QUERY LENGTH LIMIT EXCEEDED":
            raise ValueError("zaxira tarjima bo'sh javob qaytardi")
        translated_parts.append(translated)
    return " ".join(translated_parts).strip()


async def _translate_to_uzbek(value: str) -> tuple[str, bool]:
    global _LAST_TRANSLATION_AT

    text = _clean_description(value)
    if not text:
        return "", True
    if _looks_uzbek(text):
        return text, True
    now = time.monotonic()
    cached = _TRANSLATION_CACHE.get(text)
    if cached and cached[0] > now:
        translated = cached[1]
        return translated, translated != text

    async with _TRANSLATION_LOCK:
        now = time.monotonic()
        cached = _TRANSLATION_CACHE.get(text)
        if cached and cached[0] > now:
            translated = cached[1]
            return translated, translated != text
        delay = 0.15 - (now - _LAST_TRANSLATION_AT)
        if delay > 0:
            await asyncio.sleep(delay)
        _LAST_TRANSLATION_AT = time.monotonic()
        try:
            async with aiohttp.ClientSession(timeout=_TIMEOUT) as session:
                try:
                    async with session.get(
                        _TRANSLATE_ENDPOINT,
                        params={
                            "client": "gtx",
                            "sl": "auto",
                            "tl": "uz",
                            "dt": "t",
                            "q": text[:1000],
                        },
                        headers={"Accept": "application/json"},
                    ) as response:
                        if response.status != 200:
                            raise RuntimeError(f"tarjima HTTP {response.status}")
                        payload = await response.json(content_type=None)
                    chunks = payload[0] if isinstance(payload, list) and payload else []
                    translated = "".join(
                        str(item[0])
                        for item in chunks
                        if isinstance(item, list) and item and item[0]
                    ).strip()
                    if not translated:
                        raise ValueError("bo'sh tarjima javobi")
                except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError, TypeError, ValueError) as exc:
                    logger.info("Asosiy tarjima manbasi ishlamadi, zaxira ishlatiladi: %s", exc)
                    translated = await _mymemory_translate(session, text)
            translated = re.sub(r"\s+", " ", translated).strip()[:1000]
            _TRANSLATION_CACHE[text] = (time.monotonic() + _CACHE_TTL_SECONDS, translated)
            return translated, True
        except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError, TypeError, ValueError) as exc:
            logger.warning("AniList tavsifini o'zbekchaga tarjima qilib bo'lmadi: %s", exc)
            _TRANSLATION_CACHE[text] = (time.monotonic() + 15 * 60, text)
            return text, False


def _uzbek_facts(node: dict[str, Any]) -> list[dict[str, str]]:
    facts: list[dict[str, str]] = []
    birthday = node.get("dateOfBirth")
    if isinstance(birthday, dict):
        day = birthday.get("day")
        month = birthday.get("month")
        year = birthday.get("year")
        months = (
            "",
            "yanvar",
            "fevral",
            "mart",
            "aprel",
            "may",
            "iyun",
            "iyul",
            "avgust",
            "sentabr",
            "oktabr",
            "noyabr",
            "dekabr",
        )
        value = ""
        if isinstance(month, int) and 1 <= month < len(months):
            value = f"{day}-{months[month]}" if day else months[month]
            if year:
                value += f", {year}-yil"
        elif year:
            value = f"{year}-yil"
        if value:
            facts.append({"label": "Tug‘ilgan sanasi", "value": value})

    gender = str(node.get("gender") or "").strip().casefold()
    if gender:
        facts.append({
            "label": "Jinsi",
            "value": {
                "male": "Erkak",
                "female": "Ayol",
                "non-binary": "Nobinar",
            }.get(gender, str(node.get("gender") or "").strip()),
        })
    age = str(node.get("age") or "").strip()
    if age:
        facts.append({"label": "Yoshi", "value": age[:80]})
    blood_type = str(node.get("bloodType") or "").strip()
    if blood_type:
        facts.append({"label": "Qon guruhi", "value": blood_type[:16]})
    return facts


async def _build_profile(node: dict[str, Any], fallback_name: str) -> dict[str, Any]:
    original_description = _clean_description(node.get("description"))
    description, translated = await _translate_to_uzbek(original_description)
    if not translated:
        description = ""  # inglizcha matn saqlanmaydi; keyingi ishga tushishda qayta tarjima qilinadi
    return {
        "character_name": normalize_name(
            str((node.get("name") or {}).get("full") or fallback_name)
        )[:128],
        "description": description,
        "aliases": _aliases(node)[:20],
        "facts": _uzbek_facts(node),
        "language": "uz" if translated else "original",
        "source": f"AniList:{node.get('id')}" if node.get("id") else "AniList",
    }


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
        delay = 0.75 - (now - _LAST_REQUEST_AT)
        if delay > 0:
            await asyncio.sleep(delay)
        _LAST_REQUEST_AT = time.monotonic()


class AnimeProfileService:
    @staticmethod
    async def _fetch_media(title: str, kind: str = "ANIME") -> Optional[dict[str, Any]]:
        payload = await AnimeProfileService._post_anilist(
            _LOOKUP_QUERY.replace("type: ANIME", f"type: {kind}"), {"title": title}
        )
        errors = payload.get("errors")
        if errors:
            raise RuntimeError("AniList javobida xato")
        media = payload.get("data", {}).get("Media")
        return media if isinstance(media, dict) else None

    @staticmethod
    async def _fetch_character(name: str, kind: str = "ANIME") -> Optional[dict[str, Any]]:
        payload = await AnimeProfileService._post_anilist(
            _CHARACTER_QUERY.replace("type: ANIME", f"type: {kind}"), {"name": name}
        )
        errors = payload.get("errors")
        if errors:
            raise RuntimeError("AniList javobida xato")
        character = payload.get("data", {}).get("Character")
        return character if isinstance(character, dict) else None

    @staticmethod
    async def _post_anilist(query: str, variables: dict[str, str]) -> dict[str, Any]:
        for attempt in range(3):
            await _wait_for_rate_limit()
            async with aiohttp.ClientSession(timeout=_TIMEOUT) as session:
                async with session.post(
                    _ENDPOINT,
                    json={"query": query, "variables": variables},
                    headers={"Accept": "application/json"},
                ) as response:
                    if response.status == 429 and attempt < 2:
                        retry_after = int(float(response.headers.get("Retry-After", "3")))
                        logger.warning(
                            "AniList limiti, %s soniyadan keyin qayta uriniladi",
                            retry_after,
                        )
                        await asyncio.sleep(max(1, retry_after))
                        continue
                    if response.status != 200:
                        raise RuntimeError(f"AniList HTTP {response.status}")
                    payload = await response.json()
                    return payload if isinstance(payload, dict) else {}
        raise RuntimeError("AniList qayta urinishlar limiti tugadi")

    @classmethod
    async def _characters_for_media(cls, anime_name: str, kind: str = "ANIME") -> list[dict[str, Any]]:
        cache_key = _name_key(anime_name) if kind == "ANIME" else f"{kind}:{_name_key(anime_name)}"
        now = time.monotonic()
        cached = _CACHE.get(cache_key)
        if cached and cached[0] > now:
            return cached[1] or []

        async with _LOOKUP_LOCK:
            cached = _CACHE.get(cache_key)
            now = time.monotonic()
            if cached and cached[0] > now:
                return cached[1] or []
            media = await cls._fetch_media(anime_name, kind)
            characters = []
            if media:
                nodes = (media.get("characters") or {}).get("nodes") or []
                characters = [node for node in nodes if isinstance(node, dict)]
            _CACHE[cache_key] = (time.monotonic() + _CACHE_TTL_SECONDS, characters)
            return characters

    @classmethod
    async def find_profile(
        cls, anime_name: str, character_name: str, kind: str = "ANIME"
    ) -> Optional[dict[str, Any]]:
        profile_key = (_name_key(anime_name) if kind == "ANIME" else f"{kind}:{_name_key(anime_name)}", _name_key(character_name))
        now = time.monotonic()
        cached_profile = _PROFILE_CACHE.get(profile_key)
        if cached_profile and cached_profile[0] > now:
            return cached_profile[1]

        try:
            characters = await cls._characters_for_media(anime_name, kind)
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
            profile = await _build_profile(node, character_name)
            _PROFILE_CACHE[profile_key] = (time.monotonic() + _CACHE_TTL_SECONDS, profile)
            return profile

        try:
            node = await cls._fetch_character(character_name, kind)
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
                profile = await _build_profile(node, character_name)
                _PROFILE_CACHE[profile_key] = (time.monotonic() + _CACHE_TTL_SECONDS, profile)
                return profile
        _PROFILE_CACHE[profile_key] = (time.monotonic() + _CACHE_TTL_SECONDS, None)
        return None
