"""Karta import yordamchilari (JSON bilan qo'shishda ishlatiladi): rank, maydon nomlari, rasm."""
from __future__ import annotations

import asyncio
import io
from typing import Any, Dict, List, Optional, Tuple

from aiogram import Bot
from aiogram.exceptions import TelegramRetryAfter
from aiogram.types import BufferedInputFile

from utils.constants import LEGACY_RANK_ORDER_ALIASES, MEDIA_TYPES, get_runtime_ranks

FIELD_ALIASES: Dict[str, Tuple[str, ...]] = {
    "image": ("image", "image_file", "file", "photo", "rasm"),
    "character_name": ("character_name", "character", "name", "personaj"),
    "media_type": ("media_type", "type", "tur"),
    "media_name": ("media_name", "anime_name", "anime", "media", "title", "nom"),
    "rank_id": ("rank_id", "rank", "rarity", "rank_name"),
}

_MEDIA_LOOKUP = {m.lower(): m for m in MEDIA_TYPES}
_MEDIA_LOOKUP.update({
    "tv": "TV Series", "series": "TV Series", "tvseries": "TV Series", "serial": "TV Series",
    "film": "Movie", "kino": "Movie", "comics": "Comic", "multfilm": "Cartoon",
    "futbol": "Football", "soccer": "Football", "footballer": "Football",
    "mashina": "Car", "avto": "Car", "auto": "Car", "cars": "Car", "automobile": "Car",
    "oyin": "Game", "games": "Game", "videogame": "Game",
    "musiqa": "Music", "singer": "Music", "artist": "Music",
    "mashhur": "Celebrity", "mashhurlar": "Celebrity", "celebrities": "Celebrity", "star": "Celebrity",
    "boshqa": "Other",
})


def rank_table() -> List[Tuple[int, str]]:
    """[(rank_id, nom)] - rank_id = rankning tartib raqami (nomi o'zgarsa ham id o'zgarmaydi)."""
    return [(int(r.get("order", i)), str(r["name"])) for i, r in enumerate(get_runtime_ranks(), start=1)]


def resolve_rank(value: Any) -> Optional[str]:
    """rank_id (1,2,3..) yoki rank nomi -> joriy rarity nomi. Topilmasa None."""
    raw = str(value).strip() if value is not None else ""
    if not raw:
        return None
    table = rank_table()
    if raw.isdigit():
        for rid, name in table:
            if rid == int(raw):
                return name
        return None
    low = raw.lower()
    for _, name in table:
        if name.lower() == low:
            return name
    alias_order = LEGACY_RANK_ORDER_ALIASES.get(low)
    if alias_order is not None:
        for rid, name in table:
            if rid == alias_order:
                return name
    return None


def _pick(rec: Dict[str, Any], key: str) -> Any:
    low = {str(k).strip().lower(): v for k, v in rec.items()}
    for alias in FIELD_ALIASES[key]:
        v = low.get(alias)
        if v is not None and str(v).strip() != "":
            return v
    return None


def _to_jpeg(raw: bytes) -> bytes:
    """Rasmni tekshiradi va Telegram uchun JPEG ga o'giradi (shaffoflik -> oq fon)."""
    from PIL import Image  # kech import: faqat kerak bo'lganda

    with Image.open(io.BytesIO(raw)) as probe:
        probe.verify()
    with Image.open(io.BytesIO(raw)) as im:
        im.load()
        if im.width < 50 or im.height < 50:
            raise ValueError("rasm juda kichik (kamida 50x50)")
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            im = bg
        else:
            im = im.convert("RGB")
        im.thumbnail((2560, 2560))
        out = io.BytesIO()
        im.save(out, "JPEG", quality=90, optimize=True)
        return out.getvalue()


async def _upload_photo(bot: Bot, chat_id: int, jpeg: bytes, name: str) -> str:
    """Rasmni admin chatiga yuborib file_id oladi, xabarni darhol o'chiradi."""
    for attempt in range(3):
        try:
            msg = await bot.send_photo(
                chat_id=chat_id,
                photo=BufferedInputFile(jpeg, filename=f"{name[:40] or 'card'}.jpg"),
                disable_notification=True,
            )
            file_id = msg.photo[-1].file_id
            try:
                await bot.delete_message(chat_id, msg.message_id)
            except Exception:
                pass
            return file_id
        except TelegramRetryAfter as exc:
            await asyncio.sleep(float(exc.retry_after) + 0.5)
    raise RuntimeError("Telegram rasmni qabul qilmadi (limit). Keyinroq urinib ko'ring.")
