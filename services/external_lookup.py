"""Bepul tashqi API'lar (kalit shart emas):

- Wikipedia — kino, multfilm, o'yin personajlari
- TheSportsDB — futbolchilar (tez qo'shishda karta ma'lumoti)
- NHTSA vPIC — mashina marka va modellari
- CAS (Combot Anti-Spam) — spammer foydalanuvchilarni tekshirish
Tarmoq xatosida hech qachon istisno ko'tarilmaydi: bo'sh natija qaytadi.
"""
from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import quote

import aiohttp

from services.anime_profile_service import _translate_to_uzbek
from utils.constants import media_group_of

logger = logging.getLogger(__name__)

_TIMEOUT = aiohttp.ClientTimeout(total=8)
_SPORTSDB = "https://www.thesportsdb.com/api/v1/json/3/searchplayers.php"
_VPIC = "https://vpic.nhtsa.dot.gov/api/vehicles"
_CAS = "https://api.cas.chat/check"

_MAKES_TTL = 24 * 3600.0
_CAS_TTL = 3600.0
_makes_cache: tuple[float, dict[str, str]] = (0.0, {})  # kichik harfli nom -> asl nom
_cas_cache: dict[int, tuple[float, Optional[dict[str, Any]]]] = {}  # user_id -> (amal qilish muddati, natija)

# Tez qo'shishda «Ism | futbol» / «Toyota Supra | mashina» kabi izoh bo'yicha manba tanlanadi
PROVIDER_HINTS = {
    "football": {"futbol", "football", "soccer"},
    "car": {"mashina", "avto", "auto", "car", "cars"},
}


def provider_for_hint(hint: str) -> Optional[str]:
    key = " ".join(str(hint or "").lower().split())
    return next((name for name, words in PROVIDER_HINTS.items() if key in words), None)


async def _get_json(url: str, params: Optional[dict[str, Any]] = None) -> Optional[dict[str, Any]]:
    try:
        async with aiohttp.ClientSession(timeout=_TIMEOUT) as session:
            async with session.get(url, params=params, headers={"Accept": "application/json", "User-Agent": "AniCollectBot/1.0 (card collection bot)"}) as response:
                if response.status != 200:
                    logger.warning("%s HTTP %s", url, response.status)
                    return None
                payload = await response.json(content_type=None)
                return payload if isinstance(payload, dict) else None
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
        logger.warning("%s so'rovi muvaffaqiyatsiz: %s", url, exc)
        return None


def _item(provider: str, name: str, title: str, media_type: str, node: dict[str, Any]) -> dict[str, Any]:
    return {"provider": provider, "node": node, "name": name, "titles": [title], "media_type": media_type, "favourites": 0}


# ------------------------------------------------------------------ futbol
async def search_footballers(name: str, limit: int = 6) -> list[dict[str, Any]]:
    payload = await _get_json(_SPORTSDB, {"p": name})
    players = (payload or {}).get("player") or []
    found = []
    for p in players:
        full = str(p.get("strPlayer") or "").strip()
        if not full or str(p.get("strSport") or "").lower() != "soccer":
            continue
        club = str(p.get("strTeam") or "").strip()
        title = club if club and not club.startswith("_") else str(p.get("strNationality") or "Futbol")
        found.append(_item("football", full, title, "Football", {
            "id": p.get("idPlayer"), "name": full, "alt": p.get("strPlayerAlternate"),
            "description": p.get("strDescriptionEN"), "born": p.get("dateBorn"),
            "nationality": p.get("strNationality"), "team": club, "position": p.get("strPosition"),
            "height": p.get("strHeight"),
        }))
    return found[:limit]


_POSITIONS = {
    "goalkeeper": "Darvozabon", "defender": "Himoyachi", "centre-back": "Markaziy himoyachi",
    "left-back": "Chap himoyachi", "right-back": "O‘ng himoyachi", "midfielder": "Yarim himoyachi",
    "central midfield": "Markaziy yarim himoyachi", "defensive midfield": "Tayanch yarim himoyachi",
    "attacking midfield": "Hujumkor yarim himoyachi", "forward": "Hujumchi", "striker": "Hujumchi",
    "centre-forward": "Markaziy hujumchi", "left winger": "Chap qanot hujumchisi",
    "right winger": "O‘ng qanot hujumchisi", "second striker": "Ikkinchi hujumchi",
}


async def _uz_value(key: str, value: str) -> str:
    """Fakt qiymatini o'zbekchaga o'giradi (sana, pozitsiya, millat)."""
    if key == "position":
        return _POSITIONS.get(value.casefold(), value)
    if key == "nationality":
        translated, ok = await _translate_to_uzbek(value)
        return translated if ok else value
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", value) if key == "born" else None
    if match:
        months = ("yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr")
        year, month, day = (int(x) for x in match.groups())
        if 1 <= month <= 12:
            return f"{day}-{months[month - 1]}, {year}-yil"
    return value


