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
from sqlalchemy import BigInteger, cast, func, select
from sqlalchemy.exc import IntegrityError

from database.session import get_session
from models.card import Card
from models.card_channel import CardChannelPost
from models.user import User
from models.user_card import UserCard
from services.settings_service import SettingsService
from utils.card_text import clean_description
from utils.constants import get_rarity_meta, is_rankless
from utils.formatting import esc, fmt_coins

logger = logging.getLogger(__name__)

CONFIG_KEY = "card_channels"
SEND_GAP = 3.2            # bitta kanalga xabarlar orasidagi minimal pauza (soniya)
_DIRTY: Set[int] = set()
_RETRIES: Dict[int, int] = {}
_LAST_SEND: Dict[int, float] = {}
_BACKFILL_TASKS: Dict[int, "asyncio.Task"] = {}
_BACKFILL_STOP: Set[int] = set()
_PROGRESS: Dict[int, Dict[str, int]] = {}
_OWNER_SIG: Dict[int, tuple] = {}     # karta_id -> (egalar soni, yig'indi, kvadrat yig'indi): egalar o'zgarganini bilish uchun
_BOT_USERNAME: Optional[str] = None
MARKUP_VER = "|btn1"                  # tugmalar tuzilishi o'zgarsa, eski postlar bir marta qayta tahrirlanadi
FULL_RESYNC_EVERY = 1800.0            # soniya: barcha postlarni kanal bilan davriy solishtirish
RECONCILE_EVERY = 45.0                # soniya: egalar ro'yxati o'zgarganini tekshirish
_SYNC_LOCKS: Dict[str, asyncio.Lock] = {}


def _sync_lock(card_id: int, chat_id: int) -> asyncio.Lock:
    key = f"{card_id}:{chat_id}"
    lock = _SYNC_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _SYNC_LOCKS[key] = lock
    return lock


def mark_dirty(card_id: int) -> None:
    """Karta o'zgardi: fon ishchisi uni kanal bilan sinxronlaydi (bu funksiya bazaga tegmaydi)."""
    if card_id:
        _DIRTY.add(int(card_id))


# ───────────────────────── post ko'rinishi ─────────────────────────

def _h(value: str) -> str:
    return hashlib.md5((value or "").encode("utf-8")).hexdigest()


def _fit_names(names: List[str], budget: int) -> str:
    """Ismlarni vergul bilan, `budget` belgiga sig'adigancha qo'shadi; sig'masa «+N» yoziladi."""
    if not names:
        return ""
    out: List[str] = []
    used = 0
    for i, nm in enumerate(names):
        part = esc(nm)
        add = len(part) + (2 if out else 0)
        rest = len(names) - i - 1
        tail = len(f" +{rest}") if rest else 0
        if used + add + tail > budget and out:
            return ", ".join(out) + f" +{len(names) - i}"
        out.append(part)
        used += add
    return ", ".join(out)


