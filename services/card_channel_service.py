"""KARTA KANALI: botdagi kartalar chiroyli post ko'rinishida kanalga tashlanadi va doim sinxron turadi.

- Kanal qo'shilganda (bosh admin xohlasa) hozirgacha qo'shilgan BARCHA kartalar tartib bilan yuboriladi.
- Yangi qo'shilgan karta avtomatik tashlanadi (yoqib/o'chirib qo'yish mumkin).
- Karta o'chirilsa — kanaldan ham o'chadi; tahrirlansa — kanal posti ham tahrirlanadi.
- Telegram chegarasi (kanalga ~20 xabar/daqiqa) hisobga olinadi.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from typing import Any, Dict, List, Optional, Set

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from sqlalchemy import select

from database.session import get_session
from models.card import Card
from models.card_channel import CardChannelPost
from models.user import User
from services.settings_service import SettingsService
from utils.constants import get_rarity_meta
from utils.formatting import esc, fmt_coins

logger = logging.getLogger(__name__)

CONFIG_KEY = "card_channels"
SEND_GAP = 3.2            # bitta kanalga xabarlar orasidagi minimal pauza (soniya)
_DIRTY: Set[int] = set()
_LAST_SEND: Dict[int, float] = {}
_BACKFILL_TASKS: Dict[int, "asyncio.Task"] = {}
_BACKFILL_STOP: Set[int] = set()
_PROGRESS: Dict[int, Dict[str, int]] = {}


def mark_dirty(card_id: int) -> None:
    """Karta o'zgardi: fon ishchisi uni kanal bilan sinxronlaydi (bu funksiya bazaga tegmaydi)."""
    if card_id:
        _DIRTY.add(int(card_id))


# ───────────────────────── post ko'rinishi ─────────────────────────

def _h(value: str) -> str:
    return hashlib.md5((value or "").encode("utf-8")).hexdigest()


def build_caption(card: Card, adder_name: Optional[str] = None, adder_title: Optional[str] = None) -> str:
    """Chiroyli post matni (Telegram caption chegarasi 1024 belgi)."""
    md = card.metadata_json if isinstance(card.metadata_json, dict) else {}
    meta = get_rarity_meta(card.rarity)
    mtype = getattr(card, "media_type", "Anime") or "Anime"
    if getattr(card, "event_category_id", None):
        rank_line = f"🎯 <b>EVENT</b> · {esc(md.get('event_emoji', '🎯'))} {esc(md.get('event_name', ''))}"
        drops = "🎁 Faqat event orqali beriladi"
    else:
        rank_line = f"{meta.emoji} <b>{esc(meta.name)}</b>"
        drops = f"🔁 Tashlanish: <b>{int(card.drop_limit or 0)}</b> nusxa" if int(card.drop_limit or 0) else "🔒 Guruhlarga tushmaydi"
    lines = [
        "✦━━━━━━━━━━━━━━━━━✦",
        f"🎴 <b>{esc(card.character_name)}</b>",
        f"📺 {esc(mtype)}: <b>{esc(card.anime_name)}</b>",
        "",
        f"⭐ Rank: {rank_line}",
        f"💎 Qiymati: <b>{fmt_coins(card.base_value)}</b> 🪙",
        drops,
        f"🆔 <code>{esc(card.card_code)}</code>",
    ]
    desc = str(md.get("description") or "").strip()
    if desc:
        lines += ["", f"<i>{esc(desc[:220])}{'…' if len(desc) > 220 else ''}</i>"]
    if adder_name:
        tail = f" · {esc(adder_title)}" if adder_title else ""
        lines += ["", f"➕ Qo‘shgan: <b>{esc(adder_name)}</b>{tail}"]
    lines.append("✦━━━━━━━━━━━━━━━━━✦")
    return "\n".join(lines)[:1020]


async def _adder_info(session, card: Card) -> tuple[Optional[str], Optional[str]]:
    if not card.added_by:
        return None, None
    user = (await session.execute(select(User).where(User.telegram_id == card.added_by))).scalar_one_or_none()
    name = user.display_name if user is not None else str(card.added_by)
    title = None
    try:
        from models.admin import AdminProfile
        from services import admin_staff_logic as L

        prof = (await session.execute(select(AdminProfile).where(AdminProfile.telegram_id == card.added_by))).scalar_one_or_none()
        if prof is not None:
            title = L.title_for(prof.profession, int(prof.level or 1))
        else:
            title = "👑 Bosh admin"
    except Exception:  # pragma: no cover
        pass
    return name, title