async def _football_profile(node: dict[str, Any]) -> dict[str, Any]:
    description, translated = await _translate_to_uzbek(str(node.get("description") or "")[:1200])
    facts = [
        {"label": label, "value": await _uz_value(key, str(node[key]).strip())}
        for key, label in (("born", "Tug‘ilgan sanasi"), ("nationality", "Millati"), ("team", "Klub"),
                           ("position", "Pozitsiya"), ("height", "Bo‘yi"))
        if node.get(key) and not str(node[key]).startswith("_")
    ]
    name = str(node["name"])
    aliases = [name] + [a.strip() for a in re.split(r"[,;]", str(node.get("alt") or "")) if a.strip()]
    if len(name.split()) > 1:
        aliases.append(name.split()[-1])
    return {
        "character_name": name[:128],
        "description": description if translated else "",
        "aliases": list(dict.fromkeys(aliases))[:20],
        "facts": facts,
        "language": "uz" if translated else "original",
        "source": f"TheSportsDB:{node.get('id')}" if node.get("id") else "TheSportsDB",
    }


# ------------------------------------------------------------------ mashina
def _pretty_make(raw: str) -> str:
    raw = raw.strip()
    return raw if len(raw) <= 3 else raw.title()


async def _makes() -> dict[str, str]:
    global _makes_cache
    if _makes_cache[1] and time.monotonic() - _makes_cache[0] < _MAKES_TTL:
        return _makes_cache[1]
    payload = await _get_json(f"{_VPIC}/GetAllMakes", {"format": "json"})
    names = [str(r.get("Make_Name") or "").strip() for r in (payload or {}).get("Results") or []]
    lookup = {n.lower(): n for n in names if n}
    if lookup:
        _makes_cache = (time.monotonic(), lookup)
    return _makes_cache[1]


async def search_cars(query: str, limit: int = 6) -> list[dict[str, Any]]:
    """«Toyota Supra» -> marka (eng uzun mos) + model bo'yicha filtr."""
    words = query.lower().split()
    if not words:
        return []
    lookup = await _makes()
    make = rest = None
    for n in range(min(3, len(words)), 0, -1):
        cand = " ".join(words[:n])
        if cand in lookup:
            make, rest = lookup[cand], words[n:]
            break
    if make is None:
        return []
    payload = await _get_json(f"{_VPIC}/GetModelsForMake/{make}", {"format": "json"})
    models = sorted({str(r.get("Model_Name") or "").strip() for r in (payload or {}).get("Results") or []} - {""})
    if rest:
        models = [m for m in models if all(w in m.lower() for w in rest)]
    pretty = _pretty_make(make)
    return [
        _item("car", f"{pretty} {model}", pretty, "Car", {"make": pretty, "model": model})
        for model in models[:limit]
    ]


def _car_profile(node: dict[str, Any]) -> dict[str, Any]:
    name = f"{node['make']} {node['model']}"
    return {
        "character_name": name[:128],
        "description": f"{name} — {node['make']} avtomobil markasining modeli.",
        "aliases": list(dict.fromkeys([name, str(node["model"])])),
        "facts": [{"label": "Marka", "value": str(node["make"])}, {"label": "Model", "value": str(node["model"])}],
        "language": "uz",
        "source": "NHTSA vPIC",
    }


# ------------------------------------------------------------------ umumiy kirish
async def search_external(provider: str, name: str) -> list[dict[str, Any]]:
    if provider == "football":
        return await search_footballers(name)
    if provider == "car":
        return await search_cars(name)
    return []


async def build_external_profile(item: dict[str, Any]) -> dict[str, Any]:
    if item.get("provider") == "car":
        return _car_profile(item["node"])
    return await _football_profile(item["node"])


_WIKI = "https://en.wikipedia.org/w/api.php"