def build_caption(card: Card, adder_name: Optional[str] = None, adder_title: Optional[str] = None,
                  owners: Optional[List[str]] = None, editors: Optional[List[str]] = None) -> str:
    """Chiroyli post matni (Telegram caption chegarasi 1024 belgi).

    owners  — kartaning hozirgi egalari (hammasi; juda ko'p bo'lsa sig'adigani + «+N»).
    editors — kartani tahrirlagan adminlar.
    """
    md = card.metadata_json if isinstance(card.metadata_json, dict) else {}
    meta = get_rarity_meta(card.rarity)
    mtype = getattr(card, "media_type", "Anime") or "Anime"
    if getattr(card, "event_category_id", None):
        rank_line = f"🎯 <b>EVENT</b> · {esc(md.get('event_emoji', '🎯'))} {esc(md.get('event_name', ''))}"
        drops = "🎁 Faqat event orqali beriladi"
    else:
        rank_line = f"{meta.emoji} <b>{esc(meta.name)}</b>"
        if is_rankless(mtype):
            drops = "🎁 Faqat event, auksion, market yoki sovg‘a orqali"
        else:
            drops = f"🔁 Tashlanish: <b>{int(card.drop_limit or 0)}</b> nusxa" if int(card.drop_limit or 0) else "🔒 Guruhlarga tushmaydi"
    head = [
        "✦━━━━━━━━━━━━━━━━━✦",
        f"🎴 <b>{esc(card.character_name)}</b>",
        (f"📺 {esc(mtype)}: <b>{esc(card.anime_name)}</b>" if card.anime_name else None),
        "",
        f"⭐ Rank: {rank_line}",
        (f"💎 Qiymati: <b>{fmt_coins(card.base_value)}</b> 🪙" if not (is_rankless(mtype) and not getattr(card, "event_category_id", None)) else None),
        drops,
        f"🆔 <code>{esc(card.card_code)}</code>",
    ]
    head = [x for x in head if x is not None]
    tail: List[str] = []
    if adder_name:
        t = f" · {esc(adder_title)}" if adder_title else ""
        tail.append(f"➕ Qo‘shgan: <b>{esc(adder_name)}</b>{t}")
    tail.append("✦━━━━━━━━━━━━━━━━━✦")

    owners = [str(x) for x in (owners or []) if x]
    editors = [str(x) for x in (editors or []) if x]
    desc = clean_description(md.get("description"))
    facts: List[tuple[str, str]] = []
    for item in (md.get("profile_facts") or [])[:6]:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        value = str(item.get("value") or "").strip()
        if label and value:
            facts.append((label, value))

    def _assemble(desc_len: int, owners_budget: int, editors_budget: int) -> str:
        lines = list(head)
        if desc_len > 0 and desc:
            lines += [
                "",
                f"📝 <b>Tavsif:</b> <i>{esc(desc[:desc_len])}{'…' if len(desc) > desc_len else ''}</i>",
            ]
        if facts:
            lines += ["", "📖 <b>Asosiy ma’lumotlar</b>"]
            lines.extend(f"• <b>{esc(label)}:</b> {esc(value)}" for label, value in facts)
        lines.append("")
        lines += tail[:-1]
        if editors:
            lines.append(f"✏️ Tahrirlagan: <b>{_fit_names(editors, editors_budget)}</b>")
        if owners:
            lines.append(f"👥 Egalari ({len(owners)}): <b>{_fit_names(owners, owners_budget)}</b>")
        else:
            lines.append("👥 Egalari: <i>hali hech kimda yo‘q</i>")
        lines.append(tail[-1])
        return "\n".join(lines)

    # avval tavsif to'liq, egalar uchun iloji boricha ko'p joy; sig'masa tavsifni qisqartiramiz
    for desc_len in (220, 120, 60, 0):
        cap = _assemble(desc_len, 400, 120)
        if len(cap) <= 1020:
            return cap
        base = len(_assemble(desc_len, 0, 0))
        room = 1020 - base
        if room >= 60:
            ed_b = min(120, max(0, room // 4))
            return _assemble(desc_len, room - ed_b - 30, ed_b)
    return _assemble(0, 60, 40)[:1020]


async def _owner_names(session, card_id: int) -> List[str]:
    rows = (await session.execute(
        select(User.username, User.first_name, User.telegram_id)
        .join(UserCard, UserCard.user_id == User.id)
        .where(UserCard.card_id == card_id)
        .order_by(UserCard.id.asc())
    )).all()
    names: List[str] = []
    for username, first_name, tg_id in rows:
        names.append(f"@{username}" if username else (first_name or str(tg_id)))
    return names


async def _editor_names(session, card: Card) -> List[str]:
    md = card.metadata_json if isinstance(card.metadata_json, dict) else {}
    ids = [int(x) for x in (md.get("editors") or []) if str(x).lstrip("-").isdigit()]
    if not ids:
        return []
    found = {
        tg: (f"@{un}" if un else (fn or str(tg)))
        for tg, un, fn in (await session.execute(
            select(User.telegram_id, User.username, User.first_name).where(User.telegram_id.in_(ids))
        )).all()
    }
    return [found.get(i, str(i)) for i in ids]


async def _bot_username(bot) -> str:
    global _BOT_USERNAME
    if not _BOT_USERNAME:
        _BOT_USERNAME = (await bot.get_me()).username or ""
    return _BOT_USERNAME


async def _markup(bot, card_id: int):
    """Post tagidagi tugmalar: botdagi karta boshqaruviga (faqat adminlar ishlata oladi) o'tadi."""
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    try:
        uname = await _bot_username(bot)
    except Exception:  # pragma: no cover
        return None
    if not uname:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✏️ Tahrirlash", url=f"https://t.me/{uname}?start=ace_{card_id}"),
        InlineKeyboardButton(text="🗑 O‘chirish", url=f"https://t.me/{uname}?start=acd_{card_id}"),
    ]])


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
    return dedupe_channels(list(data) if isinstance(data, list) else [])


