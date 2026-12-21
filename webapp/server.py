"""Bot bilan bitta jarayonda ishlaydigan Mini App serveri (aiohttp aiogram bilan keladi)."""
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from aiogram import Bot
from aiogram.types import MenuButtonWebApp, WebAppInfo
from aiohttp import web
from sqlalchemy import case, func, select

from database.session import get_session
from models.card import Card
from models.user import User
from models.user_card import UserCard
from services.community_service import CommunityService
from services.daily_service import DailyService
from services.market_service import MarketService
from services.ranking_service import RankingService
from services.settings_service import SettingsService
from services.user_service import InsufficientCoinsError
from models.base import ensure_utc
from webapp.auth import sign, verify_init_data

logger = logging.getLogger(__name__)
INDEX = Path(__file__).with_name("index.html")
PAGE = 30
BOT = web.AppKey("bot", Bot)
TOKEN = web.AppKey("token", str)


def _card(card: Card, token: str, **extra) -> dict:
    return {
        "name": card.character_name,
        "anime": card.anime_name,
        "rarity": card.rarity,
        "img": f"/img/{card.id}?s={sign(card.id, token)}",
        **extra,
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
        return web.json_response({
            "cards": [_card(v.card, token, listing=v.listing.id, price=int(v.listing.price),
                            mine=v.listing.seller_id == user.id) for v in views],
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
    except (ValueError, TypeError, KeyError):
        return web.json_response({"ok": False, "message": "Narxni butun son bilan yozing."})
    async with get_session() as session:
        user = await _current_user(request, session)
        res = await MarketService.list_card(session, user.id, int(request.match_info["uc_id"]), price)
        if res.success:
            await session.commit()
        else:
            await session.rollback()
    return web.json_response({"ok": res.success, "message": res.message})


async def top(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        entries = await RankingService.get_global_top(session, limit=20)
        return web.json_response({"top": [
            {"rank": e.rank, "name": e.user.first_name, "score": e.score, "cards": e.total_cards,
             "me": e.user.id == user.id} for e in entries]})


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
        vip = bool(user.vip_until and ensure_utc(user.vip_until) > datetime.now(timezone.utc))
        return web.json_response({
            "user": {"name": user.first_name, "coins": user.coins, "level": user.level,
                     "streak": user.daily_streak, "cards": user.total_cards, "vip": vip},
            "cards": [_card(c, request.app[TOKEN], count=n, level=lv, uc=uc) for c, n, lv, uc in rows[:PAGE]],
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
    try:
        data = await request.app[BOT].download(source)
    except Exception:
        logger.warning("Karta rasmi yuklanmadi: %s", card_id, exc_info=True)
        raise web.HTTPNotFound()
    return web.Response(body=data.read(), content_type="image/jpeg",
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
    app = web.Application()
    app[BOT], app[TOKEN] = bot, token
    app.add_routes([web.get("/", index), web.get("/health", health), web.get("/api/me", me),
                    web.post("/api/daily", daily),
                    web.get("/api/market", market), web.get("/api/top", top),
                    web.post(r"/api/sell/{uc_id:\d+}", sell), web.post(r"/api/buy/{listing_id:\d+}", buy),
                    web.get(r"/img/{card_id:\d+}", image)])
    runner = web.AppRunner(app)
    try:
        await runner.setup()
        port = int(os.getenv("PORT", "8080"))
        await web.TCPSite(runner, "0.0.0.0", port).start()
        logger.info("Web ilova 0.0.0.0:%s portida ishga tushdi", port)
        try:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(text="AniCollect", web_app=WebAppInfo(url=url))
            )
            logger.info("Telegram Mini App menyusi ulandi: %s", url)
        except Exception:
            logger.exception("Telegram Mini App menyusi ulanmagan; web server ishlashda qoladi")
    except Exception:
        logger.exception("Web ilova ishga tushmadi")
        await runner.cleanup()
        return None
    return runner
