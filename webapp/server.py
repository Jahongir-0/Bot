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
from aiogram.types import LabeledPrice, MenuButtonWebApp, WebAppInfo
from aiohttp import web
from sqlalchemy import and_, case, func, or_, select, update

from config.settings import get_settings
from database.session import get_session
from handlers.games import _user_game_lock
from handlers.pack import _pack_lock
from handlers.support import _notify_admins_support_msg
from utils.constants import get_pack_configs
from utils.constants import get_rank_name_by_order
from utils.constants import sync_runtime_ranks
from models.card import Card
from models.user import User
from models.user_card import UserCard
from services.auction_wishlist_service import AuctionWishlistService
from services.card_level_service import CardLevelService
from services.community_service import CommunityService
from services.daily_quest_service import DailyQuestService
from services.daily_service import DailyService
from services.quest_service import QuestService
from services.event_service import EventService
from services.extra_games_service import ExtraGamesService
from services.gameplay_service import GameplayService
from services.hub_service import HubService
from services.market_service import MarketService
from services.pack_service import PackService
from services.ranking_service import RankingService
from services.admin_service import AdminService
from services.bot_store_service import BotStoreService
from services.coin_gift_service import CoinGiftService
from services.collection_service import CollectionService
from services.offer_service import OfferService
from services.passive_income_service import PassiveIncomeService
from services.settings_service import SettingsService
from services.transfer_service import TransferService
from services.user_service import InsufficientCoinsError, UserService
from models.base import ensure_utc
from middlewares.i18n_mw import LANG_CACHE
from utils.i18n import SUPPORTED_LANGS
from utils.translator import set_current_lang, tr
import secrets
from webapp.admin_api import UPLOAD_DIR, register_admin_routes
from webapp.auth import content_type_for_ext, sign, sign_upload, too_fast, verify_init_data
from models.puzzle import CardPuzzle
from services.battle_service import BattleService
from services.bonus_sub_service import BonusSubService, channel_url
from services.payment_service import PaymentService
from services.puzzle_service import PuzzleService

logger = logging.getLogger(__name__)
INDEX = Path(__file__).with_name("index.html")
STATIC = Path(__file__).with_name("static")
PAGE = 30
_EXTENDED = {"coins", "xp", "quiz", "games", "trades", "auction", "refs", "rare", "mythic", "divine"}
_AVATARS: dict[int, tuple[float, bytes]] = {}  # telegram_id -> (vaqt, jpeg); bo'sh bayt = rasm yo'q
_AVATAR_TTL = 6 * 3600
# Telegram'dan yuklangan rasmlar: har ochilishda qayta yuklamaslik uchun
_IMAGES: dict[str, bytes] = {}
_IMAGES_MAX = 200
BOT = web.AppKey("bot", Bot)
TOKEN = web.AppKey("token", str)


def _avatar(tg_id: int, token: str) -> str:
    return f"/avatar/{tg_id}?s={sign(-tg_id, token)}"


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
        "level": level, "max": top_level, "title": tr(CardLevelService.title_text(level)),
        "frame": tr(frame), "perk": tr(perk), "power": CardLevelService.power(card, level, cfg),
        "value": CardLevelService.rank_value_for_card(card, cfg.get("_rcfg") or {}),
        "code": card.card_code,
    }


async def _tier(session, user: User) -> Optional[dict]:
    """Faol VIP bo'lsa: {key, name, emoji}. Obunasi yo'q yoki muddati tugagan bo'lsa None."""
    if not CommunityService.is_vip_active(user):
        return None
    tiers = (await CommunityService.get_vip_config(session)).get("tiers") or {}
    info = tiers.get(user.vip_tier) or {}
    return {"key": str(user.vip_tier).lower(), "name": info.get("name", "VIP"), "emoji": info.get("emoji", "👑")}


async def _is_webapp_admin(session, tg: dict) -> bool:
    uid = int(tg.get("id") or 0)
    uname = tg.get("username")
    if get_settings().is_admin(uid, uname):
        return True
    is_admin, _perms = await CommunityService.get_admin_permissions(session, uid, uname)
    return bool(is_admin)


async def _current_user(request: web.Request, session) -> User:
    tg = verify_init_data(request.headers.get("X-Init-Data", ""), request.app[TOKEN])
    if not tg:
        raise web.HTTPUnauthorized(text="Ilovani Telegram ichidan qayta oching.")
    user = (await session.execute(select(User).where(User.telegram_id == tg["id"]))).scalar_one_or_none()
    if user is None:
        raise web.HTTPNotFound(text="Avval botda /start bosing.")
    set_current_lang(user.language)  # xizmat xabarlari ham shu tilda qaytadi
    is_adm = await _is_webapp_admin(session, tg)
    until = ensure_utc(user.ban_until) if user.ban_until else None
    if not is_adm and (user.is_frozen or (user.is_banned and (until is None or until > datetime.now(timezone.utc)))):
        raise web.HTTPForbidden(text=tr("Hisobingiz bloklangan."))
    maint = await SettingsService.get_value(session, "maintenance", {"enabled": False})
    if not is_adm and isinstance(maint, dict) and maint.get("enabled"):
        raise web.HTTPForbidden(text=tr("Texnik ishlar ketmoqda, keyinroq kiring."))
    if not is_adm:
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
            return web.json_response({"ok": False, "message": tr("Tangangiz yetarli emas.")})
        if not res.success:
            await session.rollback()
            return web.json_response({"ok": False, "message": tr(res.message)})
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
    return web.json_response({"ok": True, "message": tr(res.message), "card": card})


async def sell(request: web.Request) -> web.Response:
    try:
        price = int((await request.json())["price"])
    except (ValueError, TypeError, KeyError, OverflowError):
        return web.json_response({"ok": False, "message": tr("Narxni butun son bilan yozing.")})
    async with get_session() as session:
        user = await _current_user(request, session)
        res = await MarketService.list_card(session, user.id, int(request.match_info["uc_id"]), price)
        if res.success:
            await session.commit()
        else:
            await session.rollback()
    return web.json_response({"ok": res.success, "message": tr(res.message)})


async def cancel(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        res = await MarketService.cancel_listing(session, int(request.match_info["listing_id"]), user.id)
        if res.success:
            await session.commit()
        else:
            await session.rollback()
    return web.json_response({"ok": res.success, "message": tr(res.message)})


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
        return web.json_response({"ok": False, "message": tr("Stavkani butun son bilan yozing.")})
    async with get_session() as session:
        user = await _current_user(request, session)
        allowed, why = await HubService.scope_allows(
            session, request.app[BOT], user.telegram_id, "auction", auction_id)
        if not allowed:
            return web.json_response({"ok": False, "message": tr(why)})
        ok, message = await AuctionWishlistService.place_bid(session, auction_id, user, amount)
        if ok:
            await session.commit()
        else:
            await session.rollback()
    return web.json_response({"ok": ok, "message": tr(message)})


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
            "ok": ok, "message": tr(re.sub(r"<[^>]+>", "", message)), "enabled": enabled,
            "left": max(0, limit - used), "cost": max(1, int(cfg.get("chest_cost", 100)))})


