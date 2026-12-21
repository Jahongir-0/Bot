"""Bot bilan bitta jarayonda ishlaydigan Mini App serveri (aiohttp aiogram bilan keladi)."""
import html
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from aiogram import Bot
from aiogram.types import MenuButtonWebApp, WebAppInfo
from aiohttp import web
from sqlalchemy import case, func, select

from database.session import get_session
from handlers.games import _user_game_lock
from handlers.pack import _pack_lock
from utils.constants import get_pack_configs
from utils.constants import sync_runtime_ranks
from models.card import Card
from models.user import User
from models.user_card import UserCard
from services.auction_wishlist_service import AuctionWishlistService
from services.card_level_service import CardLevelService
from services.community_service import CommunityService
from services.daily_service import DailyService
from services.extra_games_service import ExtraGamesService
from services.gameplay_service import GameplayService
from services.hub_service import HubService
from services.market_service import MarketService
from services.pack_service import PackService
from services.ranking_service import RankingService
from services.settings_service import SettingsService
from services.user_service import InsufficientCoinsError
from models.base import ensure_utc
from webapp.auth import sign, too_fast, verify_init_data

logger = logging.getLogger(__name__)
INDEX = Path(__file__).with_name("index.html")
PAGE = 30
# Telegram'dan yuklangan rasmlar: har ochilishda qayta yuklamaslik uchun
_IMAGES: dict[str, bytes] = {}
_IMAGES_MAX = 200
BOT = web.AppKey("bot", Bot)
TOKEN = web.AppKey("token", str)


def _card(card: Card, token: str, **extra) -> dict:
    return {
        "id": card.id,
        "name": card.character_name,
        "anime": card.anime_name,
        "rarity": card.rarity,
        "img": f"/img/{card.id}?s={sign(card.id, token)}",
        **extra,
    }


def _details(card: Card, level: int, cfg: dict) -> dict:
    """Ochilgan karta oynasi uchun daraja ma'lumotlari (botdagi formulalar)."""
    level = max(1, int(level or 1))
    top_level = int(cfg.get("max_level", 10))
    frame, perk = CardLevelService.level_frame_and_perk(level, top_level)
    return {
        "level": level, "max": top_level, "title": CardLevelService.title_text(level),
        "frame": frame, "perk": perk, "power": CardLevelService.power(card, level, cfg),
        "value": CardLevelService.rank_value_for_card(card, cfg.get("_rcfg") or {}),
        "code": card.card_code,
    }


async def _current_user(request: web.Request, session) -> User:
    tg = verify_init_data(request.headers.get("X-Init-Data", ""), request.app[TOKEN])
    if not tg:
        raise web.HTTPUnauthorized(text="Ilovani Telegram ichidan qayta oching.")
    user = (await session.execute(select(User).where(User.telegram_id == tg["id"]))).scalar_one_or_none()
    if user is None:
        raise web.HTTPNotFound(text="Avval botda /start bosing.")
    until = ensure_utc(user.ban_until) if user.ban_until else None
    if user.is_frozen or (user.is_banned and (until is None or until > datetime.now(timezone.utc))):
        raise web.HTTPForbidden(text="Hisobingiz bloklangan.")
    maint = await SettingsService.get_value(session, "maintenance", {"enabled": False})
    if isinstance(maint, dict) and maint.get("enabled"):
        raise web.HTTPForbidden(text="Texnik ishlar ketmoqda, keyinroq kiring.")
    ok, missing = await CommunityService.check_user_subscriptions(request.app[BOT], session, user, tg["id"])
    await session.commit()
    if not ok:
        channels = [{"title": c.title, "url": c.invite_link or (f"https://t.me/{c.username}" if c.username else "")}
                    for c in missing]
        raise web.HTTPForbidden(text=json.dumps({"channels": channels}), content_type="application/json")
    return user