# ───────────────────────── sozlama ─────────────────────────

async def get_channels() -> List[Dict[str, Any]]:
    async with get_session() as session:
        data = await SettingsService.get_value(session, CONFIG_KEY, [])
    return list(data) if isinstance(data, list) else []


async def save_channels(channels: List[Dict[str, Any]]) -> None:
    async with get_session() as session:
        await SettingsService.set_value(session, CONFIG_KEY, channels)
        await session.commit()


# ───────────────────────── yuborish (tezlik chegarasi bilan) ─────────────────────────

async def _throttle(chat_id: int) -> None:
    wait = SEND_GAP - (time.monotonic() - _LAST_SEND.get(chat_id, 0.0))
    if wait > 0:
        await asyncio.sleep(wait)
    _LAST_SEND[chat_id] = time.monotonic()


async def _call(coro_factory, chat_id: int):
    """Telegram so'rovi: RetryAfter bo'lsa kutib qayta uriniladi."""
    for _ in range(3):
        try:
            await _throttle(chat_id)
            return await coro_factory()
        except TelegramRetryAfter as exc:
            await asyncio.sleep(float(exc.retry_after) + 1.0)
    return await coro_factory()


async def _post(bot, chat_id: int, card: Card, caption: str):
    from utils.tg_helpers import card_image_ref

    ref = card_image_ref(card)
    if ref:
        try:
            msg = await _call(lambda: bot.send_photo(chat_id, ref, caption=caption), chat_id)
            return msg, True
        except (TelegramBadRequest,) as exc:
            logger.warning("Karta %s rasmi kanalga yuborilmadi (%s) — matn bilan yuboriladi", card.id, exc)
    msg = await _call(lambda: bot.send_message(chat_id, caption, disable_web_page_preview=True), chat_id)
    return msg, False


async def sync_card(bot, card_id: int, channels: Optional[List[Dict[str, Any]]] = None, force_post: bool = False) -> None:
    """Bitta kartani barcha kanallar bilan moslashtiradi (yuborish / tahrirlash / o'chirish)."""
    from utils.tg_helpers import card_image_ref

    channels = channels if channels is not None else await get_channels()
    if not channels:
        return
    async with get_session() as session:
        card = await session.get(Card, card_id)
        posts = {
            p.chat_id: p
            for p in (await session.execute(select(CardChannelPost).where(CardChannelPost.card_id == card_id))).scalars().all()
        }
        if card is None or card.is_deleted:
            for p in posts.values():
                try:
                    await _call(lambda p=p: bot.delete_message(p.chat_id, p.message_id), p.chat_id)
                except (TelegramBadRequest, TelegramForbiddenError):
                    pass   # xabar allaqachon o'chirilgan yoki bot huquqi yo'q
                await session.delete(p)
            await session.commit()
            return
        adder, title = await _adder_info(session, card)
        caption = build_caption(card, adder, title)
        cap_h, img_h = _h(caption), _h(str(card.image or ""))
        for ch in channels:
            chat_id = int(ch["id"])
            post = posts.get(chat_id)
            try:
                if post is None:
                    if not (ch.get("auto") or force_post):
                        continue
                    msg, is_photo = await _post(bot, chat_id, card, caption)
                    session.add(CardChannelPost(card_id=card_id, chat_id=chat_id, message_id=msg.message_id,
                                                is_photo=is_photo, cap_hash=cap_h, img_hash=img_h))
                    await session.commit()
                    continue
                if post.cap_hash == cap_h and post.img_hash == img_h:
                    continue   # o'zgarish yo'q — ortiqcha so'rov yubormaymiz
                if post.is_photo and post.img_hash != img_h:
                    from aiogram.types import InputMediaPhoto

                    await _call(lambda: bot.edit_message_media(
                        InputMediaPhoto(media=card_image_ref(card), caption=caption), chat_id=chat_id, message_id=post.message_id), chat_id)
                elif post.is_photo:
                    await _call(lambda: bot.edit_message_caption(chat_id=chat_id, message_id=post.message_id, caption=caption), chat_id)
                else:
                    await _call(lambda: bot.edit_message_text(caption, chat_id=chat_id, message_id=post.message_id), chat_id)
                post.cap_hash, post.img_hash = cap_h, img_h
                await session.commit()
            except TelegramBadRequest as exc:
                text = str(exc).lower()
                if "not modified" in text:
                    post.cap_hash, post.img_hash = cap_h, img_h
                    await session.commit()
                elif post is not None and ("message to edit not found" in text or "message can't be edited" in text):
                    await session.delete(post)       # post qo'lda o'chirilgan: keyingi safar qayta yuboriladi
                    await session.commit()
                else:
                    logger.warning("Kanal sinxronlash xatosi (karta %s, chat %s): %s", card_id, chat_id, exc)
            except TelegramForbiddenError:
                logger.warning("Bot kanalga yoza olmaydi (chat %s) — huquqni tekshiring", chat_id)
            except Exception:
                logger.exception("Kanal sinxronlash kutilmagan xato (karta %s)", card_id)