async def _wikipedia_profile(media_name: str, character_name: str) -> Optional[dict[str, Any]]:
    """Kino, multfilm, o'yin va manga personajlari uchun Wikipedia (kalit shart emas)."""
    payload = await _get_json(_WIKI, {
        "action": "query", "format": "json", "generator": "search", "gsrlimit": 5,
        "gsrsearch": f"{character_name} {media_name}".strip(), "prop": "extracts|info",
        "exintro": 1, "explaintext": 1, "exchars": 1200, "inprop": "url",
    })
    pages = sorted(((payload or {}).get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
    media_key = str(media_name or "").casefold()
    for page in pages:
        title = str(page.get("title") or "")
        extract = str(page.get("extract") or "").strip()
        if not extract or not _covers(character_name, title) or "disambiguation" in extract[:200].casefold():
            continue
        if media_key and media_key not in extract.casefold() and media_key not in title.casefold():
            continue
        description, translated = await _translate_to_uzbek(extract)
        name = re.sub(r"\s*\(.*?\)\s*$", "", title).strip() or character_name
        aliases = list(dict.fromkeys([character_name, name] + ([name.split()[-1]] if len(name.split()) > 1 else [])))
        return {
            "character_name": character_name[:128],
            "description": description if translated else "",
            "aliases": aliases[:20],
            "facts": [],
            "language": "uz" if translated else "original",
            "source": f"Wikipedia:{page.get('pageid')}",
        }
    return None


def _tokens(value: str) -> set[str]:
    return set(re.findall(r"\w+", str(value or "").casefold()))


def _covers(requested: str, candidate: str) -> bool:
    """So'ralgan ismning hamma so'zi topilgan nomda bor («Messi» ⊂ «Lionel Messi»)."""
    wanted = _tokens(requested)
    return bool(wanted) and wanted <= _tokens(candidate)


_PAGEVIEWS = "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia/all-access/user"


def views_to_score(avg_monthly_views: float) -> int:
    """Oylik o'rtacha ko'rishlar → 1..100 (logarifmik: 100 ta → ~1, 500 ming+ → 100)."""
    if avg_monthly_views <= 100:
        return 1
    return max(1, min(100, round(1 + 99 * (math.log10(avg_monthly_views) - 2) / 3.7)))


async def popularity_score(name: str) -> Optional[int]:
    """Mashhurlik (1..100): Wikipedia sahifasining so'nggi 12 oydagi ko'rishlari bo'yicha (kalit shart emas)."""
    found = await _get_json(_WIKI, {"action": "query", "format": "json", "list": "search", "srlimit": 3, "srsearch": name})
    for hit in ((found or {}).get("query") or {}).get("search", []):
        title = str(hit.get("title") or "")
        if not _covers(name, title):
            continue
        today = datetime.now(timezone.utc)
        start = (today.replace(day=1) - timedelta(days=330)).strftime("%Y%m01")
        url = f"{_PAGEVIEWS}/{quote(title.replace(' ', '_'), safe='')}/monthly/{start}/{today:%Y%m}01"
        views = await _get_json(url)
        counts = [int(i.get("views") or 0) for i in (views or {}).get("items", [])]
        if counts:
            return views_to_score(sum(counts) / len(counts))
    return None


# Tashqi manbadan avtomatik to'ldirish mumkin bo'lgan media turlari
REMOTE_PROFILE_GROUPS = {"anime", "manga", "movie", "cartoon", "game", "football", "car"}


def supports_remote_profile(media_type: str) -> bool:
    return str(media_type or "").strip().casefold() == "anime" or media_group_of(media_type) in REMOTE_PROFILE_GROUPS


async def find_profile_any(media_type: str, anime_name: str, character_name: str) -> Optional[dict[str, Any]]:
    """Media turiga qarab mos manbadan profil (tavsif, alias, faktlar): Anime -> AniList, Futbol -> TheSportsDB, Mashina -> NHTSA."""
    group = media_group_of(media_type)
    if str(media_type or "").strip().casefold() == "anime":
        from services.anime_profile_service import AnimeProfileService

        return await AnimeProfileService.find_profile(anime_name, character_name)
    if group == "manga":
        from services.anime_profile_service import AnimeProfileService

        profile = await AnimeProfileService.find_profile(anime_name, character_name, "MANGA")
        return profile or await _wikipedia_profile(anime_name, character_name)
    if group in ("movie", "cartoon", "game"):
        return await _wikipedia_profile(anime_name, character_name)
    if group == "football":
        for item in await search_footballers(character_name):
            if _covers(character_name, item["name"]):
                return await _football_profile(item["node"])
        return None
    if group == "car":
        queries = [character_name] + ([f"{anime_name} {character_name}"] if anime_name else [])
        for query in queries:
            for item in await search_cars(query):
                if _covers(character_name, item["name"]):
                    return _car_profile(item["node"])
    return None


# ------------------------------------------------------------------ CAS
async def check_cas(user_id: int) -> Optional[dict[str, Any]]:
    """{"banned": bool, "offenses": int}; tekshirib bo'lmasa None."""
    now = time.monotonic()
    hit = _cas_cache.get(int(user_id))
    if hit and now < hit[0]:
        return hit[1]
    try:  # admin oynasi kutib qolmasin
        payload = await asyncio.wait_for(_get_json(_CAS, {"user_id": int(user_id)}), timeout=3)
    except asyncio.TimeoutError:
        payload = None
    if len(_cas_cache) > 2000:
        _cas_cache.clear()
    if payload is None:
        _cas_cache[int(user_id)] = (now + 120, None)  # ishlamayotgan API har safar kuttirmasin
        return None
    result = {"banned": bool(payload.get("ok")), "offenses": int(((payload.get("result") or {}).get("offenses")) or 0)}
    _cas_cache[int(user_id)] = (now + _CAS_TTL, result)
    return result


def cas_line(result: Optional[dict[str, Any]]) -> str:
    if result is None:
        return "🛡 CAS: tekshirib bo‘lmadi"
    if result["banned"]:
        return f"🚨 CAS: spammerlar bazasida ({result['offenses']} ta shikoyat)"
    return "🛡 CAS: toza"