async def market(request: web.Request) -> web.Response:
    try:
        page = max(1, int(request.query.get("page", 1)))
    except ValueError:
        page = 1
    query = request.query.get("q", "").strip()[:64] or None
    async with get_session() as session:
        user = await _current_user(request, session)
        views, total = await MarketService.get_active_listings(session, page=page, page_size=PAGE, query=query)
        token = request.app[TOKEN]
        cfg = await CardLevelService.get_config(session)
        ids = [v.listing.user_card_id for v in views]
        levels = dict((await session.execute(select(UserCard.id, UserCard.level).where(UserCard.id.in_(ids)))).all())
        return web.json_response({
            "cards": [_card(v.card, token, listing=v.listing.id, price=int(v.listing.price),
                            mine=v.listing.seller_id == user.id,
                            **_details(v.card, levels.get(v.listing.user_card_id, 1), cfg)) for v in views],
            "more": page * PAGE < total,
        })


async def buy(request: web.Request) -> web.Response:
    listing_id = int(request.match_info["listing_id"])
    async with get_session() as session:
        user = await _current_user(request, session)
        try:
            res = await MarketService.buy_listing(session, listing_id, user.id)
        except InsufficientCoinsError:
            await session.rollback()
            return web.json_response({"ok": False, "message": "Tangangiz yetarli emas."})
        if not res.success:
            await session.rollback()
            return web.json_response({"ok": False, "message": res.message})
        seller_tg = res.seller.telegram_id if res.seller else None
        card = _card(res.card, request.app[TOKEN])
        payout = max(1, res.price_paid - res.fee_coins)
        await session.commit()
    if seller_tg:
        try:
            await request.app[BOT].send_message(
                seller_tg, f"💰 Bozordagi kartangiz sotildi: {card['name']}. Sizga {payout} tanga tushdi.",
                parse_mode=None)
        except Exception:
            logger.info("Sotuvchiga xabar yuborilmadi: %s", seller_tg)
    return web.json_response({"ok": True, "message": res.message, "card": card})


async def sell(request: web.Request) -> web.Response:
    try:
        price = int((await request.json())["price"])
    except (ValueError, TypeError, KeyError, OverflowError):
        return web.json_response({"ok": False, "message": "Narxni butun son bilan yozing."})
    async with get_session() as session:
        user = await _current_user(request, session)
        res = await MarketService.list_card(session, user.id, int(request.match_info["uc_id"]), price)
        if res.success:
            await session.commit()
        else:
            await session.rollback()
    return web.json_response({"ok": res.success, "message": res.message})