async def wish(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        card = await session.get(Card, int(request.match_info["card_id"]))
        if card is None or card.is_deleted:
            raise web.HTTPNotFound(text=tr("Karta topilmadi."))
        _added, message = await AuctionWishlistService.toggle_wishlist(session, user.id, card.id)
        await session.commit()
    return web.json_response({"message": tr(message)})


async def packs(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        sync_runtime_ranks(await GameplayService.get_rank_definitions(session))
        enabled, used, limit = await PackService.get_daily_pack_status(session, user.id)
        return web.json_response({
            "enabled": enabled, "left": max(0, limit - used),
            "packs": [{"tier": k, "name": tr(c["name"]), "emoji": c["emoji"], "price": int(c["price"]), "desc": tr(c["desc"])}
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
                return web.json_response({"ok": False, "message": tr("Tangangiz yetarli emas.")})
            if res.success:
                await session.commit()
            else:
                await session.rollback()
        return web.json_response({
            "ok": res.success, "message": tr(html.unescape(re.sub(r"<[^>]+>", "", res.message))),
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


async def notifications(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        notes, _total = await CommunityService.list_notifications(session, user.id, page=1, page_size=12)
        return web.json_response({"items": [{"title": n.title, "body": n.body, "new": not n.is_read} for n in notes]})


async def flip(request: web.Request) -> web.Response:
    """Tanga tashlash: garov, limit va yutuq botdagi bilan bir xil."""
    try:
        data = await request.json()
        choice, bet = str(data["choice"]), int(data["bet"])
    except (ValueError, TypeError, KeyError, OverflowError):
        return web.json_response({"ok": False, "message": tr("Noto‘g‘ri tanlov.")})
    async with get_session() as session:
        uid = (await _current_user(request, session)).id
        async with _user_game_lock(uid):
            ok, message, won, _net = await GameplayService.play_coin_flip(session, uid, choice, bet)
            if ok:
                await session.commit()
            else:
                await session.rollback()
    return web.json_response({"ok": ok, "won": won, "message": tr(re.sub(r"<[^>]+>", "", message))})


async def lucky(request: web.Request) -> web.Response:
    """Omadli karta: 3 kartadan biri (bepul, limit botdagi bilan bir xil)."""
    try:
        slot = int((await request.json())["slot"])
    except (ValueError, TypeError, KeyError, OverflowError):
        return web.json_response({"ok": False, "message": tr("1 dan 3 gacha karta tanlang.")})
    async with get_session() as session:
        uid = (await _current_user(request, session)).id
        async with _user_game_lock(uid):
            ok, message, coins = await GameplayService.play_lucky_card(session, uid, slot)
            if ok:
                await session.commit()
            else:
                await session.rollback()
    return web.json_response({"ok": ok, "coins": coins, "message": tr(re.sub(r"<[^>]+>", "", message))})


async def upgrade(request: web.Request) -> web.Response:
    """Kartani tanga bilan bir daraja kuchaytiradi (botdagi narx va qoida)."""
    uc_id, card_json = int(request.match_info["uc_id"]), None
    async with get_session() as session:
        uid = (await _current_user(request, session)).id
        async with _user_game_lock(uid):  # ikki marta bosilsa ikki marta yechilmasin
            res = await CardLevelService.upgrade_with_coins(session, uid, uc_id)
            if res.success:
                await session.commit()
            else:
                await session.rollback()
        if res.success:  # yangilangan karta: oyna o'sha joyning o'zida yangilanadi, ketma-ket kuchaytirish mumkin
            owned = await session.get(UserCard, uc_id)
            card = await session.get(Card, owned.card_id)
            cfg = await CardLevelService.get_config(session)
            data = _details(card, owned.level, cfg)
            if data["level"] < data["max"]:
                data.update(up=uc_id, cost=CardLevelService.upgrade_cost(data["value"], data["level"], cfg))
            card_json = _card(card, request.app[TOKEN], fav=bool(owned.is_favorite), show=bool(owned.is_showcased),
                              **({} if owned.is_locked else {"uc": uc_id}), **data)
    message = f"🎉 {tr(CardLevelService.title_text(res.new_level))}" if res.success else tr(res.message)
    return web.json_response({"ok": res.success, "level": res.new_level, "message": message, "card": card_json})


async def bot_sell(request: web.Request) -> web.Response:
    """GET: botga sotish narxi. POST: sotish (narx va qoidalar botdagidek)."""
    uc_id = int(request.match_info["uc_id"])
    async with get_session() as session:
        uid = (await _current_user(request, session)).id
        if request.method == "GET":
            ok, message, quote = await MarketService.get_bot_sell_quote(session, uid, uc_id)
            return web.json_response({
                "ok": ok, "message": tr(message), "price": quote.total_price if ok else 0,
                "favorite": bool(ok and quote.is_favorite), "showcased": bool(ok and quote.is_showcased)})
        async with _user_game_lock(uid):
            res = await MarketService.sell_to_bot(session, uid, uc_id)
            if res.success:
                await session.commit()
            else:
                await session.rollback()
    message = f"+{res.price_paid} 🪙" if res.success else tr(res.message)
    return web.json_response({"ok": res.success, "message": message})


async def quests(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        groups = []
        for kind, title in (("d", "Kunlik vazifalar"), ("w", "Haftalik vazifalar"), ("main", "Asosiy vazifalar")):
            if kind == "main":
                items, bonus = await QuestService.get_user_quests(session, user), False
            else:
                items, all_done, bonus_taken, _ = await DailyQuestService.get(session, user, kind)
                bonus = all_done and not bonus_taken
            groups.append({
                "kind": kind, "title": title,
                "ready": bonus or any(q.completed and not q.claimed for q in items),
                "items": [{"title": tr(q.title), "current": q.current, "target": q.target,
                           "reward": q.reward, "claimed": q.claimed} for q in items]})
    return web.json_response({"groups": groups})


async def claim_quests(request: web.Request) -> web.Response:
    kind = request.match_info["kind"]
    async with get_session() as session:
        uid = (await _current_user(request, session)).id
        async with _user_game_lock(uid):  # mukofot ikki marta berilmasin
            if kind == "main":
                coins, _titles = await QuestService.claim_all_quests(session, uid)
            else:
                coins, _count = await DailyQuestService.claim(session, uid, kind)
            if coins > 0:
                await session.commit()
            else:
                await session.rollback()
    return web.json_response({"ok": coins > 0, "message": f"+{coins} 🪙"})


async def gift(request: web.Request) -> web.Response:
    """Bepul sovg'a. confirm=false: faqat qabul qiluvchini ko'rsatadi, hech narsa o'zgarmaydi."""
    try:
        data = await request.json()
        query, confirm = str(data.get("to", ""))[:64], data.get("confirm") is True
        target_uid = int(data["uid"]) if data.get("uid") else None
    except (ValueError, TypeError, KeyError, AttributeError):
        return web.json_response({"ok": False, "message": tr("Username yoki ID yozing.")})
    async with get_session() as session:
        user = await _current_user(request, session)
        other = await session.get(User, target_uid) if target_uid else await UserService.find_user(session, query)
        if other is None or other.id == user.id or other.is_banned:
            return web.json_response({"ok": False, "message": tr("Bunday foydalanuvchi topilmadi.")})
        if not confirm:
            return web.json_response({
                "ok": True,
                "uid": other.id,
                "name": other.first_name,
                "username": other.username or "",
            })
        async with _user_game_lock(user.id):
            res = await TransferService.create_pending_transfer(
                session, user.id, other.id, int(request.match_info["uc_id"]))
            if res.success:
                res = await TransferService.confirm_transfer(session, res.transfer.id, user.id)
            if not res.success:
                await session.rollback()
                return web.json_response({"ok": False, "message": tr(res.message)})
            card_name, sender, receiver_tg = res.card.character_name, user.first_name, other.telegram_id
            await CommunityService.notify_user(
                session, other.id, "transfer", "🎁 Sizga karta sovg‘a qilindi!", f"{sender}: {card_name}")
            await session.commit()
    try:
        await request.app[BOT].send_message(
            receiver_tg, f"🎁 {sender} sizga karta sovg‘a qildi: {card_name}", parse_mode=None)
    except Exception:
        logger.info("Sovg'a xabari yuborilmadi: %s", receiver_tg)
    return web.json_response({
        "ok": True,
        "message": f"🎁 {card_name} sovg‘a qilindi.",
    })


async def merge(request: web.Request) -> web.Response:
    """GET: birlashtirish variantlari. POST: kartalarni topshirib, yuqori rankli bitta karta olish."""
    async with get_session() as session:
        uid = (await _current_user(request, session)).id
        sync_runtime_ranks(await GameplayService.get_rank_definitions(session))
        if request.method == "POST":
            async with _user_game_lock(uid):
                ok, message, card = await CardLevelService.merge(session, uid, int(request.match_info["order"]))
                if ok:
                    await session.commit()
                else:
                    await session.rollback()
            return web.json_response({
                "ok": ok, "message": "" if ok else tr(re.sub(r"<[^>]+>", "", message)),
                "card": _card(card, request.app[TOKEN]) if ok else None})
        cfg = await CardLevelService.get_config(session)
        limit = max(0, int(cfg.get("merge_daily_limit", 1)))
        used = await CardLevelService.merge_used_today(session, uid) if limit else 0
        options = [{"order": order, "need": need, "have": await CardLevelService.count_spare(session, uid, order),
                    "from": get_rank_name_by_order(order), "to": get_rank_name_by_order(order + 1)}
                   for order, need in CardLevelService.merge_options(cfg)]
    return web.json_response({"options": options, "left": max(0, limit - used) if limit else None})


async def avatar(request: web.Request) -> web.Response:
    """Telegram profil rasmi (imzolangan havola, xotirada 6 soat saqlanadi)."""
    tg_id = int(request.match_info["tg_id"])
    if request.query.get("s") != sign(-tg_id, request.app[TOKEN]):
        raise web.HTTPForbidden()
    now = time.monotonic()
    cached = _AVATARS.get(tg_id)
    if cached is None or now - cached[0] > _AVATAR_TTL:
        body = b""
        try:
            photos = None
            if tg_id < 0:  # guruh: profil rasmi chat ma'lumotidan olinadi
                chat = await request.app[BOT].get_chat(tg_id)
                if chat.photo:
                    body = (await request.app[BOT].download(chat.photo.small_file_id)).read()
            else:
                photos = await request.app[BOT].get_user_profile_photos(tg_id, limit=1)
            if photos and photos.photos:
                sizes = photos.photos[0]
                pick = next((p for p in sizes if p.width >= 200), sizes[-1])
                body = (await request.app[BOT].download(pick.file_id)).read()
        except Exception:
            logger.info("Profil rasmi olinmadi: %s", tg_id)
        if len(_AVATARS) >= 500:
            _AVATARS.pop(next(iter(_AVATARS)))
        cached = _AVATARS[tg_id] = (now, body)
    if not cached[1]:
        raise web.HTTPNotFound()
    return web.Response(body=cached[1], content_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


async def find(request: web.Request) -> web.Response:
    """Qidiruv: kind=cards (butun katalog) yoki kind=players."""
    query = request.query.get("q", "").strip()[:40]
    kind = request.query.get("kind", "cards")
    async with get_session() as session:
        user = await _current_user(request, session)
        token = request.app[TOKEN]
        if len(query) < 2:
            return web.json_response({"cards": [], "players": []})
        if kind == "players":
            found = await UserService.search_users_list(session, query, exclude_user_id=user.id, limit=12)
            return web.json_response({"players": [
                {"uid": u.id, "name": u.first_name, "username": u.username or "", "level": u.level, "cards": u.total_cards,
                 "avatar": _avatar(u.telegram_id, token)} for u in found]})
        cfg = await CardLevelService.get_config(session)
        like = lambda col: func.lower(col).contains(query.lower(), autoescape=True)
        rows = (await session.execute(
            select(Card, UserCard.level)
            .outerjoin(UserCard, and_(UserCard.card_id == Card.id, UserCard.user_id == user.id,
                                      UserCard.card_state == "OWNED"))
            .where(Card.is_deleted.is_(False), or_(like(Card.character_name), like(Card.anime_name)))
            .order_by(Card.base_value.desc(), Card.id)
            .limit(PAGE)
        )).all()
        out = []
        for card, level in rows:
            data = _details(card, level or 1, cfg)
            if level is None:  # kartada yo'q: faqat ko'rish uchun
                data.update(level=0, title="", frame="", perk="")
            out.append(_card(card, token, owned=level is not None, **data))
        return web.json_response({"cards": out})


async def owners(request: web.Request) -> web.Response:
    """Kartaning egalari (botdagi qidiruv kabi), taklif yuborish uchun."""
    async with get_session() as session:
        user = await _current_user(request, session)
        hidden = await AdminService.get_excluded_admin_user_ids(session)
        conds = [UserCard.card_id == int(request.match_info["card_id"]), UserCard.card_state == "OWNED",
                 User.is_banned.is_(False), User.id != user.id]
        if hidden:
            conds.append(User.id.not_in(hidden))
        rows = (await session.execute(
            select(UserCard.id, UserCard.level, UserCard.is_locked, User)
            .join(User, User.id == UserCard.user_id).where(*conds)
            .order_by(UserCard.level.desc(), UserCard.id).limit(20))).all()
        token = request.app[TOKEN]
        return web.json_response({"owners": [
            {"uc": uc, "uid": u.id, "level": lv or 1, "locked": bool(lk), "name": u.first_name,
             "username": u.username or "", "avatar": _avatar(u.telegram_id, token)} for uc, lv, lk, u in rows]})


async def send_offer(request: web.Request) -> web.Response:
    """Taklif: coin (give yo'q) yoki karta almashuv (give = o'zimning user_card id)."""
    try:
        data = await request.json()
        target = int(request.match_info["uc_id"])
        give = int(data["give"]) if data.get("give") else None
        amount = int(data.get("amount") or 0)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return web.json_response({"ok": False, "message": tr("Noto‘g‘ri taklif.")})
    async with get_session() as session:
        uid = (await _current_user(request, session)).id
        async with _user_game_lock(uid):
            try:
                if give:
                    res = await OfferService.create_card_offer(session, uid, target, give)
                    title = "🎴 Yangi karta taklifi!"
                    body = f"{res.buyer.first_name}: {res.offered_card.character_name} ⇄ {res.card.character_name}" if res.success else ""
                else:
                    res = await OfferService.create_offer(session, uid, target, amount)
                    title = "💰 Yangi coin taklifi!"
                    body = f"{res.buyer.first_name}: {res.card.character_name} — {amount:,} 🪙" if res.success else ""
            except InsufficientCoinsError:
                await session.rollback()
                return web.json_response({"ok": False, "message": tr("Tangangiz yetarli emas.")})
            if not res.success:
                await session.rollback()
                return web.json_response({"ok": False, "message": tr(res.message)})
            owner_tg = res.owner.telegram_id
            await CommunityService.notify_user(session, res.owner.id, "offer", title, body)
            await session.commit()
    try:
        await request.app[BOT].send_message(owner_tg, f"{title}\n{body}", parse_mode=None)
    except Exception:
        logger.info("Taklif xabari yuborilmadi: %s", owner_tg)
    return web.json_response({"ok": True, "message": "✅"})


async def offers(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        token = request.app[TOKEN]
        incoming = await OfferService.get_incoming_offers(session, user.id)
        outgoing = await OfferService.get_outgoing_offers(session, user.id)

        # Karta almashuvida evaziga berilayotgan karta ham ko'rsatiladi
        given_ids = [o.offered_user_card_id for o, _c, _u in incoming + outgoing if o.offered_user_card_id]
        given: dict = {}
        if given_ids:
            rows = await session.execute(
                select(UserCard.id, Card).join(Card, Card.id == UserCard.card_id).where(UserCard.id.in_(given_ids))
            )
            given = {uc_id: _card(card, token) for uc_id, card in rows.all()}

        def pack(rows):
            return [{"id": o.id, "card": c.character_name, "who": u.first_name,
                     "avatar": _avatar(u.telegram_id, token), "want": _card(c, token),
                     "give": given.get(o.offered_user_card_id),
                     "swap": getattr(o, "offer_type", "coins") == "card", "amount": int(o.amount or 0)}
                    for o, c, u in rows]

        data = {"incoming": pack(incoming), "outgoing": pack(outgoing)}
        await session.commit()  # eskirgan takliflar tozalandi
        return web.json_response(data)


async def answer_offer(request: web.Request) -> web.Response:
    """accept: egasi qabul qiladi; reject: egasi rad etadi yoki taklif beruvchi bekor qiladi."""
    action, offer_id = request.match_info["action"], int(request.match_info["offer_id"])
    async with get_session() as session:
        uid = (await _current_user(request, session)).id
        async with _user_game_lock(uid):
            if action == "accept":
                res = await OfferService.accept_offer(session, offer_id, uid)
                title, text = "✅ Taklifingiz qabul qilindi!", "bo‘yicha taklifingiz qabul qilindi!"
            else:
                res = await OfferService.reject_offer(session, offer_id, uid)
                title, text = "❌ Taklifingiz rad etildi", "bo‘yicha taklifingiz rad etildi."
            if not res.success:
                await session.rollback()
                return web.json_response({"ok": False, "message": tr(res.message)})
            if res.buyer is not None and res.buyer.id != uid:
                await CommunityService.notify_user(
                    session, res.buyer.id, "offer", title, f"{res.card.character_name if res.card else ''} {text}")
            await session.commit()
    return web.json_response({"ok": True, "message": "✅"})


async def player(request: web.Request) -> web.Response:
    """Boshqa foydalanuvchining ochiq profili. Ko'rinishi uning VIP darajasiga qarab farq qiladi."""
    async with get_session() as session:
        viewer = await _current_user(request, session)
        other = await session.get(User, int(request.match_info["uid"]))
        hidden = await AdminService.get_excluded_admin_user_ids(session)
        try:
            offset = max(0, int(request.query.get("offset", 0)))
        except ValueError:
            offset = 0
        if other is None or other.is_banned or other.id in hidden:
            raise web.HTTPNotFound(text=tr("Foydalanuvchi topilmadi."))
        token = request.app[TOKEN]
        cfg = await CardLevelService.get_config(session)
        rows = (await session.execute(
            select(Card, UserCard.id, UserCard.level, UserCard.is_locked, UserCard.is_favorite)
            .join(UserCard, UserCard.card_id == Card.id)
            .where(UserCard.user_id == other.id, UserCard.card_state == "OWNED")
            .order_by(UserCard.is_favorite.desc(), Card.base_value.desc(), Card.id).offset(offset).limit(PAGE + 1))).all()

        def pack(row):
            card, uc_id, level, locked, fav = row
            return _card(card, token, favorite=bool(fav), **({} if locked else {"uc": uc_id}), **_details(card, level, cfg))
        mine = other.id == viewer.id
        rank = (await RankingService.get_user_ranks(session, other.id))[0]
        return web.json_response({
            "uid": other.id, "me": mine, "name": other.first_name, "username": other.username or "",
            "avatar": _avatar(other.telegram_id, token), "level": other.level, "xp": int(other.xp or 0),
            "coins": other.coins, "cards": other.total_cards, "unique": other.unique_cards, "rank": rank,
            "streak": other.daily_streak, "tier": await _tier(session, other),
            "favorites": [pack(r) for r in rows if r[4]][:6] if offset == 0 else [],
            "collection": [pack(r) for r in rows[:PAGE]], "more": len(rows) > PAGE})


async def send_coins(request: web.Request) -> web.Response:
    """Boshqa foydalanuvchiga coin yuborish (limit, komissiya va qoidalar botdagidek)."""
    try:
        amount = int((await request.json())["amount"])
    except (ValueError, TypeError, KeyError, OverflowError):
        return web.json_response({"ok": False, "message": tr("Miqdorni butun son bilan yozing.")})
    async with get_session() as session:
        user = await _current_user(request, session)
        other_id = int(request.match_info["uid"])
        async with _user_game_lock(user.id):
            ok, message, received, _balance = await CoinGiftService.send_coins(session, user.id, other_id, amount)
            if not ok:
                await session.rollback()
                return web.json_response({"ok": False, "message": tr(message)})
            other = await session.get(User, other_id)
            sender, receiver_tg = user.first_name, other.telegram_id
            await CommunityService.notify_user(
                session, other_id, "coins", "🪙 Sizga coin yuborildi!", f"{sender}: +{received:,} 🪙")
            await session.commit()
    try:
        await request.app[BOT].send_message(receiver_tg, f"🪙 {sender} sizga {received:,} coin yubordi!", parse_mode=None)
    except Exception:
        logger.info("Coin xabari yuborilmadi: %s", receiver_tg)
    return web.json_response({"ok": True, "message": f"✅ {received:,} 🪙"})


async def mark(request: web.Request) -> web.Response:
    """Sevimli (fav) yoki vitrina (show) belgisini almashtiradi."""
    kind, uc_id = request.match_info["kind"], int(request.match_info["uc_id"])
    async with get_session() as session:
        user = await _current_user(request, session)
        if kind == "fav":
            state = await CollectionService.toggle_favorite_for_card(session, user.id, uc_id)
        else:
            uc = await session.get(UserCard, uc_id)
            if uc is None or uc.user_id != user.id:
                raise web.HTTPNotFound(text=tr("Karta topilmadi."))
            uc.is_showcased = state = not bool(uc.is_showcased)
        await session.commit()
    return web.json_response({"state": bool(state)})


async def wishlist(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        cfg = await CardLevelService.get_config(session)
        cards = await AuctionWishlistService.get_user_wishlist(session, user.id)
        out = []
        for card in cards[:PAGE]:
            data = _details(card, 1, cfg)
            data.update(level=0, title="", frame="", perk="")
            out.append(_card(card, request.app[TOKEN], owned=False, **data))
    return web.json_response({"cards": out})


async def referral(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        cfg = await SettingsService.get_referral_config(session)
        count = int(user.referral_count or 0)
    bot_name = (await request.app[BOT].get_me()).username or ""
    link = f"https://t.me/{bot_name}?start=ref_{user.telegram_id}" if bot_name else ""
    return web.json_response({"link": link, "count": count, "inviter": cfg["inviter_coins"], "invitee": cfg["invitee_coins"]})


async def vip(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        cfg = await CommunityService.get_vip_config(session)
        tiers = [{"key": key, "name": tier.get("name", key), "emoji": tier.get("emoji", "👑"), "coins": int(tier.get("coins", 0)),
                  "stars": int(tier.get("stars", 0)), "days": int(tier.get("duration_days", 30)),
                  "mult": float(tier.get("daily_bonus_mult", 1)), "ads": bool(tier.get("no_ads")),
                  "sub": bool(tier.get("bypass_forced_sub"))} for key, tier in (cfg.get("tiers") or {}).items()]
        until = ensure_utc(user.vip_until).strftime("%d.%m.%Y") if CommunityService.is_vip_active(user) else ""
        return web.json_response({"enabled": bool(cfg.get("enabled", True)), "stars_on": bool(get_settings().enable_telegram_stars),
                                  "tier": await _tier(session, user), "until": until, "tiers": tiers})


async def vip_buy(request: web.Request) -> web.Response:
    """coins: coin bilan darhol. stars: Telegram Stars hisob-fakturasi havolasini qaytaradi (to'lovni bot qabul qiladi)."""
    tier_key, how = request.match_info["tier"], request.match_info["how"]
    async with get_session() as session:
        user = await _current_user(request, session)
        cfg = await CommunityService.get_vip_config(session)
        tier = (cfg.get("tiers") or {}).get(tier_key)
        if not cfg.get("enabled", True) or not tier:
            return web.json_response({"ok": False, "message": tr("VIP daraja topilmadi.")})
        if how == "coins":
            async with _user_game_lock(user.id):
                ok, message = await CommunityService.buy_vip_with_coins(session, user, tier_key)
                if ok:
                    await session.commit()
                else:
                    await session.rollback()
            return web.json_response({"ok": ok, "message": tr(message)})
        stars = int(tier.get("stars", 0))
        if not get_settings().enable_telegram_stars or stars <= 0:
            return web.json_response({"ok": False, "message": tr("Telegram Stars vaqtincha o‘chirilgan.")})
        link = await request.app[BOT].create_invoice_link(
            title=f"💎 {tier.get('name', tier_key)}", description=f"30 kunlik VIP obuna ({stars} Stars)",
            payload=f"vip:{tier_key}:{user.telegram_id}", provider_token="", currency="XTR",
            prices=[LabeledPrice(label="VIP Obuna", amount=stars)])
        return web.json_response({"ok": True, "url": link})


async def set_lang(request: web.Request) -> web.Response:
    """Tilni almashtiradi (botdagi /lang bilan bir xil: foydalanuvchi tili saqlanadi)."""
    try:
        lang = str((await request.json())["lang"])
    except (ValueError, TypeError, KeyError):
        lang = ""
    if lang not in SUPPORTED_LANGS:
        return web.json_response({"ok": False})
    async with get_session() as session:
        user = await _current_user(request, session)
        await session.execute(update(User).where(User.id == user.id).values(language=lang))
        await session.commit()
        tg_id = user.telegram_id
    LANG_CACHE[tg_id] = lang
    return web.json_response({"ok": True})


async def events(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        cfg = await CardLevelService.get_config(session)
        out = []
        for ev, card in await EventService.get_active_events(session):
            owned = await UserService.owns_card(session, user.id, card.id)
            data = _details(card, ev.card_level, cfg)
            out.append(_card(card, request.app[TOKEN], event=ev.id, coins=ev.price_coins, stars=ev.price_stars, sold=ev.sold_count,
                             total=ev.total_copies, ends=ensure_utc(ev.ends_at).isoformat(), have=owned, **data))
    return web.json_response({"cards": out})


async def event_buy(request: web.Request) -> web.Response:
    """coins: darhol. stars: Stars hisob-fakturasi havolasi (to'lovni bot qabul qiladi)."""
    event_id, how = int(request.match_info["event_id"]), request.match_info["how"]
    async with get_session() as session:
        user = await _current_user(request, session)
        allowed, why = await HubService.scope_allows(session, request.app[BOT], user.telegram_id, "event", event_id)
        if not allowed:
            return web.json_response({"ok": False, "message": tr(why)})
        async with _user_game_lock(user.id):
            if how == "coins":
                res = await EventService.buy_with_coins(session, event_id, user)
                payload = None
            else:
                res, payload = await EventService.create_stars_order(session, event_id, user)
            if res.success:
                await session.commit()
            else:
                await session.rollback()
        if not res.success:
            return web.json_response({"ok": False, "message": tr(res.message)})
        if how == "coins":
            return web.json_response({"ok": True, "message": f"🎉 {res.card.character_name}"})
        card, ev = res.card, res.event
        link = await request.app[BOT].create_invoice_link(
            title=f"🎯 {card.character_name}"[:32], description=f"Limitli event kartasi — {card.anime_name}. Bir kishi — bitta nusxa."[:255],
            payload=payload, provider_token="", currency="XTR",
            prices=[LabeledPrice(label=card.character_name[:32], amount=int(ev.price_stars))])
        return web.json_response({"ok": True, "url": link})


async def income(request: web.Request) -> web.Response:
    """GET: passiv daromad holati. POST: yig'ib olish (qoidalar botdagidek)."""
    async with get_session() as session:
        user = await _current_user(request, session)
        bot = request.app[BOT]
        if request.method == "POST":
            async with _user_game_lock(user.id):
                ok, message, amount = await PassiveIncomeService.collect(session, user, bot)
                if ok:
                    await session.commit()
                else:
                    await session.rollback()
            return web.json_response({"ok": ok, "message": f"+{amount:,} 🪙" if ok else tr(message)})
        info = await PassiveIncomeService.status(session, user, bot)
        await session.commit()
        cfg = info["cfg"]
        return web.json_response({
            "enabled": bool(cfg["enabled"]), "hourly": int(info["hourly"]), "counted": int(info["counted"]),
            "hours": round(float(info["hours"]), 1), "max_hours": int(cfg["max_hours"]), "pending": int(info["pending"]),
            "remaining": info["remaining"], "sub_active": bool(info.get("sub_active")), "sub_pct": int(info.get("sub_pct") or 0),
            "sub_offer": int(info.get("sub_offer_pct") or 0),
            "top": [{"name": name, "level": lvl, "hourly": int(h)} for name, lvl, h in info["top"]]})


async def achievements(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        everything, unlocked = await GameplayService.get_user_achievements(session, user.id)
    return web.json_response({"items": [
        {"icon": a.icon, "title": tr(a.title), "desc": tr(a.description), "reward": int(a.reward_coins or 0), "done": a.id in unlocked}
        for a in everything]})


async def store(request: web.Request) -> web.Response:
    async with get_session() as session:
        await _current_user(request, session)
        cfg = await CardLevelService.get_config(session)
        scfg = await SettingsService.get_bot_store_config(session)
        rows, _total = (await BotStoreService.list_active_listings(session, page=1, page_size=PAGE)) if scfg["enabled"] and scfg["buy_enabled"] else ([], 0)
        cards = [_card(card, request.app[TOKEN], store=item.id, price=int(item.price_coins), **_details(card, item.card_level, cfg))
                 for item, card in rows]
    return web.json_response({"cards": cards, "enabled": bool(scfg["enabled"] and scfg["buy_enabled"])})


async def store_buy(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        async with _user_game_lock(user.id):
            try:
                res = await BotStoreService.buy_listing(session, int(request.match_info["listing_id"]), user.id)
            except InsufficientCoinsError:
                await session.rollback()
                return web.json_response({"ok": False, "message": tr("Tangangiz yetarli emas.")})
            if res.success:
                await session.commit()
            else:
                await session.rollback()
    if not res.success:
        return web.json_response({"ok": False, "message": tr(res.message)})
    extra = ""
    if res.is_duplicate:
        extra = f" · +{res.refund:,} 🪙" if res.maxed else f" · {res.level_before} → {res.level_after} lvl"
    return web.json_response({"ok": True, "message": f"🎉 {res.card.character_name}{extra}"})


async def support(request: web.Request) -> web.Response:
    """GET: murojaatlar ro'yxati (yoki bittasi). POST: yangi murojaat yoki mavjudiga javob (adminlarga botdagidek boradi)."""
    tid = int(request.match_info.get("tid", 0))
    async with get_session() as session:
        user = await _current_user(request, session)
        if request.method == "GET":
            if not tid:
                tickets = await CommunityService.list_tickets(session, user_id=user.id)
                return web.json_response({"tickets": [{"id": x.id, "subject": x.subject, "status": x.status} for x in tickets]})
            found = await CommunityService.get_ticket_with_messages(session, tid)
            if found is None or found[0].user_id != user.id:
                raise web.HTTPNotFound(text=tr("Murojaat topilmadi."))
            ticket, msgs, _ = found
            return web.json_response({"id": ticket.id, "subject": ticket.subject, "status": ticket.status, "messages": [
                {"mine": m.sender_type == "user", "text": m.body, "media": m.media_type or ""} for m in msgs[-30:]]})
        try:
            data = await request.json()
            body = str(data.get("body", "")).strip()[:1500]
            subject = str(data.get("subject", "")).strip()[:100]
        except (ValueError, TypeError, AttributeError):
            body = subject = ""
        if len(body) < 3 or (not tid and len(subject) < 3):
            return web.json_response({"ok": False, "message": tr("Mavzu va xabarni to‘liq yozing.")})
        bot, tg_id = request.app[BOT], user.telegram_id
        if not tid:
            open_now = await CommunityService.list_tickets(session, user_id=user.id, status="open")
            if len(open_now) >= 5:
                return web.json_response({"ok": False, "message": tr("Ochiq murojaatlar juda ko‘p. Avvalgilariga javob kuting.")})
            ticket = await CommunityService.create_ticket(session, user.id, subject, body, tg_id)
            is_new = True
        else:
            ticket = await CommunityService.reply_ticket(session, tid, "user", tg_id, body)
            if ticket is None or ticket.user_id != user.id:
                await session.rollback()
                return web.json_response({"ok": False, "message": tr("Murojaat topilmadi.")})
            is_new = False
        await _notify_admins_support_msg(bot, session, ticket.id, ticket.subject, user, tg_id, body, None, None, is_new=is_new)
        await session.commit()
        return web.json_response({"ok": True, "id": ticket.id})


async def top(request: web.Request) -> web.Response:
    """Reyting: scope=global|power|coins|xp|quiz|games|trades|auction|refs|rare|mythic|divine, period=all|weekly|monthly."""
    scope = request.query.get("scope", "global")
    period = request.query.get("period", "all")
    if period not in ("all", "weekly", "monthly"):
        period = "all"
    async with get_session() as session:
        user = await _current_user(request, session)
        sync_runtime_ranks(await GameplayService.get_rank_definitions(session))
        token = request.app[TOKEN]
        if scope == "global":
            pairs = [(e.user, e.score) for e in await RankingService.get_global_top(session, limit=20)]
            mine, _group = await RankingService.get_user_ranks(session, user.id)
        elif scope == "groups":
            entries = await RankingService.get_groups_top(session, limit=20)
            return web.json_response({"mine": 0, "top": [
                {"rank": e.rank, "uid": 0, "avatar": "", "name": e.group.title or "Guruh", "score": int(e.score), "me": False}
                for e in entries]})
        elif scope == "power":
            pairs, mine = await CardLevelService.top_power(session, limit=20), 0
        elif scope in _EXTENDED:
            pairs, mine = await RankingService.get_extended_top(session, scope, period=period, limit=20), 0
        else:
            raise web.HTTPBadRequest(text="Noma'lum reyting.")
        return web.json_response({"mine": mine, "top": [
            {"rank": i, "uid": u.id, "avatar": _avatar(u.telegram_id, token), "name": u.first_name,
             "score": int(value), "me": u.id == user.id} for i, (u, value) in enumerate(pairs, 1)]})


@web.middleware
async def guard(request: web.Request, handler) -> web.StreamResponse:
    """Botdagi antiflood o'rnini bosadi: tanga va kartaga tegadigan so'rovlar uchun."""
    if request.method == "POST":
        path = request.path
        if path.startswith("/api/admin/upload") or path == "/api/admin/cards/batch":
            return await handler(request)
        tg = verify_init_data(request.headers.get("X-Init-Data", ""), request.app[TOKEN])
        if tg:
            if path.startswith("/api/admin/"):
                if too_fast(f"adm:{tg['id']}", time.monotonic(), gap=0.05):
                    return web.json_response({"ok": False, "message": "Juda tez."}, status=429)
            elif too_fast(str(tg["id"]), time.monotonic()):
                return web.json_response({"ok": False, "message": "Juda tez. Bir soniya kuting."})
    return await handler(request)


async def index(_: web.Request) -> web.FileResponse:
    return web.FileResponse(INDEX)


async def health(_: web.Request) -> web.Response:
    return web.json_response({"ok": True})


async def _can_sell_to_bot(session) -> bool:
    cfg = await SettingsService.get_bot_store_config(session)
    return bool(cfg.get("enabled", True) and cfg.get("sell_enabled", True))


async def card_detail(request: web.Request) -> web.Response:
    """Karta haqida to'liq ma'lumot: barcha egalar, eng yuqori daraja, tavsif, alias."""
    cid = int(request.match_info["card_id"])
    async with get_session() as session:
        user = await _current_user(request, session)
        card = await session.get(Card, cid)
        if card is None or card.is_deleted:
            raise web.HTTPNotFound(text=tr("Karta topilmadi."))
        token = request.app[TOKEN]
        cfg = await CardLevelService.get_config(session)
        hidden = await AdminService.get_excluded_admin_user_ids(session)
        conds = [UserCard.card_id == cid, UserCard.card_state == "OWNED", User.is_banned.is_(False)]
        if hidden:
            conds.append(User.id.not_in(hidden))
        rows = (await session.execute(
            select(UserCard.id, UserCard.level, UserCard.is_locked, User)
            .join(User, User.id == UserCard.user_id)
            .where(*conds)
            .order_by(UserCard.level.desc(), UserCard.id.asc())
        )).all()
        max_lvl = max((int(lv or 1) for _uc, lv, _lk, _u in rows), default=0)
        top_owners = [
            f"@{u.username}" if u.username else u.first_name
            for _uc, lv, _lk, u in rows
            if int(lv or 1) == max_lvl and max_lvl > 0
        ][:12]
        my_uc = next(((uc, lv) for uc, lv, _lk, u in rows if u.id == user.id), None)
        if my_uc is None:
            mine_row = (await session.execute(
                select(UserCard.id, UserCard.level).where(UserCard.card_id == cid, UserCard.user_id == user.id, UserCard.card_state == "OWNED")
            )).first()
            if mine_row:
                my_uc = (mine_row[0], mine_row[1])
        display_lv = max_lvl if max_lvl > 0 else (int(my_uc[1] or 1) if my_uc else 1)
        data = _details(card, display_lv, cfg)
        return web.json_response({
            **_card(card, token, **data),
            "media": card.media_type or "anime",
            "desc": card.description or "",
            "aliases": card.aliases or "",
            "dropped": int(card.dropped_count or 0),
            "limit": int(card.drop_limit or 0),
            "is_event": bool(card.is_event_card),
            "owned": my_uc is not None,
            "my_uc": my_uc[0] if my_uc else None,
            "my_level": int(my_uc[1] or 1) if my_uc else 0,
            "owner_count": len(rows),
            "top_level": max_lvl,
            "top_owners": top_owners,
            "owners": [
                {
                    "uc": uc, "uid": u.id, "level": int(lv or 1), "locked": bool(lk),
                    "name": u.first_name, "username": u.username or "",
                    "avatar": _avatar(u.telegram_id, token),
                    "me": u.id == user.id,
                }
                for uc, lv, lk, u in rows[:60]
            ],
        })


async def battle_info(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        cfg = await BattleService.get_config(session)
        state = BattleService.state(user)
        cards = await BattleService.user_cards(session, user.id)
        token = request.app[TOKEN]
        # Top fighters by rating stored in User.stats["battle"]["rating"]
        candidates = (await session.execute(
            select(User).where(User.is_banned.is_(False), User.stats.is_not(None)).limit(300)
        )).scalars().all()
        ranked = []
        for u in candidates:
            st = u.stats if isinstance(u.stats, dict) else {}
            bs = st.get("battle") or {}
            rt = int(bs.get("rating") or 0)
            ws = int(bs.get("wins") or 0)
            if rt > 0 or ws > 0:
                ranked.append((rt, ws, u))
        ranked.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return web.json_response({
            "enabled": bool(cfg.get("enabled", True)),
            "daily_limit": int(cfg.get("daily_limit", 5)),
            "used": int(state.get("fights", 0)),
            "left": max(0, int(cfg.get("daily_limit", 5)) - int(state.get("fights", 0))),
            "rating": int(state.get("rating", 0)),
            "wins": int(state.get("wins", 0)),
            "losses": int(state.get("losses", 0)),
            "week_wins": int(state.get("week_wins", 0)),
            "win_coins": int(cfg.get("win_coins", 150)),
            "cards": [
                _card(c, token, uc=uc.id, level=int(uc.level or 1), power=int(pwr))
                for uc, c, pwr in cards[:60]
            ],
            "top": [
                {"rank": i, "uid": u.id, "name": u.first_name, "rating": rt, "wins": ws, "me": u.id == user.id}
                for i, (rt, ws, u) in enumerate(ranked[:15], 1)
            ],
        })


async def battle_fight(request: web.Request) -> web.Response:
    try:
        body = await request.json()
        uc_ids = [int(x) for x in (body.get("cards") or [])]
    except Exception:
        return web.json_response({"ok": False, "message": tr("3 ta karta tanlang.")})
    async with get_session() as session:
        user = await _current_user(request, session)
        async with _user_game_lock(user.id):
            res = await BattleService.fight(session, user, uc_ids)
            if res.get("ok"):
                await session.commit()
            else:
                await session.rollback()
    if not res.get("ok"):
        return web.json_response({"ok": False, "message": tr(str(res.get("error") or "Jang amalga oshmadi."))})
    return web.json_response({
        "ok": True,
        "won": bool(res.get("won")),
        "my_wins": int(res.get("wa", 0)),
        "opp_wins": int(res.get("wb", 0)),
        "coins": int(res.get("reward", 0)),
        "new_rating": int(res.get("rating", 0)),
        "fights_left": int(res.get("fights_left", 0)),
        "opponent": str(res.get("opp_name") or "Raqib"),
        "rounds": [
            {
                "mine": str(r.get("a") or ""),
                "opp": str(r.get("b") or ""),
                "my_pwr": int(r.get("pa", 0)),
                "opp_pwr": int(r.get("pb", 0)),
                "chance": int(r.get("chance", 50)),
                "win": bool(r.get("a_wins")),
            }
            for r in (res.get("rounds") or [])
        ],
    })


async def puzzles_list(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        token = request.app[TOKEN]
        open_p = await PuzzleService.list_open(session)
        out = []
        for p in open_p:
            card = await session.get(Card, p.card_id)
            if card is None or card.is_deleted:
                continue
            up = await PuzzleService.get_or_start(session, p, user)
            states = await PuzzleService.states(session, p, up, user)
            out.append({
                "id": p.id,
                "card": _card(card, token),
                "pieces": int(p.pieces),
                "difficulty": p.difficulty or "medium",
                "completed": bool(up.completed),
                "claimed_count": sum(1 for s in states if s.claimed),
                "ends": ensure_utc(p.ends_at).isoformat() if p.ends_at else "",
                "states": [
                    {
                        "idx": s.idx,
                        "label": tr(s.text),
                        "current": int(s.cur),
                        "target": int(s.target),
                        "claimed": bool(s.claimed),
                        "ready": bool(s.done and not s.claimed),
                    }
                    for s in states
                ],
            })
        await session.commit()
    return web.json_response({"puzzles": out})


async def puzzle_claim(request: web.Request) -> web.Response:
    pid, idx = int(request.match_info["pid"]), int(request.match_info["idx"])
    async with get_session() as session:
        user = await _current_user(request, session)
        p = await session.get(CardPuzzle, pid)
        if p is None:
            return web.json_response({"ok": False, "message": tr("Puzzle topilmadi.")})
        async with _user_game_lock(user.id):
            out = await PuzzleService.claim_piece(session, p, user, idx)
            if out.ok:
                await session.commit()
            else:
                await session.rollback()
    return web.json_response({
        "ok": bool(out.ok),
        "message": tr(out.message),
        "completed": bool(out.completed),
    })


async def bonus_channels(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        chs = await BonusSubService.available(session, request.app[BOT], user.telegram_id)
        return web.json_response({
            "channels": [
                {
                    "id": c.id,
                    "title": c.title,
                    "reward": int(c.bonus_coins or 0),
                    "url": channel_url(c) or "",
                }
                for c in chs
            ]
        })


async def bonus_claim(request: web.Request) -> web.Response:
    cid = int(request.match_info["cid"])
    async with get_session() as session:
        user = await _current_user(request, session)
        async with _user_game_lock(user.id):
            ok, msg, coins = await BonusSubService.claim(session, request.app[BOT], user, cid)
            if ok:
                await session.commit()
            else:
                await session.rollback()
    return web.json_response({"ok": bool(ok), "message": tr(msg), "coins": int(coins or 0)})


async def games_status(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        cfg = await GameplayService.get_game_config(session)
        return web.json_response({
            "dice_on": bool(cfg.get("dice_enabled", True)),
            "slots_on": bool(cfg.get("slots_enabled", True)),
            "wheel_on": bool(cfg.get("wheel_enabled", True)),
            "wheel_cost": int(cfg.get("wheel_ticket_cost", 100)),
            "slots_min": int(cfg.get("slots_min_bet", 10)),
            "slots_max": int(cfg.get("slots_max_bet", 500)),
            "flip_on": bool(cfg.get("coinflip_enabled", True)),
            "flip_min": int(cfg.get("coinflip_min_bet", 10)),
            "flip_max": int(cfg.get("coinflip_max_bet", 500)),
            "lucky_on": bool(cfg.get("lucky_enabled", True)),
            "coins": int(user.coins or 0),
        })


async def game_dice(request: web.Request) -> web.Response:
    try:
        body = await request.json()
        guess = int(body["guess"]) if body.get("guess") else None
    except Exception:
        guess = None
    async with get_session() as session:
        uid = (await _current_user(request, session)).id
        async with _user_game_lock(uid):
            roll = secrets.randbelow(6) + 1
            ok, msg, actual, reward = await GameplayService.play_dice_game(session, uid, dice_value=roll, guessed_number=guess)
            if ok:
                await session.commit()
            else:
                await session.rollback()
    return web.json_response({
        "ok": bool(ok), "roll": int(actual or roll), "reward": int(reward or 0),
        "message": tr(re.sub(r"<[^>]+>", "", str(msg))),
    })


async def game_slots(request: web.Request) -> web.Response:
    try:
        bet = int((await request.json()).get("bet") or 50)
    except Exception:
        return web.json_response({"ok": False, "message": tr("Garovni butun son bilan yozing.")})
    async with get_session() as session:
        uid = (await _current_user(request, session)).id
        async with _user_game_lock(uid):
            # Telegram slot value 1..64; 64 = 777
            dice_val = secrets.randbelow(64) + 1
            ok, msg, payout, net = await GameplayService.play_slots_game(session, uid, dice_value=dice_val, bet=bet)
            if ok:
                await session.commit()
            else:
                await session.rollback()
    return web.json_response({
        "ok": bool(ok), "value": dice_val, "payout": int(payout or 0), "net": int(net or 0),
        "message": tr(re.sub(r"<[^>]+>", "", str(msg))),
    })


async def game_wheel(request: web.Request) -> web.Response:
    async with get_session() as session:
        uid = (await _current_user(request, session)).id
        async with _user_game_lock(uid):
            ok, msg, payout = await GameplayService.play_wheel_game(session, uid)
            if ok:
                await session.commit()
            else:
                await session.rollback()
    return web.json_response({
        "ok": bool(ok), "payout": int(payout or 0),
        "message": tr(re.sub(r"<[^>]+>", "", str(msg))),
    })


async def stars_list(request: web.Request) -> web.Response:
    async with get_session() as session:
        await _current_user(request, session)
        packages = await SettingsService.get_stars_packages(session)
        return web.json_response({
            "enabled": bool(get_settings().enable_telegram_stars),
            "packages": [
                {
                    "id": str(p.get("id") or i),
                    "stars": int(p.get("stars", 0)),
                    "coins": int(p.get("coins", 0)),
                    "label": str(p.get("label") or f"{int(p.get('coins', 0)):,} coins"),
                }
                for i, p in enumerate(packages, 1)
            ],
        })


async def stars_buy(request: web.Request) -> web.Response:
    if not get_settings().enable_telegram_stars:
        return web.json_response({"ok": False, "message": tr("Telegram Stars vaqtincha o‘chirilgan.")})
    pkg_id = str(request.match_info["pkg_id"])
    async with get_session() as session:
        user = await _current_user(request, session)
        created = await PaymentService.create_star_order(
            session=session, user_id=user.id, telegram_user_id=user.telegram_id, package_id=pkg_id,
        )
        if created is None:
            await session.rollback()
            return web.json_response({"ok": False, "message": tr("Paket topilmadi.")})
        order, payload, label = created
        await session.commit()
    link = await request.app[BOT].create_invoice_link(
        title=f"{int(order.coins_amount):,} Anime Coins",
        description=f"Anime Card Collection hisobingizga {int(order.coins_amount):,} coins qo‘shiladi.",
        payload=payload,
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label=label, amount=order.stars_amount)],
    )
    return web.json_response({"ok": True, "url": link})


async def season_info(request: web.Request) -> web.Response:
    async with get_session() as session:
        user = await _current_user(request, session)
        season = await GameplayService.get_active_season(session)
        if season is None:
            return web.json_response({"active": False})
        board = await GameplayService.get_season_leaderboard(session, season.id, limit=20)
        token = request.app[TOKEN]
        mine_pts = 0
        for prog, u in board:
            if u.id == user.id:
                mine_pts = int(prog.points or 0)
        return web.json_response({
            "active": True,
            "name": season.name,
            "ends": ensure_utc(season.ends_at).isoformat() if season.ends_at else "",
            "my_points": mine_pts,
            "top": [
                {"rank": i, "uid": u.id, "name": u.first_name, "points": int(p.points or 0),
                 "avatar": _avatar(u.telegram_id, token), "me": u.id == user.id}
                for i, (p, u) in enumerate(board, 1)
            ],
        })


async def me(request: web.Request) -> web.Response:
    try:
        offset = max(0, int(request.query.get("offset", 0)))
    except ValueError:
        offset = 0
    query = request.query.get("q", "").strip()[:64]
    rarity = request.query.get("rank", "").strip()[:64]
    tg = verify_init_data(request.headers.get("X-Init-Data", ""), request.app[TOKEN]) or {}
    async with get_session() as session:
        user = await _current_user(request, session)
        await UserService.recompute_card_counts(session, user.id)  # «Kartalar» soni haqiqiy kartalardan
        await session.commit()
        is_adm = await _is_webapp_admin(session, tg)
        card_filters = [UserCard.user_id == user.id, UserCard.card_state == "OWNED"]
        if query:
            card_filters.append(or_(
                Card.character_name.icontains(query, autoescape=True),
                Card.anime_name.icontains(query, autoescape=True),
                Card.card_code.icontains(query, autoescape=True),
            ))
        if rarity:
            card_filters.append(func.lower(Card.rarity) == rarity.lower())
        rows = (
            await session.execute(
                # bitta odamda har kartadan bitta nusxa bo'ladi (uq_user_cards_user_card)
                select(Card, UserCard.id, UserCard.level, UserCard.is_locked, UserCard.is_favorite, UserCard.is_showcased)
                .join(UserCard, UserCard.card_id == Card.id)
                .where(*card_filters)
                .order_by(Card.base_value.desc(), Card.id)
                .offset(offset)
                .limit(PAGE + 1)
            )
        ).all()
        cfg = await CardLevelService.get_config(session)
        def mine(card, uc_id, level, locked, fav, show):
            data = _details(card, level, cfg)
            data.update(fav=bool(fav), show=bool(show))
            if not locked:
                data["uc"] = uc_id
            if data["level"] < data["max"]:
                data.update(up=uc_id, cost=CardLevelService.upgrade_cost(data["value"], data["level"], cfg))
            return _card(card, request.app[TOKEN], **data)

        vip_active = bool(user.vip_until and ensure_utc(user.vip_until) > datetime.now(timezone.utc))
        packs_on, _used, limit = await PackService.get_daily_pack_status(session, user.id)
        chest_on, _used, chest_limit = await ExtraGamesService.status(session, user.id, "chest")
        gcfg = await GameplayService.get_game_config(session)
        bcfg = await BattleService.get_config(session)
        puzzles = await PuzzleService.list_open(session)
        season = await GameplayService.get_active_season(session)
        bonus_chs = await BonusSubService.available(session, request.app[BOT], user.telegram_id)
        return web.json_response({
            "is_admin": bool(is_adm),
            "battle_on": bool(bcfg.get("enabled", True)),
            "puzzle_count": len(puzzles),
            "bonus_count": len(bonus_chs),
            "season_name": season.name if season else "",
            "chest": chest_on and chest_limit > 0,
            "botsell": await _can_sell_to_bot(session),
            "merge": bool(cfg.get("merge_enabled", True)),
            "lucky": bool(gcfg.get("lucky_enabled", True)),
            "flip": bool(gcfg.get("coinflip_enabled", True)),
            "dice": bool(gcfg.get("dice_enabled", True)),
            "slots": bool(gcfg.get("slots_enabled", True)),
            "wheel": bool(gcfg.get("wheel_enabled", True)),
            "stars_on": bool(get_settings().enable_telegram_stars),
            "packs": packs_on and limit > 0,
            "rank": (await RankingService.get_user_ranks(session, user.id))[0],
            "user": {"tier": await _tier(session, user), "avatar": _avatar(user.telegram_id, request.app[TOKEN]), "lang": user.language, "name": user.first_name, "coins": user.coins, "level": user.level,
                     "streak": user.daily_streak, "cards": user.total_cards, "vip": vip_active,
                     "xp": int(user.xp or 0), "unique": user.unique_cards, "username": user.username or "",
                     "locked": int(user.locked_coins or 0), "rating": int(BattleService.state(user).get("rating", 0))},
            "cards": [mine(*row) for row in rows[:PAGE]],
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
            "message": tr(result.message),
            "coins": result.coins_awarded,
            "cards": [_card(c, token) for c in (result.card_awarded, result.streak_card) if c],
        })


async def upload_file(request: web.Request) -> web.StreamResponse:
    """Admin Express Card Studio uchun yuklangan rasm ko'rinishini imzo bilan qaytaradi."""
    fname = request.match_info["fname"]
    if request.query.get("s") != sign_upload(fname, request.app[TOKEN]):
        raise web.HTTPForbidden()
    if "/" in fname or "\\" in fname or ".." in fname:
        raise web.HTTPForbidden()
    base = UPLOAD_DIR.resolve()
    target = (base / fname).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        raise web.HTTPForbidden()
    if not target.is_file():
        raise web.HTTPNotFound()
    ext = target.suffix.lower().lstrip(".")
    return web.Response(
        body=target.read_bytes(),
        content_type=content_type_for_ext(ext),
        headers={"Cache-Control": "private, max-age=86400"},
    )


async def image(request: web.Request) -> web.StreamResponse:
    card_id = int(request.match_info["card_id"])
    if request.query.get("s") != sign(card_id, request.app[TOKEN]):
        raise web.HTTPForbidden()
    async with get_session() as session:
        card = await session.get(Card, card_id)
    if card is None:
        raise web.HTTPNotFound()
    sources = list(dict.fromkeys(filter(None, (card.image, card.image_file_id))))
    for source in sources:
        if source.startswith("local:"):
            fname = source[6:].strip()
            if "/" in fname or "\\" in fname or ".." in fname:
                continue
            target = (UPLOAD_DIR / fname).resolve()
            try:
                target.relative_to(UPLOAD_DIR.resolve())
            except ValueError:
                continue
            if not target.is_file():
                continue
            ext = target.suffix.lower().lstrip(".")
            return web.Response(
                body=target.read_bytes(),
                content_type=content_type_for_ext(ext),
                headers={"Cache-Control": "private, max-age=86400"},
            )
        if source.startswith(("https://", "http://")):
            raise web.HTTPFound(source)
        body = _IMAGES.get(source)
        if body is not None:
            return web.Response(
                body=body,
                content_type="image/jpeg",
                headers={"Cache-Control": "private, max-age=86400"},
            )
        try:
            body = (await request.app[BOT].download(source)).read()
        except Exception:
            logger.warning("Karta #%s rasm manbasi yuklanmadi", card_id, exc_info=True)
            continue
        if len(_IMAGES) >= _IMAGES_MAX:
            _IMAGES.pop(next(iter(_IMAGES)))  # eng eskisini chiqaramiz
        _IMAGES[source] = body
        return web.Response(
            body=body,
            content_type="image/jpeg",
            headers={"Cache-Control": "private, max-age=86400"},
        )
    raise web.HTTPNotFound()


async def start_webapp(bot: Bot, token: str) -> Optional[web.AppRunner]:
    """Server doim yonadi (Railway /health tekshiradi); menyu tugmasi faqat https manzil bo'lsa qo'yiladi."""
    url = os.getenv("WEBAPP_URL", "").strip().rstrip("/")
    if not url:
        railway_domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip()
        if railway_domain:
            url = f"https://{railway_domain}"
    app = web.Application(middlewares=[guard], client_max_size=45 * 1024 * 1024)
    app[BOT], app[TOKEN] = bot, token
    app.add_routes([
        web.get("/", index),
        web.static("/static", STATIC, follow_symlinks=False),
        web.get("/health", health),
        web.get("/api/me", me),
        web.post("/api/daily", daily),
        web.get("/api/market", market),
        web.get("/api/top", top),
        web.get("/api/support", support),
        web.post("/api/support", support),
        web.get(r"/api/support/{tid:\d+}", support),
        web.post(r"/api/support/{tid:\d+}", support),
        web.get("/api/store", store),
        web.post(r"/api/store/{listing_id:\d+}", store_buy),
        web.get("/api/income", income),
        web.post("/api/income", income),
        web.get("/api/achievements", achievements),
        web.get("/api/events", events),
        web.post(r"/api/event/{event_id:\d+}/{how:coins|stars}", event_buy),
        web.post("/api/lang", set_lang),
        web.get("/api/vip", vip),
        web.post(r"/api/vip/{tier}/{how:coins|stars}", vip_buy),
        web.get("/api/wishlist", wishlist),
        web.get("/api/referral", referral),
        web.post(r"/api/mark/{kind:fav|show}/{uc_id:\d+}", mark),
        web.get(r"/api/player/{uid:\d+}", player),
        web.post(r"/api/coins/{uid:\d+}", send_coins),
        web.get(r"/api/card/{card_id:\d+}", card_detail),
        web.get(r"/api/owners/{card_id:\d+}", owners),
        web.post(r"/api/offer/{uc_id:\d+}", send_offer),
        web.get("/api/offers", offers),
        web.post(r"/api/offers/{offer_id:\d+}/{action:accept|reject}", answer_offer),
        web.get("/api/find", find),
        web.get(r"/avatar/{tg_id:-?\d+}", avatar),
        web.get("/api/merge", merge),
        web.post(r"/api/merge/{order:\d+}", merge),
        web.post(r"/api/gift/{uc_id:\d+}", gift),
        web.get("/api/quests", quests),
        web.post(r"/api/quests/{kind:d|w|main}", claim_quests),
        web.get(r"/api/botsell/{uc_id:\d+}", bot_sell),
        web.post(r"/api/botsell/{uc_id:\d+}", bot_sell),
        web.post(r"/api/upgrade/{uc_id:\d+}", upgrade),
        web.post("/api/lucky", lucky),
        web.post("/api/flip", flip),
        web.get("/api/games/status", games_status),
        web.post("/api/games/dice", game_dice),
        web.post("/api/games/slots", game_slots),
        web.post("/api/games/wheel", game_wheel),
        web.get("/api/battle", battle_info),
        web.post("/api/battle/fight", battle_fight),
        web.get("/api/puzzles", puzzles_list),
        web.post(r"/api/puzzles/{pid:\d+}/claim/{idx:\d+}", puzzle_claim),
        web.get("/api/bonus-channels", bonus_channels),
        web.post(r"/api/bonus-channels/{cid:\d+}/claim", bonus_claim),
        web.get("/api/stars", stars_list),
        web.post(r"/api/stars/buy/{pkg_id}", stars_buy),
        web.get("/api/season", season_info),
        web.get("/api/notifications", notifications),
        web.get("/api/albums", albums),
        web.get("/api/packs", packs),
        web.post(r"/api/pack/{tier:\w+}", open_pack),
        web.post(r"/api/wish/{card_id:\d+}", wish),
        web.get("/api/chest", chest),
        web.post("/api/chest", chest),
        web.get("/api/auctions", auctions),
        web.post(r"/api/bid/{auction_id:\d+}", bid),
        web.post(r"/api/cancel/{listing_id:\d+}", cancel),
        web.post(r"/api/sell/{uc_id:\d+}", sell),
        web.post(r"/api/buy/{listing_id:\d+}", buy),
        web.get(r"/upload/{fname}", upload_file),
        web.get(r"/img/{card_id:\d+}", image),
    ])
    register_admin_routes(app, bot, token)
    runner = web.AppRunner(app)
    try:
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "8080"))).start()
    except Exception:
        logger.exception("Web ilova ishga tushmadi")
        await runner.cleanup()
        return None
    if url.startswith("https://"):
        try:
            await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="AniCollect", web_app=WebAppInfo(url=url)))
        except Exception:  # tugma qo'yilmasa ham server ishlayveradi
            logger.warning("Menyu tugmasi qo'yilmadi", exc_info=True)
    return runner
