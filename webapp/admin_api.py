"""Web admin: tezkor karta qo'shish konveyeri.

Yagona usul: rasmlarni tanlang -> ular fonda yuklanadi -> faqat personaj ismini yozib Enter bosing.
Rasm Telegram'ga adminning o'z chatiga yuboriladi (file_id olish uchun) va darhol o'chiriladi,
shuning uchun u Railway diskiga bog'liq emas.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

from aiogram.exceptions import TelegramRetryAfter
from aiogram.types import BufferedInputFile
from aiohttp import web
from sqlalchemy import func, select

from admin.permissions import perm_ok
from admin.quick_add import quick_create
from config.settings import get_settings
from database.session import get_session
from models.card import Card
from models.base import ensure_utc
from services.card_service import CardService
from services.card_zip_import import rank_table, resolve_rank
from services.community_service import CommunityService
from services.gameplay_service import GameplayService
from utils.actor import set_current_admin
from utils.constants import MEDIA_TYPES, get_rarity_meta, sync_runtime_ranks
from webapp.auth import verify_init_data
from webapp.keys import BOT, TOKEN

logger = logging.getLogger(__name__)
MAX_IMAGE = 8 * 1024 * 1024
UNDO_MINUTES = 60
_LOCKS: Dict[int, asyncio.Lock] = {}
_MAGIC = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"RIFF")  # JPEG, PNG, WEBP


async def _admin_id(request: web.Request, session) -> int:
    """So'rov egasi 'cards' huquqli admin bo'lsa Telegram ID sini qaytaradi, aks holda 401/403."""
    tg = verify_init_data(request.headers.get("X-Init-Data", ""), request.app[TOKEN])
    if not tg:
        raise web.HTTPUnauthorized(text="Ilovani Telegram ichidan qayta oching.")
    tg_id, username = int(tg["id"]), str(tg.get("username") or "")
    ok, perms = await CommunityService.get_admin_permissions(session, tg_id, username)
    settings = get_settings()
    is_super = tg_id in settings.admin_ids or (username and username.lower() in settings.admin_usernames)
    if not (ok and perm_ok(perms, "cards", bool(is_super))):
        raise web.HTTPForbidden(text="Bu bo‘limga ruxsatingiz yo‘q.")
    set_current_admin(tg_id)  # yaratilgan kartaga «kim qo'shgani» yoziladi
    return tg_id


async def is_cards_admin(session, tg_id: int, username: Optional[str]) -> bool:
    ok, perms = await CommunityService.get_admin_permissions(session, tg_id, username)
    settings = get_settings()
    is_super = tg_id in settings.admin_ids or bool(username and username.lower() in settings.admin_usernames)
    return bool(ok and perm_ok(perms, "cards", is_super))


def _today_start() -> datetime:
    tz = timezone(timedelta(hours=5))  # Toshkent
    return datetime.now(timezone.utc).astimezone(tz).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


async def meta(request: web.Request) -> web.Response:
    async with get_session() as session:
        tg_id = await _admin_id(request, session)
        sync_runtime_ranks(await GameplayService.get_rank_definitions(session))
        anime = (await session.execute(
            select(Card.anime_name, Card.media_type, func.count(Card.id))
            .where(Card.is_deleted.is_(False)).group_by(Card.anime_name, Card.media_type)
            .order_by(func.count(Card.id).desc()).limit(400))).all()
        today = (await session.execute(
            select(func.count(Card.id)).where(Card.added_by == tg_id, Card.created_at >= _today_start(), Card.is_deleted.is_(False)))).scalar_one()
        total = (await session.execute(select(func.count(Card.id)).where(Card.is_deleted.is_(False)))).scalar_one()
    return web.json_response({
        "types": list(MEDIA_TYPES),
        "ranks": [{"id": rid, "name": name, "emoji": get_rarity_meta(name).emoji} for rid, name in rank_table()],
        "anime": [{"name": a, "type": t, "count": n} for a, t, n in anime],
        "today": int(today), "total": int(total)})


async def upload(request: web.Request) -> web.Response:
    """Rasm baytlari -> Telegram file_id. Mijoz fonda parallel yuboradi; server navbat bilan uzatadi."""
    async with get_session() as session:
        tg_id = await _admin_id(request, session)
    body = await request.read()
    if not body or len(body) > MAX_IMAGE or not body.startswith(_MAGIC):
        return web.json_response({"ok": False, "message": "Rasm noto‘g‘ri yoki 8 MB dan katta."})
    bot = request.app[BOT]
    async with _LOCKS.setdefault(tg_id, asyncio.Lock()):  # Telegram chatga soniyasiga ~1 xabar
        for attempt in range(2):
            try:
                sent = await bot.send_photo(tg_id, BufferedInputFile(body, "card.jpg"), disable_notification=True)
                break
            except TelegramRetryAfter as exc:
                await asyncio.sleep(min(exc.retry_after, 20))
            except Exception:
                logger.warning("Rasm yuborilmadi", exc_info=True)
                return web.json_response({"ok": False, "message": "Telegram’ga yuklab bo‘lmadi. Botga /start bosganingizni tekshiring."})
        else:
            return web.json_response({"ok": False, "message": "Telegram band. Biroz kutib qayta urinib ko‘ring."})
        await asyncio.sleep(0.25)
    photo = sent.photo[-1]
    asyncio.create_task(_cleanup(bot, tg_id, sent.message_id))  # chat to'lib ketmasligi uchun
    return web.json_response({"ok": True, "fid": photo.file_id, "uid": photo.file_unique_id})


async def _cleanup(bot, chat_id: int, message_id: int) -> None:
    try:
        await bot.delete_message(chat_id, message_id)
    except Exception:
        logger.debug("Vaqtinchalik xabar o‘chirilmadi", exc_info=True)


async def create(request: web.Request) -> web.Response:
    try:
        data = await request.json()
        fid, uid = str(data["fid"]), str(data.get("uid") or "") or None
        name, anime = str(data["name"]).strip()[:128], str(data["anime"]).strip()[:120]
        mtype, rank_id = str(data["type"]), data["rank"]
    except (ValueError, TypeError, KeyError):
        return web.json_response({"ok": False, "message": "Ma’lumot to‘liq emas."})
    if not name or not anime or mtype not in MEDIA_TYPES:
        return web.json_response({"ok": False, "message": "Ism, asar nomi va turini to‘ldiring."})
    async with get_session() as session:
        tg_id = await _admin_id(request, session)
        sync_runtime_ranks(await GameplayService.get_rank_definitions(session))
    rarity = resolve_rank(rank_id)
    if rarity is None:
        return web.json_response({"ok": False, "message": "Rank topilmadi."})
    status, card_id, code = await quick_create(rarity, anime, mtype, fid, name, tg_id, uid)
    if status == "ok":
        return web.json_response({"ok": True, "id": card_id, "code": code})
    if status == "dup":
        return web.json_response({"ok": False, "dup": True, "message": "Bu rasm avval qo‘shilgan."})
    return web.json_response({"ok": False, "message": status})


async def undo(request: web.Request) -> web.Response:
    """Yaqinda o'zi qo'shgan kartani qaytarib oladi (arxivga)."""
    try:
        card_id = int((await request.json())["id"])
    except (ValueError, TypeError, KeyError):
        return web.json_response({"ok": False})
    async with get_session() as session:
        tg_id = await _admin_id(request, session)
        card = await session.get(Card, card_id)
        fresh = card is not None and card.created_at is not None and \
            (datetime.now(timezone.utc) - ensure_utc(card.created_at)) < timedelta(minutes=UNDO_MINUTES)
        if card is None or card.is_deleted or card.added_by != tg_id or not fresh:
            return web.json_response({"ok": False, "message": "Faqat o‘zingiz yaqinda qo‘shgan kartani qaytarish mumkin."})
        await CardService.soft_delete_card(session, card_id, "archive")
        await CommunityService.log_audit(session, tg_id, "card_quick_undo", "card", str(card_id), details={"name": card.character_name})
        await session.commit()
    return web.json_response({"ok": True})


def add_routes(app: web.Application) -> None:
    app.add_routes([
        web.get("/api/admin/cards/meta", meta),
        web.post("/api/admin/cards/upload", upload),
        web.post("/api/admin/cards/create", create),
        web.post("/api/admin/cards/undo", undo),
    ])