# ───────────────────────── fon ishchisi va to'liq yuborish ─────────────────────────

async def run_worker(bot, stop_event: asyncio.Event) -> None:
    """Har ~5 soniyada o'zgargan kartalarni kanalga sinxronlaydi."""
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=5.0)
        except asyncio.TimeoutError:
            pass
        if stop_event.is_set() or not _DIRTY:
            continue
        batch = [_DIRTY.pop() for _ in range(min(len(_DIRTY), 25))]
        try:
            channels = await get_channels()
            for cid in sorted(batch):
                await sync_card(bot, cid, channels)
        except Exception:
            logger.exception("Karta kanali ishchisi xatosi")


async def total_cards() -> int:
    from sqlalchemy import func

    async with get_session() as session:
        return int((await session.execute(select(func.count(Card.id)).where(Card.is_deleted.is_(False)))).scalar_one() or 0)


async def posted_count(chat_id: int) -> int:
    from sqlalchemy import func

    async with get_session() as session:
        return int((await session.execute(select(func.count(CardChannelPost.id)).where(CardChannelPost.chat_id == chat_id))).scalar_one() or 0)


def progress_of(chat_id: int) -> Dict[str, int]:
    return dict(_PROGRESS.get(chat_id, {}))


def is_backfilling(chat_id: int) -> bool:
    t = _BACKFILL_TASKS.get(chat_id)
    return t is not None and not t.done()


async def _set_status(chat_id: int, status: str) -> None:
    channels = await get_channels()
    for ch in channels:
        if int(ch["id"]) == chat_id:
            ch["backfill"] = status
    await save_channels(channels)


async def _backfill(bot, chat_id: int) -> None:
    """Hozirgacha qo'shilgan hamma kartani (o'chirilganlarsiz) ID tartibida, bittadan chiroyli post qilib yuboradi."""
    from sqlalchemy import func

    try:
        async with get_session() as session:
            done_ids = set((await session.execute(select(CardChannelPost.card_id).where(CardChannelPost.chat_id == chat_id))).scalars().all())
            ids = [i for i in (await session.execute(select(Card.id).where(Card.is_deleted.is_(False)).order_by(Card.id.asc()))).scalars().all() if i not in done_ids]
        _PROGRESS[chat_id] = {"total": len(ids), "done": 0, "failed": 0}
        channels = [c for c in await get_channels() if int(c["id"]) == chat_id]
        for card_id in ids:
            if chat_id in _BACKFILL_STOP:
                await _set_status(chat_id, "stopped")
                return
            before = await posted_count(chat_id)
            await sync_card(bot, card_id, channels, force_post=True)
            ok = (await posted_count(chat_id)) > before
            _PROGRESS[chat_id]["done" if ok else "failed"] += 1
        await _set_status(chat_id, "done")
    except asyncio.CancelledError:  # pragma: no cover
        raise
    except Exception:
        logger.exception("Kanalga hamma kartalarni yuborishda xato (chat %s)", chat_id)
        await _set_status(chat_id, "stopped")
    finally:
        _BACKFILL_STOP.discard(chat_id)


def start_backfill(bot, chat_id: int) -> bool:
    if is_backfilling(chat_id):
        return False
    _BACKFILL_STOP.discard(chat_id)
    task = asyncio.get_running_loop().create_task(_backfill(bot, chat_id))
    _BACKFILL_TASKS[chat_id] = task
    return True


def stop_backfill(chat_id: int) -> None:
    _BACKFILL_STOP.add(chat_id)


async def resume_backfills(bot) -> None:
    """Bot qayta ishga tushsa, to'xtab qolgan yuborish davom ettiriladi."""
    for ch in await get_channels():
        if ch.get("backfill") == "running":
            start_backfill(bot, int(ch["id"]))