def dedupe_channels(channels: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """One chat ID may appear only once in channel configuration."""
    unique_channels: List[Dict[str, Any]] = []
    seen: Set[int] = set()
    for channel in channels or []:
        if not isinstance(channel, dict):
            continue
        try:
            chat_id = int(channel["id"])
        except (KeyError, TypeError, ValueError):
            continue
        if chat_id in seen:
            continue
        seen.add(chat_id)
        unique_channels.append(dict(channel))
    return unique_channels


async def save_channels(channels: List[Dict[str, Any]]) -> None:
    unique_channels = dedupe_channels(channels)
    async with get_session() as session:
        await SettingsService.set_value(session, CONFIG_KEY, unique_channels)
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


def _photo_input(ref: str):
    """`local:` rasmlarni fayl sifatida yuboradi (Telegram ularni havola sifatida o'qiy olmaydi)."""
    from aiogram.types import FSInputFile
    from utils.tg_helpers import _resolve_local_upload

    if ref.startswith("local:"):
        path = _resolve_local_upload(ref)
        return FSInputFile(str(path)) if path is not None else None
    return ref


async def _post(bot, chat_id: int, card: Card, caption: str, markup=None):
    from utils.tg_helpers import card_image_ref

    ref = card_image_ref(card)
    photo = _photo_input(ref) if ref else None
    if photo is not None:
        try:
            msg = await _call(lambda: bot.send_photo(chat_id, photo, caption=caption, reply_markup=markup), chat_id)
            return msg, True
        except TelegramBadRequest as exc:
            logger.warning("Karta %s rasmi kanalga yuborilmadi (%s) — matn bilan yuboriladi", card.id, exc)
    msg = await _call(lambda: bot.send_message(chat_id, caption, disable_web_page_preview=True, reply_markup=markup), chat_id)
    return msg, False


async def _sync_card_impl(bot, card_id: int, channels: Optional[List[Dict[str, Any]]] = None, force_post: bool = False) -> str:
    """Bitta kartani barcha kanallar bilan moslashtiradi (yuborish / tahrirlash / o'chirish)."""
    from utils.tg_helpers import card_image_ref

    channels = channels if channels is not None else await get_channels()
    if not channels:
        return "skipped"
    channels = dedupe_channels(channels)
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
            return "deleted"
        adder, title = await _adder_info(session, card)
        owners = await _owner_names(session, card_id)
        editors = await _editor_names(session, card)
        caption = build_caption(card, adder, title, owners, editors)
        markup = await _markup(bot, card_id)
        cap_h, img_h = _h(caption + MARKUP_VER), _h(str(card.image or ""))
        changed = False
        posted = False
        failed = False
        for ch in channels:
            chat_id = int(ch["id"])
            post = posts.get(chat_id)
            try:
                if post is None:
                    if not (ch.get("auto", True) or force_post):
                        continue
                    msg, is_photo = await _post(bot, chat_id, card, caption, markup)
                    try:
                        async with session.begin_nested():
                            session.add(CardChannelPost(
                                card_id=card_id,
                                chat_id=chat_id,
                                message_id=msg.message_id,
                                is_photo=is_photo,
                                cap_hash=cap_h,
                                img_hash=img_h,
                            ))
                            await session.flush()
                        await session.commit()
                    except IntegrityError:
                        # Another worker won the unique (card, channel) race.
                        # Remove the untracked Telegram post so the physical
                        # channel does not receive a duplicate either.
                        try:
                            await _call(
                                lambda: bot.delete_message(chat_id, msg.message_id),
                                chat_id,
                            )
                        except (TelegramBadRequest, TelegramForbiddenError):
                            pass
                        existing = (
                            await session.execute(
                                select(CardChannelPost).where(
                                    CardChannelPost.card_id == card_id,
                                    CardChannelPost.chat_id == chat_id,
                                )
                            )
                        ).scalar_one_or_none()
                        if existing is not None:
                            posts[chat_id] = existing
                            continue
                        failed = True
                        logger.exception(
                            "Kanal posti unique xatosidan keyin bazadan topilmadi (karta %s, chat %s)",
                            card_id,
                            chat_id,
                        )
                        continue
                    posted = True
                    continue
                if post.cap_hash == cap_h and post.img_hash == img_h:
                    continue   # o'zgarish yo'q — ortiqcha so'rov yubormaymiz
                if not post.is_photo and post.img_hash != img_h and card_image_ref(card):
                    # Matnli postga rasm qo'shib bo'lmaydi: eskisi o'chirilib, rasmli qilib qayta yuboriladi
                    await _call(lambda: bot.delete_message(chat_id, post.message_id), chat_id)
                    msg, is_photo = await _post(bot, chat_id, card, caption, markup)
                    post.message_id, post.is_photo = msg.message_id, is_photo
                    post.cap_hash, post.img_hash = cap_h, img_h
                    await session.commit()
                    changed = True
                    continue
                if post.is_photo and post.img_hash != img_h and card_image_ref(card):
                    from aiogram.types import InputMediaPhoto

                    try:
                        media_in = _photo_input(card_image_ref(card))
                        if media_in is None:
                            raise TelegramBadRequest(method=None, message="rasm fayli topilmadi")
                        await _call(lambda: bot.edit_message_media(
                            InputMediaPhoto(media=media_in, caption=caption), chat_id=chat_id,
                            message_id=post.message_id, reply_markup=markup), chat_id)
                    except TelegramBadRequest as exc:
                        if any(x in str(exc).lower() for x in ("not modified", "not found", "can't be edited")):
                            raise
                        # Rasm qabul qilinmadi: hech bo'lmasa matn yangilansin, rasm keyin qayta urinadi
                        logger.warning("Karta %s rasmi postda almashmadi: %s", card_id, exc)
                        await _call(lambda: bot.edit_message_caption(
                            chat_id=chat_id, message_id=post.message_id, caption=caption, reply_markup=markup), chat_id)
                        post.cap_hash = cap_h
                        await session.commit()
                        failed = True
                        continue
                elif post.is_photo:
                    await _call(lambda: bot.edit_message_caption(chat_id=chat_id, message_id=post.message_id, caption=caption,
                                                                    reply_markup=markup), chat_id)
                else:
                    await _call(lambda: bot.edit_message_text(caption, chat_id=chat_id, message_id=post.message_id,
                                                               reply_markup=markup), chat_id)
                post.cap_hash, post.img_hash = cap_h, img_h
                await session.commit()
                changed = True
            except TelegramBadRequest as exc:
                text = str(exc).lower()
                if "not modified" in text:
                    post.cap_hash, post.img_hash = cap_h, img_h
                    await session.commit()
                elif post is not None and ("message to edit not found" in text or "message can't be edited" in text):
                    await session.delete(post)       # post qo'lda o'chirilgan: keyingi safar qayta yuboriladi
                    await session.commit()
                else:
                    failed = True
                    logger.warning("Kanal sinxronlash xatosi (karta %s, chat %s): %s", card_id, chat_id, exc)
            except TelegramForbiddenError:
                failed = True
                logger.warning("Bot kanalga yoza olmaydi (chat %s) — huquqni tekshiring", chat_id)
            except Exception:
                failed = True
                await session.rollback()
                logger.exception("Kanal sinxronlash kutilmagan xato (karta %s)", card_id)
        if failed:
            return "partial" if (posted or changed) else "failed"
        return "posted" if posted else ("updated" if changed else "unchanged")


async def sync_card(bot, card_id: int, channels: Optional[List[Dict[str, Any]]] = None, force_post: bool = False) -> str:
    """Serialize concurrent sync callers so one card cannot be posted twice."""
    lock = _sync_lock(card_id, 0)
    async with lock:
        return await _sync_card_impl(bot, card_id, channels, force_post)


# ───────────────────────── fon ishchisi va to'liq yuborish ─────────────────────────

async def reconcile_owners() -> int:
    """Kartalar egalari o'zgargan postlarni topadi (sotuv, almashuv, auksion, drop...) va yangilashga qo'yadi.

    Savdo/almashuv kodi UserCard ni to'g'ridan-to'g'ri UPDATE qiladi, shuning uchun hodisa ushlanmaydi:
    har ~45 soniyada bitta yengil so'rov bilan «imzo» solishtiriladi. Birinchi ishga tushishda hamma post
    tekshiriladi (kanal bilan farq bo'lsa tuzatiladi, bo'lmasa Telegramga so'rov yuborilmaydi).
    """
    if not await get_channels():
        return 0
    async with get_session() as session:
        posted = set((await session.execute(select(CardChannelPost.card_id).distinct())).scalars().all())
        if not posted:
            return 0
        rows = (await session.execute(
            select(
                UserCard.card_id,
                func.count(UserCard.id),
                func.coalesce(func.sum(UserCard.user_id), 0),
                func.coalesce(func.sum(cast(UserCard.user_id, BigInteger) * cast(UserCard.user_id, BigInteger)), 0),
            ).where(UserCard.card_id.in_(posted)).group_by(UserCard.card_id)
        )).all()
    sigs = {int(cid): (int(c), int(a), int(b)) for cid, c, a, b in rows}
    changed = 0
    for cid in posted:
        sig = sigs.get(cid, (0, 0, 0))
        if _OWNER_SIG.get(cid) != sig:
            _OWNER_SIG[cid] = sig
            _DIRTY.add(cid)
            changed += 1
    return changed


async def remove_duplicate_channel_posts(bot) -> int:
    """Keep the newest tracked post for the same card ID in each channel."""
    removed = 0
    async with get_session() as session:
        rows = (
            await session.execute(
                select(CardChannelPost)
                .order_by(
                    CardChannelPost.card_id.asc(),
                    CardChannelPost.chat_id.asc(),
                    CardChannelPost.id.asc(),
                )
            )
        ).scalars().all()
        keep: Dict[tuple[int, int], CardChannelPost] = {}
        extra_posts: List[CardChannelPost] = []
        for post in rows:
            key = (int(post.card_id), int(post.chat_id))
            current = keep.get(key)
            if current is None:
                keep[key] = post
            elif int(post.message_id) > int(current.message_id):
                extra_posts.append(current)
                keep[key] = post
            else:
                extra_posts.append(post)

        for post in extra_posts:
            deleted_from_telegram = True
            if bot is not None:
                try:
                    deleted_from_telegram = bool(await _call(
                        lambda p=post: bot.delete_message(p.chat_id, p.message_id),
                        int(post.chat_id),
                    ))
                except TelegramBadRequest as exc:
                    text = str(exc).lower()
                    deleted_from_telegram = "message to delete not found" in text
                    if not deleted_from_telegram:
                        logger.warning(
                            "Dublikat kanal posti o'chirilmadi (card=%s, chat=%s, message=%s): %s",
                            post.card_id, post.chat_id, post.message_id, exc,
                        )
                except TelegramForbiddenError as exc:
                    deleted_from_telegram = False
                    logger.warning(
                        "Dublikat kanal posti uchun o'chirish huquqi yo'q (card=%s, chat=%s): %s",
                        post.card_id, post.chat_id, exc,
                    )
            if not deleted_from_telegram:
                continue
            await session.delete(post)
            removed += 1
        if removed:
            await session.commit()
    return removed


async def reconcile_missing_cards(bot) -> int:
    """Restart/backfill guard: post all active cards that do not have a post in a channel."""
    channels = await get_channels()
    if not channels:
        return 0
    async with get_session() as session:
        card_ids = (
            await session.execute(
                select(Card.id)
                .where(Card.is_deleted.is_(False))
                .order_by(Card.id.asc())
            )
        ).scalars().all()
        active_ids = {int(card_id) for card_id in card_ids}
        stale_card_ids = (
            await session.execute(
                select(CardChannelPost.card_id).distinct()
            )
        ).scalars().all()
        posted_by_chat = {}
        rows = (
            await session.execute(
                select(CardChannelPost.card_id, CardChannelPost.chat_id)
            )
        ).all()
        for card_id, chat_id in rows:
            posted_by_chat.setdefault(int(chat_id), set()).add(int(card_id))

    sent = 0
    for stale_card_id in stale_card_ids:
        cid = int(stale_card_id)
        if cid not in active_ids:
            await sync_card(bot, cid, channels)
    for ch in channels:
        chat_id = int(ch["id"])
        existing = posted_by_chat.get(chat_id, set())
        for card_id in card_ids:
            cid = int(card_id)
            if cid in existing:
                continue
            if await sync_card(bot, cid, [ch]) == "posted":
                sent += 1
    return sent


async def sync_all_active_cards(bot, return_details: bool = False):
    """Force an initial channel consistency pass for every active card after startup."""
    channels = dedupe_channels(await get_channels())
    if not channels:
        return {"checked": 0, "updated_posts": 0, "posted": 0, "failed": 0} if return_details else 0
    async with get_session() as session:
        card_ids = (
            await session.execute(
                select(Card.id)
                .where(Card.is_deleted.is_(False))
                .order_by(Card.id.asc())
            )
        ).scalars().all()
        before_rows = (
            await session.execute(select(CardChannelPost.card_id, CardChannelPost.chat_id,
                                        CardChannelPost.cap_hash, CardChannelPost.img_hash))
        ).all()
    before = {
        (int(card_id), int(chat_id)): (str(cap_hash or ""), str(img_hash or ""))
        for card_id, chat_id, cap_hash, img_hash in before_rows
    }
    failed = 0
    for card_id in card_ids:
        try:
            result = await sync_card(bot, int(card_id), channels)
            if result in {"failed", "partial"}:
                failed += 1
        except Exception:
            failed += 1
            logger.exception("Bitta kartani kanal bilan sinxronlashda xato: %s", card_id)
    posted = updated = 0
    async with get_session() as session:
        after_rows = (
            await session.execute(select(CardChannelPost.card_id, CardChannelPost.chat_id,
                                        CardChannelPost.cap_hash, CardChannelPost.img_hash))
        ).all()
    after = {
        (int(card_id), int(chat_id)): (str(cap_hash or ""), str(img_hash or ""))
        for card_id, chat_id, cap_hash, img_hash in after_rows
    }
    posted = sum(1 for key in after if key not in before)
    updated = sum(
        1
        for key, value in after.items()
        if key in before and before[key] != value
    )
    if return_details:
        return {
            "checked": len(card_ids),
            "updated_posts": updated,
            "posted": posted,
            "failed": failed,
        }
    return len(card_ids)


async def run_worker(bot, stop_event: asyncio.Event) -> None:
    """Har ~5 soniyada o'zgargan kartalarni kanalga sinxronlaydi (+ egalar o'zgarishini kuzatadi)."""
    last_recon = 0.0
    last_full = time.monotonic()
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=5.0)
        except asyncio.TimeoutError:
            pass
        if stop_event.is_set():
            continue
        if time.monotonic() - last_recon >= RECONCILE_EVERY:
            last_recon = time.monotonic()
            try:
                await reconcile_owners()
            except Exception:
                logger.exception("Karta egalarini tekshirishda xato")
            try:
                await reconcile_missing_cards(bot)
            except Exception:
                logger.exception("Yetib qolgan karta postlarini tekshirishda xato")
        if time.monotonic() - last_full >= FULL_RESYNC_EVERY:
            last_full = time.monotonic()
            try:
                await sync_all_active_cards(bot)
            except Exception:
                logger.exception("Kanalni davriy to'liq tekshirishda xato")
        if not _DIRTY:
            continue
        batch = [_DIRTY.pop() for _ in range(min(len(_DIRTY), 25))]
        try:
            channels = await get_channels()
        except Exception:
            _DIRTY.update(batch)
            logger.exception("Karta kanali ishchisi xatosi")
            continue
        for cid in sorted(batch):
            try:
                result = await sync_card(bot, cid, channels)
            except Exception:
                result = "failed"
                logger.exception("Karta %s kanal sinxronlashi xatosi", cid)
            if result in ("failed", "partial"):
                _RETRIES[cid] = _RETRIES.get(cid, 0) + 1
                if _RETRIES[cid] <= 6:
                    _DIRTY.add(cid)
            else:
                _RETRIES.pop(cid, None)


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