async def cancel(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        res = await MarketService.cancel_listing(session, int(request.match_info["listing_id"]), user.id)
        if res.success:
            await session.commit()
        else:
            await session.rollback()
    return web.json_response({"ok": res.success, "message": res.message})


async def auctions(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        rows, _total = await AuctionWishlistService.list_active_auctions(session, page=1, page_size=PAGE)
        token = request.app[TOKEN]
        cfg = await CardLevelService.get_config(session)
        return web.json_response({"cards": [
            _card(card, token, auction=a.id, price=int(a.current_price), ends=ensure_utc(a.ends_at).isoformat(),
                  min=int(a.current_price + a.min_step if a.bid_count else a.start_price), bids=a.bid_count,
                  leading=a.highest_bidder_id == user.id, mine=a.seller_user_id == user.id,
                  **_details(card, a.card_level, cfg))
            for a, card in rows]})


async def bid(request: web.Request) -> web.Response:
    auction_id = int(request.match_info["auction_id"])
    try:
        amount = int((await request.json())["amount"])
    except (ValueError, TypeError, KeyError, OverflowError):
        return web.json_response({"ok": False, "message": "Stavkani butun son bilan yozing."})
    async with get_session() as session:
        user = await _current_user(request, session)
        allowed, why = await HubService.scope_allows(
            session, request.app[BOT], user.telegram_id, "auction", auction_id)
        if not allowed:
            return web.json_response({"ok": False, "message": why})
        ok, message = await AuctionWishlistService.place_bid(session, auction_id, user, amount)
        if ok:
            await session.commit()
        else:
            await session.rollback()
    return web.json_response({"ok": ok, "message": message})


async def chest(request: web.Request) -> web.Response:
    """GET holatni qaytaradi, POST bitta sandiq ochadi (botdagi limit va narx bilan)."""
    async with get_session() as session:
        user = await _current_user(request, session)
        uid, message, ok = user.id, "", True
        if request.method == "POST":
            async with _user_game_lock(uid):  # bot bilan bitta qulf: limitdan oshib bo'lmaydi
                ok, message, _payout, _net = await ExtraGamesService.play_chest(session, uid, 1)
                if ok:
                    await session.commit()
                else:
                    await session.rollback()
        enabled, used, limit = await ExtraGamesService.status(session, uid, "chest")
        cfg = await GameplayService.get_game_config(session)
        return web.json_response({
            "ok": ok, "message": re.sub(r"<[^>]+>", "", message), "enabled": enabled,
            "left": max(0, limit - used), "cost": max(1, int(cfg.get("chest_cost", 100)))})


async def wish(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        card = await session.get(Card, int(request.match_info["card_id"]))
        if card is None or card.is_deleted:
            raise web.HTTPNotFound(text="Karta topilmadi.")
        _added, message = await AuctionWishlistService.toggle_wishlist(session, user.id, card.id)
        await session.commit()
    return web.json_response({"message": message})


async def packs(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        sync_runtime_ranks(await GameplayService.get_rank_definitions(session))
        enabled, used, limit = await PackService.get_daily_pack_status(session, user.id)
        return web.json_response({
            "enabled": enabled, "left": max(0, limit - used),
            "packs": [{"tier": k, "name": c["name"], "emoji": c["emoji"], "price": int(c["price"]), "desc": c["desc"]}
                      for k, c in get_pack_configs().items()]})


async def open_pack(request: web.Request) -> web.Response:
    async with get_session() as session:
        uid = (await _current_user(request, session)).id
        async with _pack_lock(uid):  # bot bilan bitta qulf
            sync_runtime_ranks(await GameplayService.get_rank_definitions(session))
            try:
                res = await PackService.open_pack(session, uid, request.match_info["tier"])
            except InsufficientCoinsError:
                await session.rollback()
                return web.json_response({"ok": False, "message": "Tangangiz yetarli emas."})
            if res.success:
                await session.commit()
            else:
                await session.rollback()
        return web.json_response({
            "ok": res.success, "message": html.unescape(re.sub(r"<[^>]+>", "", res.message)),
            "card": _card(res.card, request.app[TOKEN]) if res.success and res.card else None})


async def albums(request: web.Request) -> web.Response:
    """Har bir anime bo'yicha yig'ilgan / jami karta (event kartalarsiz)."""
    async with get_session() as session:
        user = await _current_user(request, session)
        owned = select(UserCard.card_id).where(UserCard.user_id == user.id, UserCard.card_state == "OWNED")
        have = func.count(case((Card.id.in_(owned), Card.id)))
        rows = (await session.execute(
            select(Card.anime_name, have, func.count(Card.id))
            .where(Card.is_deleted.is_(False), Card.is_event_card.is_(False))
            .group_by(Card.anime_name)
            .order_by(have.desc(), func.count(Card.id).desc(), Card.anime_name)
            .limit(PAGE)
        )).all()
    return web.json_response({"albums": [{"anime": a, "have": h, "total": n} for a, h, n in rows]})


async def top(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        entries = await RankingService.get_global_top(session, limit=20)
        return web.json_response({"top": [
            {"rank": e.rank, "name": e.user.first_name, "score": e.score, "cards": e.total_cards,
             "me": e.user.id == user.id} for e in entries]})


@web.middleware
async def guard(request: web.Request, handler) -> web.StreamResponse:
    """Botdagi antiflood o'rnini bosadi: tanga va kartaga tegadigan so'rovlar uchun."""
    if request.method == "POST":
        tg = verify_init_data(request.headers.get("X-Init-Data", ""), request.app[TOKEN])
        if tg and too_fast(str(tg["id"]), time.monotonic()):
            return web.json_response({"ok": False, "message": "Juda tez. Bir soniya kuting."})
    return await handler(request)


async def index(_: web.Request) -> web.FileResponse:
    return web.FileResponse(INDEX)


async def health(_: web.Request) -> web.Response:
    return web.json_response({"ok": True})


async def me(request: web.Request) -> web.Response:
    try:
        offset = max(0, int(request.query.get("offset", 0)))
    except ValueError:
        offset = 0
    async with get_session() as session:
        user = await _current_user(request, session)
        rows = (
            await session.execute(
                select(Card, func.count(UserCard.id), func.max(UserCard.level),
                       func.max(case((UserCard.is_locked.is_(False), UserCard.id))))
                .join(UserCard, UserCard.card_id == Card.id)
                .where(UserCard.user_id == user.id, UserCard.card_state == "OWNED")
                .group_by(Card.id)
                .order_by(Card.base_value.desc(), Card.id)
                .offset(offset)
                .limit(PAGE + 1)
            )
        ).all()
        cfg = await CardLevelService.get_config(session)
        vip = bool(user.vip_until and ensure_utc(user.vip_until) > datetime.now(timezone.utc))
        packs_on, _used, limit = await PackService.get_daily_pack_status(session, user.id)
        chest_on, _used, chest_limit = await ExtraGamesService.status(session, user.id, "chest")
        return web.json_response({
            "chest": chest_on and chest_limit > 0,
            "packs": packs_on and limit > 0,
            "user": {"name": user.first_name, "coins": user.coins, "level": user.level,
                     "streak": user.daily_streak, "cards": user.total_cards, "vip": vip,
                     "xp": int(user.xp or 0), "unique": user.unique_cards, "username": user.username or "",
                     "locked": int(user.locked_coins or 0)},
            "cards": [_card(c, request.app[TOKEN], count=n, uc=uc, **_details(c, lv, cfg)) for c, n, lv, uc in rows[:PAGE]],
            "more": len(rows) > PAGE,
        })


async def daily(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        result = await DailyService.claim_daily(session, user.id)
        if result.success:
            await session.commit()
        token = request.app[TOKEN]
        return web.json_response({
            "ok": result.success,
            "message": result.message,
            "coins": result.coins_awarded,
            "cards": [_card(c, token) for c in (result.card_awarded, result.streak_card) if c],
        })


async def image(request: web.Request) -> web.StreamResponse:
    card_id = int(request.match_info["card_id"])
    if request.query.get("s") != sign(card_id, request.app[TOKEN]):
        raise web.HTTPForbidden()
    async with get_session() as session:
        card = await session.get(Card, card_id)
    if card is None:
        raise web.HTTPNotFound()
    source = card.image_file_id or card.image
    if source.startswith(("https://", "http://")):
        raise web.HTTPFound(source)
    body = _IMAGES.get(source)
    if body is None:
        try:
            body = (await request.app[BOT].download(source)).read()
        except Exception:
            logger.warning("Karta rasmi yuklanmadi: %s", card_id, exc_info=True)
            raise web.HTTPNotFound()
        if len(_IMAGES) >= _IMAGES_MAX:
            _IMAGES.pop(next(iter(_IMAGES)))  # eng eskisini chiqaramiz
        _IMAGES[source] = body
    return web.Response(body=body, content_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=86400"})


async def start_webapp(bot: Bot, token: str) -> Optional[web.AppRunner]:
    """WEBAPP_URL berilgan bo'lsa serverni yoqadi. Xato botni to'xtatmaydi."""
    url = os.getenv("WEBAPP_URL", "").strip().rstrip("/")
    if not url:
        railway_domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip()
        if railway_domain:
            url = f"https://{railway_domain}"
    if not url.startswith("https://"):
        return None
    app = web.Application(middlewares=[guard])
    app[BOT], app[TOKEN] = bot, token
    app.add_routes([web.get("/", index), web.get("/health", health), web.get("/api/me", me), web.post("/api/daily", daily),
                    web.get("/api/market", market), web.get("/api/top", top), web.get("/api/albums", albums), web.get("/api/packs", packs),
                    web.post(r"/api/pack/{tier:\w+}", open_pack), web.post(r"/api/wish/{card_id:\d+}", wish), web.get("/api/chest", chest), web.post("/api/chest", chest), web.get("/api/auctions", auctions),
                    web.post(r"/api/bid/{auction_id:\d+}", bid), web.post(r"/api/cancel/{listing_id:\d+}", cancel),
                    web.post(r"/api/sell/{uc_id:\d+}", sell), web.post(r"/api/buy/{listing_id:\d+}", buy),
                    web.get(r"/img/{card_id:\d+}", image)])
    runner = web.AppRunner(app)
    try:
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "8080"))).start()
        await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="AniCollect", web_app=WebAppInfo(url=url)))
    except Exception:
        logger.exception("Web ilova ishga tushmadi")
        await runner.cleanup()
        return None
    return runner
