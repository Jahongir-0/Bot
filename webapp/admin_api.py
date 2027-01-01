"""Telegram Mini App uchun to'liq Admin Panel API (RBAC himoyalangan, bot bilan bitta baza)."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
from datetime import timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from aiohttp import web
from sqlalchemy import and_, case, func, or_, select

from admin.permissions import perm_ok
from config.settings import get_settings
from database.session import get_session
from models.admin import AdminAction, AdminProfile
from models.base import ensure_utc, utcnow
from models.card import Card
from models.event_category import EventCategory
from models.group import Group
from models.limited_event import LimitedEvent
from models.market import CardListing
from models.transaction import CoinTransaction
from models.user import User
from models.user_card import UserCard
from models.v2_features import Auction, BotStoreListing, SupportTicket
from models.v2_features import AdminRole
from services.admin_service import AdminService
from services.auction_wishlist_service import AuctionWishlistService
from services.battle_service import BattleService
from services.bot_store_service import BotStoreService
from services.card_channel_service import mark_dirty
from services.card_image_service import persist_local_images
from services.card_level_service import CardLevelService
from services.card_service import CardService, normalize_name
from services.coin_gift_service import CoinGiftService
from services.community_service import CommunityService
from services.drop_delivery import deliver_drop
from services.event_service import EventService
from services.gameplay_service import GameplayService
from services.passive_income_service import PassiveIncomeService
from services.ranking_service import RankingService
from services.search_service import SearchService
from services.settings_service import SettingsService
from services.welcome_bonus_service import WelcomeBonusService
from utils.actor import reset_current_admin, set_current_admin
from utils.background import spawn
from utils.constants import MEDIA_TYPES, RankingMode, get_rarity_meta, is_rankless, sync_runtime_ranks
from webapp.auth import detect_image_ext, safe_http_url, sign, sign_upload, verify_init_data

logger = logging.getLogger(__name__)

UPLOAD_DIR = (Path(__file__).resolve().parent / "uploads").resolve()
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
MAX_UPLOAD_BYTES = 8 * 1024 * 1024
BOT_KEY = web.AppKey("admin_bot", Any)
TOKEN_KEY = web.AppKey("admin_token", str)


# ---------------------------------------------------------------------------
# Auth & helpers
# ---------------------------------------------------------------------------

def _is_super_tg(tg: dict) -> bool:
    settings = get_settings()
    uid = int(tg.get("id") or 0)
    uname = str(tg.get("username") or "").strip().lower()
    if uid in settings.admin_ids:
        return True
    if uname and uname in settings.admin_usernames:
        return True
    return False


async def _require_admin(
    request: web.Request,
    session,
    perm: Optional[str] = None,
) -> Tuple[dict, bool, Optional[Set[str]]]:
    """Verify Telegram initData HMAC & admin RBAC permission on the server."""
    token = request.app[TOKEN_KEY]
    tg = verify_init_data(request.headers.get("X-Init-Data", ""), token)
    if not tg:
        raise web.HTTPUnauthorized(text="Ilovani Telegram ichidan qayta oching.")
    uid = int(tg.get("id") or 0)
    uname = tg.get("username")
    is_super = _is_super_tg(tg)
    if is_super:
        set_current_admin(int(tg["id"]))
        return tg, True, None
    is_adm, perms = await CommunityService.get_admin_permissions(session, uid, uname)
    if not is_adm:
        raise web.HTTPForbidden(text="Bu bo‘lim faqat adminlar uchun.")
    perm_set = set(perms or [])
    if perm and not perm_ok(perm_set, perm, is_super=False):
        raise web.HTTPForbidden(text="Sizda bu amal uchun ruxsat yo‘q.")
    set_current_admin(int(tg["id"]))  # qo'shgan/tahrirlagan admin kartaga yoziladi
    return tg, False, perm_set


async def _require_any_admin_permission(
    request: web.Request,
    session,
    permissions: Tuple[str, ...],
) -> Tuple[dict, bool, Optional[Set[str]]]:
    """Berilgan bo‘lim/amal ruxsatlaridan kamida bittasini talab qiladi."""
    tg, is_super, perm_set = await _require_admin(request, session)
    if is_super:
        return tg, True, perm_set
    allowed = perm_set or set()
    if not any(perm_ok(allowed, permission) for permission in permissions):
        raise web.HTTPForbidden(text="Sizda bu bo‘lim uchun ruxsat yo‘q.")
    return tg, False, allowed


def _save_upload_bytes(raw: bytes) -> str:
    if not raw:
        raise ValueError("Bo‘sh fayl yuborildi.")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise ValueError("Rasm hajmi 8 MB dan oshmasligi kerak.")
    ext = detect_image_ext(raw)
    if not ext:
        raise ValueError("Faqat JPG, PNG, WEBP yoki GIF rasm qabul qilinadi.")
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(raw).hexdigest()
    name = f"{digest}{ext}"
    dest = (UPLOAD_DIR / name).resolve()
    if not str(dest).startswith(str(UPLOAD_DIR) + os.sep):
        raise ValueError("Fayl manzili noto‘g‘ri.")
    if not dest.exists():
        dest.write_bytes(raw)
    return f"local:{name}"


def _upload_preview(ref: str, token: str) -> str:
    if ref.startswith("local:"):
        fname = ref[6:].strip()
        return f"/upload/{fname}?s={sign_upload(fname, token)}"
    return ref


def _cleanup_local_upload_file(ref: Optional[str]) -> bool:
    """Delete an orphan local upload; never touch remote or unsafe paths."""
    if not ref or not ref.startswith("local:"):
        return False
    fname = ref[6:].strip()
    if not fname or "/" in fname or "\\" in fname or ".." in fname:
        return False
    base = UPLOAD_DIR.resolve()
    target = (base / fname).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return False
    try:
        target.unlink(missing_ok=True)
        return True
    except OSError:
        logger.warning("Could not delete orphan upload: %s", target)
        return False


async def _cleanup_unused_local_upload(session, ref: Optional[str]) -> bool:
    if not ref or not ref.startswith("local:"):
        return False
    referenced = (
        await session.execute(
            select(Card.id)
            .where(or_(Card.image == ref, Card.image_file_id == ref))
            .limit(1)
        )
    ).scalar_one_or_none()
    if referenced is not None:
        return False
    return _cleanup_local_upload_file(ref)


def _parse_filename_guess(filename: str, rank_names: List[str]) -> Dict[str, str]:
    """Smart filename parser: 'Gojo_Satoru_-_Jujutsu_Kaisen_Epic.png' -> name, anime, rank."""
    stem = Path(filename).stem
    stem = re.sub(r"^\d+[\s._-]+", "", stem).strip()
    rank_guess = ""
    lower_ranks = sorted(((r.lower(), r) for r in rank_names), key=lambda x: -len(x[0]))
    tokens = re.split(r"[\s._-]+", stem)
    # Check trailing rank token
    if tokens:
        last_low = tokens[-1].lower()
        for rl, rorig in lower_ranks:
            if last_low == rl:
                rank_guess = rorig
                stem = re.sub(rf"[\s._-]+{re.escape(tokens[-1])}$", "", stem, flags=re.I).strip()
                break
    # Split character - anime
    parts = [p.strip() for p in re.split(r"\s*[-—–|]\s*|__", stem, maxsplit=1) if p.strip()]
    def _clean(s: str) -> str:
        s = re.sub(r"[_]+", " ", s)
        s = re.sub(r"\s+", " ", s).strip()
        return s[:128]
    if len(parts) >= 2:
        return {"name": _clean(parts[0]).title(), "anime": _clean(parts[1]).title(), "rank": rank_guess}
    return {"name": _clean(stem).title(), "anime": "", "rank": rank_guess}


def _pack_card_admin(
    card: Card,
    token: str,
    owners: Optional[List[Tuple[str, int]]] = None,
    lvl_cfg: Optional[dict] = None,
) -> dict:
    md = card.metadata_json if isinstance(card.metadata_json, dict) else {}
    owners = owners or []
    top_lv = max((int(lv or 1) for _n, lv in owners), default=0)
    top_owners = [n for n, lv in owners if int(lv or 1) == top_lv][:5] if top_lv else []
    return {
        "id": card.id,
        "code": card.card_code,
        "name": card.character_name,
        "anime": card.anime_name,
        "media_type": card.media_type or "Anime",
        "rarity": card.rarity,
        "base_value": int(card.base_value or 0),
        "drop_weight": int(card.drop_weight or 0),
        "drop_limit": int(card.drop_limit or 0),
        "dropped_count": int(card.dropped_count or 0),
        "preset_level": int(getattr(card, "preset_level", 1) or 1),
        "is_available": bool(card.is_available),
        "is_deleted": bool(card.is_deleted),
        "is_event_card": bool(card.is_event_card),
        "event_category_id": card.event_category_id,
        "card_state": card.card_state or "AVAILABLE",
        "aliases": list(card.aliases or []),
        "i18n": card.i18n if isinstance(card.i18n, dict) else {},
        "description": str(md.get("description") or ""),
        "image_ref": card.image or "",
        "has_tg_file": bool(card.image_file_id),
        "img": f"/img/{card.id}?s={sign(card.id, token)}",
        "owners_count": len(owners),
        "top_level": top_lv,
        "top_owners": top_owners,
        "power": CardLevelService.power(card, top_lv or int(getattr(card, "preset_level", 1) or 1), lvl_cfg) if lvl_cfg else 0,
        "power_level": top_lv or int(getattr(card, "preset_level", 1) or 1),
        "power_base": CardLevelService.power(card, 1, lvl_cfg) if lvl_cfg else 0,
        "power_override": (lvl_cfg.get("_power_over") or {}).get(str(card.id)) if lvl_cfg else None,
        "created_at": ensure_utc(card.created_at).isoformat() if card.created_at else "",
    }


def _clean_aliases(raw: Any) -> List[str]:
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, str):
        items = [x for x in re.split(r"[,;\n]+", raw)]
    else:
        return []
    out: List[str] = []
    seen: Set[str] = set()
    for it in items:
        s = re.sub(r"\s+", " ", str(it or "").strip())[:64]
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
    return out[:20]


def _clean_i18n(raw: Any) -> Dict[str, Dict[str, str]]:
    """Normalize optional en/ru translations and keep empty translations out."""
    if not isinstance(raw, dict):
        return {}
    cleaned: Dict[str, Dict[str, str]] = {}
    for lang in ("en", "ru"):
        src = raw.get(lang)
        if not isinstance(src, dict):
            continue
        entry: Dict[str, str] = {}
        for key, limit in (
            ("character_name", 128),
            ("anime_name", 128),
            ("description", 1000),
        ):
            value = re.sub(r"\s+", " ", str(src.get(key) or "").strip())[:limit]
            if value:
                entry[key] = value
        if entry:
            cleaned[lang] = entry
    return cleaned


async def _shared_character_defaults(
    session,
    character_name: str,
    anime_name: str,
    media_type: str = "",
) -> Tuple[str, List[str], str]:
    """Reuse defaults only from the exact media type, media title and character."""
    c_low = normalize_name(character_name).lower()
    a_low = normalize_name(anime_name).lower()
    if not c_low or not a_low:
        return "", [], ""
    conditions = [
        Card.is_deleted.is_(False),
        func.lower(func.trim(Card.anime_name)) == a_low,
        func.lower(func.trim(Card.character_name)) == c_low,
    ]
    if normalize_name(media_type):
        conditions.append(func.lower(func.trim(Card.media_type)) == normalize_name(media_type).lower())
    prev = (
        await session.execute(
            select(Card)
            .where(*conditions)
            .order_by(Card.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if prev is None:
        return "", [], ""
    md = prev.metadata_json if isinstance(prev.metadata_json, dict) else {}
    return str(prev.media_type or "Anime"), list(prev.aliases or []), str(md.get("description") or "")


async def _create_one_card(
    session,
    admin_tg_id: int,
    item: dict,
    ranks: List[dict],
) -> Card:
    name = normalize_name(str(item.get("name") or item.get("character_name") or ""))[:128]
    anime = normalize_name(str(item.get("anime") or item.get("anime_name") or ""))[:128]
    if is_rankless(item.get("media_type")):
        anime = ""  # Futbol/Mashina: media nomi yo'q
    if not name or (not anime and not is_rankless(item.get("media_type"))):
        raise ValueError("Personaj va anime nomi majburiy.")

    img_ref = str(item.get("image_ref") or item.get("image") or "").strip()
    if img_ref.startswith("local:"):
        fname = img_ref[6:].strip()
        dest = (UPLOAD_DIR / fname).resolve()
        if not fname or "/" in fname or "\\" in fname or not str(dest).startswith(str(UPLOAD_DIR) + os.sep) or not dest.is_file():
            raise ValueError("Yuklangan rasm topilmadi.")
    elif img_ref.startswith(("http://", "https://")):
        if not safe_http_url(img_ref):
            raise ValueError("Rasm URL manzili noto‘g‘ri.")
    else:
        raise ValueError("Rasm yuklanmagan yoki URL kiritilmagan.")

    duplicate = (
        await session.execute(
            select(Card.id)
            .where(
                Card.is_deleted.is_(False),
                or_(Card.image == img_ref, Card.image_file_id == img_ref),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if duplicate is not None:
        raise ValueError("Bu rasm bazada allaqachon qo‘shilgan.")

    rank_map = {str(r["name"]).lower(): r for r in ranks}
    raw_rarity = str(item.get("rarity") or item.get("rank") or "").strip()
    matched_rank = rank_map.get(raw_rarity.lower())
    if matched_rank is None:
        meta_fb = get_rarity_meta(raw_rarity or (str(ranks[0]["name"]) if ranks else "Basic"))
        rarity = meta_fb.name
        matched_rank = rank_map.get(rarity.lower()) or (ranks[0] if ranks else {})
    else:
        rarity = str(matched_rank["name"])

    def_val = int(matched_rank.get("base_value", 1000) or 1000)
    def_w = int(matched_rank.get("drop_probability", 25) or 0)
    def_lim = int(matched_rank.get("drop_limit", 1) or 1)

    base_value = item.get("base_value")
    base_value = max(0, int(base_value)) if base_value not in (None, "", 0, "0") else def_val
    drop_weight = item.get("drop_weight")
    drop_weight = max(0, int(drop_weight)) if drop_weight not in (None, "") else def_w
    drop_limit = item.get("drop_limit")
    drop_limit = max(0, int(drop_limit)) if drop_limit not in (None, "") else def_lim
    preset_level = max(1, min(50, int(item.get("preset_level") or 1)))

    requested_media = str(item.get("media_type") or "").strip()
    sh_media, sh_aliases, sh_desc = await _shared_character_defaults(
        session, name, anime, requested_media
    )
    media_type = requested_media or sh_media or "Anime"
    if media_type not in MEDIA_TYPES:
        media_type = "Anime"
    aliases = _clean_aliases(item.get("aliases")) or sh_aliases
    desc_text = str(item.get("description") or "").strip()[:1000] or sh_desc

    md: Dict[str, Any] = {}
    if desc_text:
        md["description"] = desc_text
    if item.get("source"):
        md["source"] = str(item["source"])[:64]
    if item.get("popularity"):
        md["popularity"] = item["popularity"]

    tok = set_current_admin(admin_tg_id)
    try:
        card = await CardService.create_card(
            session=session,
            character_name=name,
            anime_name=anime,
            image=img_ref,
            rarity=rarity,
            base_value=base_value,
            drop_weight=drop_weight,
            drop_limit=max(1, drop_limit) if drop_limit > 0 else 1,
            media_type=media_type,
            aliases=aliases,
            metadata_json=md,
            auto_fill_profile=True,
        )
        card.i18n = _clean_i18n(item.get("i18n"))
        card.preset_level = preset_level
        if drop_limit == 0:
            card.drop_limit = 0
            card.drop_weight = 0
            card.is_available = False
        if item.get("is_available") is False:
            card.is_available = False
        if item.get("event_category_id"):
            try:
                ev_cat_id = int(item["event_category_id"])
                if await session.get(EventCategory, ev_cat_id) is not None:
                    card.event_category_id = ev_cat_id
                    card.is_event_card = True
                    card.card_state = "EVENT"
                    card.drop_limit = 0
                    card.drop_weight = 0
            except (ValueError, TypeError):
                pass
        if item.get("is_event_card") is True:
            card.is_event_card = True
            card.card_state = "EVENT"
            card.drop_limit = 0
            card.drop_weight = 0
        await session.flush()
        # Always merge profile data with sibling variants; explicit fields replace, missing fields inherit.
        await CardService.apply_shared_profile(
            session,
            card,
            description=desc_text if item.get("description") or item.get("sync_shared") is True else None,
            aliases=aliases if item.get("aliases") else None,
            i18n=_clean_i18n(item.get("i18n")) if item.get("i18n") is not None else None,
        )
        return card
    finally:
        reset_current_admin(tok)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

async def admin_me(request: web.Request) -> web.Response:
    async with get_session() as session:
        tg, is_super, perms = await _require_admin(request, session)
        ranks = await GameplayService.get_rank_definitions(session)
        sync_runtime_ranks(ranks)
        cats = (
            await session.execute(select(EventCategory).order_by(EventCategory.id.desc()))
        ).scalars().all()
        bot_name = ""
        try:
            bot_name = (await request.app[BOT_KEY].get_me()).username or ""
        except Exception:
            pass
        return web.json_response({
            "is_admin": True,
            "is_super": is_super,
            "perms": ["*"] if is_super else sorted(perms or []),
            "admin_name": str(tg.get("first_name") or tg.get("username") or "Admin"),
            "bot_username": bot_name,
            "ranks": [
                {
                    "name": str(r["name"]),
                    "emoji": str(r.get("emoji") or "⭐"),
                    "order": int(r.get("order", idx)),
                    "base_value": int(r.get("base_value", 1000) or 1000),
                    "drop_probability": int(r.get("drop_probability", 10) or 0),
                    "drop_limit": int(r.get("drop_limit", 1) or 1),
                    "rank_weight": int(r.get("rank_weight", 1) or 1),
                }
                for idx, r in enumerate(sorted(ranks, key=lambda x: int(x.get("order", 99))), 1)
            ],
            "media_types": MEDIA_TYPES,
            "event_types": [{"id": c.id, "name": c.name, "emoji": getattr(c, "emoji", "🎯")} for c in cats],
        })


async def admin_dashboard(request: web.Request) -> web.Response:
    async with get_session() as session:
        tg, is_super, perms = await _require_admin(request, session)
        now = utcnow()
        day_ago = now - timedelta(hours=24)
        week_ago = now - timedelta(days=7)
        admin_id = int(tg.get("id") or 0)

        profile = (
            await session.execute(select(AdminProfile).where(AdminProfile.telegram_id == admin_id))
        ).scalar_one_or_none()
        role = (
            await session.execute(select(AdminRole).where(AdminRole.telegram_id == admin_id))
        ).scalar_one_or_none()

        personal_stats = (
            await session.execute(
                select(
                    func.count(Card.id),
                    func.coalesce(func.sum(case((Card.created_at >= week_ago, 1), else_=0)), 0),
                    func.coalesce(func.sum(case((Card.is_deleted.is_(False), 1), else_=0)), 0),
                ).where(Card.added_by == admin_id)
            )
        ).one()
        personal_actions = (
            await session.execute(
                select(
                    func.count(AdminAction.id),
                    func.coalesce(func.sum(case((AdminAction.created_at >= day_ago, 1), else_=0)), 0),
                ).where(AdminAction.admin_telegram_id == admin_id)
            )
        ).one()

        maint = await SettingsService.get_value(session, "maintenance", {"enabled": False})
        log_query = select(AdminAction).order_by(AdminAction.id.desc()).limit(8)
        if not is_super:
            log_query = log_query.where(AdminAction.admin_telegram_id == admin_id)
        logs_rows = (await session.execute(log_query)).scalars().all()
        ranks = await GameplayService.get_rank_definitions(session)
        rank_query = (
            select(Card.rarity, func.count(Card.id))
            .where(Card.is_deleted.is_(False))
            .group_by(Card.rarity)
        )
        if not is_super:
            rank_query = rank_query.where(Card.added_by == admin_id)
        by_rank_rows = (
            await session.execute(
                rank_query
            )
        ).all()
        by_rank = {str(r): int(n) for r, n in by_rank_rows}

        personal = {
            "cards_total": int(personal_stats[0] or 0),
            "cards_week": int(personal_stats[1] or 0),
            "cards_active": int(personal_stats[2] or 0),
            "actions_total": int(personal_actions[0] or 0),
            "actions_24h": int(personal_actions[1] or 0),
            "level": int(profile.level or 1) if profile else 1,
            "xp": int(profile.xp or 0) if profile else 0,
            "role": "Bosh admin" if is_super else str(role.role_name if role else "Admin"),
            "permission_count": len(perms or []) if not is_super else 0,
            "permissions": [] if is_super else sorted(perms or []),
            "last_action_at": (
                ensure_utc(profile.last_action_at).isoformat()
                if profile and profile.last_action_at else ""
            ),
        }
        kpis: Dict[str, Any] = {
            "maintenance": bool(isinstance(maint, dict) and maint.get("enabled")),
        }
        if is_super:
            totals = (
                await session.execute(
                    select(
                        func.count(User.id),
                        func.coalesce(func.sum(case((User.last_activity >= day_ago, 1), else_=0)), 0),
                        func.coalesce(func.sum(case((User.is_banned.is_(True), 1), else_=0)), 0),
                        func.coalesce(func.sum(User.coins), 0),
                    )
                )
            ).one()
            card_totals = (
                await session.execute(
                    select(
                        func.coalesce(func.sum(case((Card.is_deleted.is_(False), 1), else_=0)), 0),
                        func.coalesce(func.sum(case((and_(Card.is_deleted.is_(False), Card.dropped_count > 0), 1), else_=0)), 0),
                        func.coalesce(func.sum(case((and_(Card.is_deleted.is_(False), Card.dropped_count == 0, Card.is_available.is_(True)), 1), else_=0)), 0),
                        func.coalesce(func.sum(case((Card.is_deleted.is_(True), 1), else_=0)), 0),
                    )
                )
            ).one()
            ops = (
                await session.execute(
                    select(
                        select(func.count(UserCard.id)).where(UserCard.card_state == "OWNED").scalar_subquery(),
                        select(func.count(Group.id)).scalar_subquery(),
                        select(func.count(CardListing.id)).where(CardListing.status == "active").scalar_subquery(),
                        select(func.count(Auction.id)).where(Auction.status == "active").scalar_subquery(),
                        select(func.count(LimitedEvent.id)).where(LimitedEvent.status == "active").scalar_subquery(),
                        select(func.count(SupportTicket.id)).where(SupportTicket.status == "open").scalar_subquery(),
                    )
                )
            ).one()
            kpis.update({
                "users": int(totals[0] or 0),
                "active_24h": int(totals[1] or 0),
                "banned": int(totals[2] or 0),
                "coins": int(totals[3] or 0),
                "cards": int(card_totals[0] or 0),
                "dropped": int(card_totals[1] or 0),
                "unreleased": int(card_totals[2] or 0),
                "deleted": int(card_totals[3] or 0),
                "copies": int(ops[0] or 0),
                "groups": int(ops[1] or 0),
                "listings": int(ops[2] or 0),
                "auctions": int(ops[3] or 0),
                "events": int(ops[4] or 0),
                "tickets": int(ops[5] or 0),
            })

        return web.json_response({
            "scope": "full" if is_super else "personal",
            "kpis": kpis,
            "personal": personal,
            "by_rank": [
                {"name": str(r["name"]), "emoji": str(r.get("emoji") or "⭐"), "count": by_rank.get(str(r["name"]), 0)}
                for r in sorted(ranks, key=lambda x: int(x.get("order", 99)))
            ],
            "recent_actions": [
                {
                    "id": a.id,
                    "admin_id": a.admin_telegram_id,
                    "action": a.action_type,
                    "target": f"{a.target_type}:{a.target_id or ''}",
                    "at": ensure_utc(a.created_at).isoformat() if a.created_at else "",
                }
                for a in logs_rows
            ],
        })


async def admin_meta_suggest(request: web.Request) -> web.Response:
    """Fast autocomplete for anime names, character names & shared metadata."""
    q = request.query.get("q", "").strip()[:64]
    kind = request.query.get("kind", "anime")
    anime_filter = request.query.get("anime", "").strip()[:128]
    async with get_session() as session:
        await _require_admin(request, session, "cards.view")
        if kind == "char":
            conds = [Card.is_deleted.is_(False)]
            if q:
                conds.append(func.lower(Card.character_name).contains(q.lower(), autoescape=True))
            if anime_filter:
                conds.append(func.lower(func.trim(Card.anime_name)) == anime_filter.lower())
            rows = (
                await session.execute(
                    select(Card).where(*conds).order_by(Card.id.desc()).limit(60)
                )
            ).scalars().all()
            seen: Set[Tuple[str, str]] = set()
            out = []
            for c in rows:
                k = (c.character_name.lower(), c.anime_name.lower())
                if k in seen:
                    continue
                seen.add(k)
                md = c.metadata_json if isinstance(c.metadata_json, dict) else {}
                out.append({
                    "name": c.character_name,
                    "anime": c.anime_name,
                    "media_type": c.media_type or "Anime",
                    "aliases": list(c.aliases or []),
                    "description": str(md.get("description") or ""),
                })
                if len(out) >= 15:
                    break
            return web.json_response({"items": out})
        # anime list
        conds = [Card.is_deleted.is_(False), Card.anime_name != ""]
        if q:
            conds.append(func.lower(Card.anime_name).contains(q.lower(), autoescape=True))
        rows = (
            await session.execute(
                select(Card.anime_name, Card.media_type, func.count(Card.id))
                .where(*conds)
                .group_by(Card.anime_name, Card.media_type)
                .order_by(func.count(Card.id).desc(), Card.anime_name.asc())
                .limit(25)
            )
        ).all()
        return web.json_response({"items": [{"anime": a, "media_type": m or "Anime", "count": int(n)} for a, m, n in rows]})


async def admin_check_dups(request: web.Request) -> web.Response:
    """Instant batch duplicate check for Express Card Studio queue."""
    try:
        body = await request.json()
        pairs = body.get("items") or []
    except Exception:
        return web.json_response({"dups": {}})
    if not isinstance(pairs, list) or not pairs:
        return web.json_response({"dups": {}})
    wanted: Dict[str, Tuple[str, str]] = {}
    wanted_refs: Dict[str, str] = {}
    for it in pairs[:120]:
        lid = str(it.get("lid") or "")
        nm = str(it.get("name") or "").strip().lower()
        an = str(it.get("anime") or "").strip().lower()
        ref = str(it.get("ref") or "").strip()
        if lid and nm:
            wanted[lid] = (nm, an)
        if lid and ref:
            wanted_refs[lid] = ref
    if not wanted and not wanted_refs:
        return web.json_response({"dups": {}})
    names = sorted({nm for nm, _an in wanted.values()})
    async with get_session() as session:
        await _require_admin(request, session, "cards.view")
        rows = (
            await session.execute(
                select(Card.id, Card.character_name, Card.anime_name, Card.rarity)
                .where(Card.is_deleted.is_(False), func.lower(func.trim(Card.character_name)).in_(names))
                .order_by(Card.id.desc())
            )
        ).all()
        by_pair: Dict[Tuple[str, str], List[dict]] = {}
        by_name: Dict[str, List[dict]] = {}
        for cid, cn, an, rar in rows:
            info = {"id": cid, "rarity": rar, "anime": an}
            kl = (cn.strip().lower(), an.strip().lower())
            by_pair.setdefault(kl, []).append(info)
            by_name.setdefault(kl[0], []).append(info)
        dups: Dict[str, dict] = {}
        for lid, (nm, an) in wanted.items():
            hits = by_pair.get((nm, an)) if an else by_name.get(nm)
            if hits:
                dups[lid] = {"count": len(hits), "ranks": sorted({h["rarity"] for h in hits})[:4], "exact": bool(an)}
        if wanted_refs:
            refs = list(set(wanted_refs.values()))
            ref_rows = (
                await session.execute(
                    select(Card.image, Card.image_file_id, Card.rarity)
                    .where(
                        Card.is_deleted.is_(False),
                        or_(Card.image.in_(refs), Card.image_file_id.in_(refs)),
                    )
                    .limit(200)
                )
            ).all()
            for lid, ref in wanted_refs.items():
                hits = [rar for image, file_id, rar in ref_rows if ref in (image, file_id)]
                if hits:
                    old = dups.setdefault(lid, {"count": len(hits), "ranks": [], "exact": True})
                    old["count"] = max(int(old["count"] or 0), len(hits))
                    old["ranks"] = sorted(set(old["ranks"] + hits))[:4]
    return web.json_response({"dups": dups})


async def admin_upload_cleanup(request: web.Request) -> web.Response:
    """Delete an unreferenced local Studio upload immediately."""
    async with get_session() as session:
        await _require_admin(request, session, "cards.edit")
        try:
            body = await request.json()
        except Exception:
            body = {}
        ref = str(body.get("ref") or "").strip()
        deleted = await _cleanup_unused_local_upload(session, ref)
    return web.json_response({"ok": deleted, "deleted": deleted})


async def admin_upload(request: web.Request) -> web.Response:
    """Instant single-image upload for Express Card Studio (magic-byte validated)."""
    async with get_session() as session:
        await _require_admin(request, session, "cards.add")
    token = request.app[TOKEN_KEY]
    raw = b""
    filename = "card.jpg"
    if request.content_type.startswith("multipart/"):
        reader = await request.multipart()
        part = await reader.next()
        while part is not None:
            if part.name in ("file", "image", "photo"):
                filename = part.filename or filename
                chunks = []
                total = 0
                while True:
                    chunk = await part.read_chunk(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_UPLOAD_BYTES:
                        return web.json_response({"ok": False, "message": "Rasm hajmi 8 MB dan oshmasligi kerak."}, status=413)
                    chunks.append(chunk)
                raw = b"".join(chunks)
                break
            part = await reader.next()
    else:
        raw = await request.read()
        if len(raw) > MAX_UPLOAD_BYTES:
            return web.json_response({"ok": False, "message": "Rasm hajmi 8 MB dan oshmasligi kerak."}, status=413)
    try:
        ref = _save_upload_bytes(raw)
    except ValueError as exc:
        return web.json_response({"ok": False, "message": str(exc)}, status=400)
    async with get_session() as session:
        ranks = await GameplayService.get_rank_definitions(session)
    guess = _parse_filename_guess(filename, [str(r["name"]) for r in ranks])
    return web.json_response({
        "ok": True,
        "ref": ref,
        "preview": _upload_preview(ref, token),
        "filename": filename,
        "guess": guess,
    })


async def admin_cards_list(request: web.Request) -> web.Response:
    q = request.query.get("q", "").strip()[:64]
    status = request.query.get("status", "all")
    rarity = request.query.get("rank", "").strip()
    media = request.query.get("media", "").strip()
    anime = request.query.get("anime", "").strip()
    sort = request.query.get("sort", "newest")
    try:
        page = max(1, int(request.query.get("page", 1)))
        size = max(6, min(60, int(request.query.get("size", 24))))
    except ValueError:
        page, size = 1, 24

    async with get_session() as session:
        await _require_admin(request, session, "cards.view")
        ranks = await GameplayService.get_rank_definitions(session)
        sync_runtime_ranks(ranks)
        lvl_cfg = await CardLevelService.get_config(session)
        conds = []
        if status == "deleted":
            conds.append(Card.is_deleted.is_(True))
        else:
            conds.append(Card.is_deleted.is_(False))
            if status == "dropped":
                conds.append(Card.dropped_count > 0)
            elif status == "undropped":
                conds.append(Card.dropped_count == 0)
            elif status == "active":
                conds.append(Card.is_available.is_(True))
            elif status == "inactive":
                conds.append(Card.is_available.is_(False))
            elif status == "prize":
                conds.append(or_(Card.card_state == "PRIZE", func.lower(Card.rarity) == "eternal"))
            elif status in ("owned", "unowned"):
                has_owner = select(UserCard.id).where(
                    UserCard.card_id == Card.id, UserCard.card_state == "OWNED"
                ).exists()
                conds.append(has_owner if status == "owned" else ~has_owner)
            elif status == "auction":
                conds.append(select(Auction.id).where(
                    Auction.card_id == Card.id, Auction.status == "active"
                ).exists())
        if rarity == "__event__":
            conds.append(or_(Card.is_event_card.is_(True), Card.event_category_id.is_not(None)))
        elif rarity.startswith("__eventcat_") and rarity.endswith("__"):
            raw_id = rarity.removeprefix("__eventcat_").removesuffix("__")
            if not raw_id.isdigit():
                return web.json_response({"ok": False, "message": "Event turi noto‘g‘ri."}, status=400)
            conds.extend((Card.event_category_id == int(raw_id), Card.is_event_card.is_(True)))
        elif rarity:
            conds.append(func.lower(Card.rarity) == rarity.lower())
        if media:
            conds.append(func.lower(Card.media_type) == media.lower())
        if anime:
            conds.append(func.lower(func.trim(Card.anime_name)) == anime.lower())
        if q:
            like = f"%{q.lower()}%"
            q_parts = [
                func.lower(Card.character_name).like(like),
                func.lower(Card.anime_name).like(like),
                func.lower(Card.card_code).like(like),
                func.lower(Card.rarity).like(like),
            ]
            clean_num = q.upper().replace("CRD-", "").strip()
            if clean_num.isdigit():
                q_parts.append(Card.id == int(clean_num))
            conds.append(or_(*q_parts))

        total = int((await session.execute(select(func.count(Card.id)).where(*conds))).scalar_one() or 0)
        order_col = {
            "newest": Card.id.desc(),
            "oldest": Card.id.asc(),
            "value_desc": Card.base_value.desc(),
            "value_asc": Card.base_value.asc(),
            "name": Card.character_name.asc(),
            "name_asc": Card.character_name.asc(),
            "anime": Card.anime_name.asc(),
            "drops": Card.dropped_count.desc(),
            "dropped_desc": Card.dropped_count.desc(),
        }.get(sort, Card.id.desc())
        rows = (
            await session.execute(
                select(Card).where(*conds).order_by(order_col, Card.id.desc()).offset((page - 1) * size).limit(size)
            )
        ).scalars().all()
        owners_map = await SearchService.get_card_owners_map(session, [c.id for c in rows])
        token = request.app[TOKEN_KEY]
        pages = max(1, (total + size - 1) // size)
        return web.json_response({
            "cards": [_pack_card_admin(c, token, owners_map.get(c.id, []), lvl_cfg) for c in rows],
            "total": total,
            "page": page,
            "pages": pages,
            "size": size,
        })


async def admin_card_detail(request: web.Request) -> web.Response:
    cid = int(request.match_info["card_id"])
    async with get_session() as session:
        await _require_admin(request, session, "cards.view")
        card = await session.get(Card, cid)
        if card is None:
            raise web.HTTPNotFound(text="Karta topilmadi.")
        lvl_cfg = await CardLevelService.get_config(session)
        owners_rows = (
            await session.execute(
                select(UserCard.id, UserCard.level, UserCard.acquired_via, User.id, User.first_name, User.username, User.telegram_id)
                .join(User, User.id == UserCard.user_id)
                .where(UserCard.card_id == cid, UserCard.card_state == "OWNED")
                .order_by(UserCard.level.desc(), UserCard.id.asc())
                .limit(60)
            )
        ).all()
        owners = [(uname or fname or str(tgid), int(lv or 1)) for _uc, lv, _via, _u, fname, uname, tgid in owners_rows]
        data = _pack_card_admin(card, request.app[TOKEN_KEY], owners, lvl_cfg)
        data["owners"] = [
            {
                "uc_id": uc_id,
                "uid": uid,
                "tg_id": tgid,
                "name": fname,
                "username": uname or "",
                "level": int(lv or 1),
                "via": via or "",
            }
            for uc_id, lv, via, uid, fname, uname, tgid in owners_rows
        ]
        # Active event/auction/store flags
        data["in_event"] = bool((await session.execute(select(LimitedEvent.id).where(LimitedEvent.card_id == cid, LimitedEvent.status == "active").limit(1))).scalar_one_or_none())
        data["in_auction"] = bool((await session.execute(select(Auction.id).where(Auction.card_id == cid, Auction.status == "active").limit(1))).scalar_one_or_none())
        data["in_store"] = bool((await session.execute(select(BotStoreListing.id).where(BotStoreListing.card_id == cid, BotStoreListing.status == "active").limit(1))).scalar_one_or_none())
        return web.json_response(data)


async def _persist_images_now(request: web.Request, admin_tg_id: int) -> None:
    bot = request.app.get(BOT_KEY)
    if bot is not None:
        await persist_local_images(bot, admin_tg_id)


async def admin_card_create(request: web.Request) -> web.Response:
    async with get_session() as session:
        tg, _is_super, _perms = await _require_admin(request, session, "cards.add")
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"ok": False, "message": "Noto‘g‘ri ma’lumot."}, status=400)
        ranks = await GameplayService.get_rank_definitions(session)
        sync_runtime_ranks(ranks)
        try:
            card = await _create_one_card(session, int(tg["id"]), body, ranks)
            await session.flush()
            from services.card_i18n_service import refresh_card_names

            await refresh_card_names(session)
            await AdminService.log_action(session, int(tg["id"]), "webapp_add_card", "card", str(card.id), {"code": card.card_code})
            await session.commit()
            await _persist_images_now(request, int(tg["id"]))
        except ValueError as exc:
            await session.rollback()
            return web.json_response({"ok": False, "message": str(exc)}, status=400)
        lvl_cfg = await CardLevelService.get_config(session)
        return web.json_response({"ok": True, "card": _pack_card_admin(card, request.app[TOKEN_KEY], [], lvl_cfg)})


async def admin_cards_batch(request: web.Request) -> web.Response:
    """Create up to 50 cards in a single fast request from Express Card Studio."""
    async with get_session() as session:
        tg, _is_super, _perms = await _require_admin(request, session, "cards.add")
        try:
            body = await request.json()
            items = body.get("cards") or []
        except Exception:
            return web.json_response({"ok": False, "message": "Noto‘g‘ri JSON."}, status=400)
        if not isinstance(items, list) or not items:
            return web.json_response({"ok": False, "message": "Karta ro‘yxati bo‘sh."}, status=400)
        if len(items) > 50:
            return web.json_response({"ok": False, "message": "Bir urinishda ko‘pi bilan 50 ta karta."}, status=400)
        ranks = await GameplayService.get_rank_definitions(session)
        sync_runtime_ranks(ranks)
        lvl_cfg = await CardLevelService.get_config(session)
        created = []
        errors = []
        admin_id = int(tg["id"])
        for idx, it in enumerate(items):
            if not isinstance(it, dict):
                errors.append({"index": idx, "message": "Noto‘g‘ri qator."})
                continue
            try:
                async with session.begin_nested():
                    card = await _create_one_card(session, admin_id, it, ranks)
                created.append(_pack_card_admin(card, request.app[TOKEN_KEY], [], lvl_cfg))
            except Exception as exc:
                errors.append({"index": idx, "name": str(it.get("name") or ""), "message": str(exc)})
        if created:
            from services.card_i18n_service import refresh_card_names

            await refresh_card_names(session)
            await AdminService.log_action(
                session, admin_id, "webapp_batch_add", "cards", str(len(created)), {"created": len(created), "errors": len(errors)}
            )
            await session.commit()
            await _persist_images_now(request, admin_id)
        else:
            await session.rollback()
        return web.json_response({
            "ok": len(created) > 0,
            "created": created,
            "errors": errors,
            "message": f"{len(created)} ta karta qo‘shildi" + (f", {len(errors)} ta xato" if errors else ""),
        })


async def admin_card_update(request: web.Request) -> web.Response:
    cid = int(request.match_info["card_id"])
    async with get_session() as session:
        tg, is_super, perms = await _require_admin(request, session)
        card = await session.get(Card, cid)
        if card is None:
            raise web.HTTPNotFound(text="Karta topilmadi.")
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"ok": False, "message": "Noto‘g‘ri ma’lumot."}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"ok": False, "message": "Noto‘g‘ri ma’lumot."}, status=400)
        if set(body) != {"power_override"} and not perm_ok(perms, "cards.edit", is_super):
            raise web.HTTPForbidden(text="Kartani tahrirlash uchun ruxsat yo‘q.")
        if "power_override" in body and not perm_ok(perms, "cards.power", is_super):
            raise web.HTTPForbidden(text="Kuchni o‘zgartirish uchun ruxsat yo‘q.")
        if set(body) == {"power_override"}:
            value = body["power_override"]
            if isinstance(value, bool) or not (value is None or isinstance(value, int)):
                return web.json_response({"ok": False, "message": "Kuch butun son bo‘lishi kerak."}, status=400)
            try:
                await CardLevelService.set_card_power(session, cid, value or None)
                await AdminService.log_action(session, int(tg["id"]), "webapp_card_power", "card", str(cid), {"power": value})
                await session.commit()
            except ValueError as exc:
                await session.rollback()
                SettingsService.clear_cache()
                return web.json_response({"ok": False, "message": str(exc)}, status=400)
            except Exception:
                await session.rollback()
                SettingsService.clear_cache()
                raise
            lvl_cfg = await CardLevelService.get_config(session)
            owners_map = await SearchService.get_card_owners_map(session, [cid])
            return web.json_response({"ok": True, "card": _pack_card_admin(
                card, request.app[TOKEN_KEY], owners_map.get(cid, []), lvl_cfg
            )})
        ranks = await GameplayService.get_rank_definitions(session)
        sync_runtime_ranks(ranks)
        tok = set_current_admin(int(tg["id"]))
        old_image_ref = str(card.image or "")
        try:
            if "power_override" in body:
                raw_power = body["power_override"]
                if isinstance(raw_power, bool) or not (
                    raw_power is None or isinstance(raw_power, int)
                ):
                    raise ValueError("Kuch butun son bo‘lishi kerak.")
                if raw_power is not None and not 0 <= raw_power <= 1_000_000_000:
                    raise ValueError("Kuch 0 dan 1 000 000 000 gacha bo‘lishi kerak.")
            if "name" in body and str(body["name"]).strip():
                card.character_name = normalize_name(str(body["name"]))[:128]
            if "anime" in body and str(body["anime"]).strip():
                card.anime_name = normalize_name(str(body["anime"]))[:128]
            if "media_type" in body and str(body["media_type"]) in MEDIA_TYPES:
                card.media_type = str(body["media_type"])
            if "rarity" in body and str(body["rarity"]).strip():
                raw_r = str(body["rarity"]).strip()
                matched = next((r for r in ranks if str(r["name"]).lower() == raw_r.lower()), None)
                card.rarity = str(matched["name"]) if matched else get_rarity_meta(raw_r).name
            if "base_value" in body:
                card.base_value = max(0, int(body["base_value"]))
            if "drop_weight" in body:
                card.drop_weight = max(0, int(body["drop_weight"]))
            if "drop_limit" in body:
                card.drop_limit = max(0, int(body["drop_limit"]))
            if "preset_level" in body:
                card.preset_level = max(1, min(50, int(body["preset_level"])))
            if "is_available" in body:
                card.is_available = bool(body["is_available"])
            if "aliases" in body:
                card.aliases = _clean_aliases(body["aliases"])
            if "i18n" in body:
                card.i18n = _clean_i18n(body["i18n"])
            if "description" in body:
                md = dict(card.metadata_json or {})
                desc = str(body["description"] or "").strip()[:1000]
                if desc:
                    md["description"] = desc
                else:
                    md.pop("description", None)
                card.metadata_json = md
            await session.flush()
            description_for_sync = str(body.get("description")).strip()[:1000] if "description" in body else None
            aliases_for_sync = _clean_aliases(body["aliases"]) if "aliases" in body else None
            await CardService.apply_shared_profile(
                session,
                card,
                description=description_for_sync,
                aliases=aliases_for_sync,
                i18n=_clean_i18n(body["i18n"]) if "i18n" in body else None,
            )
            if "image_ref" in body and str(body["image_ref"]).strip():
                ref = str(body["image_ref"]).strip()
                if ref.startswith("local:"):
                    fname = ref[6:].strip()
                    dest = (UPLOAD_DIR / fname).resolve()
                    if dest.is_file() and str(dest).startswith(str(UPLOAD_DIR) + os.sep):
                        card.image = ref
                        card.image_file_id = None
                elif ref.startswith(("http://", "https://")) and safe_http_url(ref):
                    card.image = ref
                    card.image_file_id = None
            await AdminService.log_action(session, int(tg["id"]), "webapp_edit_card", "card", str(cid), {"code": card.card_code})
            mark_dirty(cid)
            await session.flush()
            from services.card_i18n_service import refresh_card_names

            await refresh_card_names(session)
            if "power_override" in body:
                await CardLevelService.set_card_power(session, cid, raw_power or None)
            await session.commit()
            await _persist_images_now(request, int(tg["id"]))
            if old_image_ref and old_image_ref != str(card.image or ""):
                await _cleanup_unused_local_upload(session, old_image_ref)
        except (ValueError, TypeError) as exc:
            await session.rollback()
            if "power_override" in body:
                SettingsService.clear_cache()
            return web.json_response({"ok": False, "message": str(exc)}, status=400)
        except Exception:
            await session.rollback()
            if "power_override" in body:
                SettingsService.clear_cache()
            raise
        finally:
            reset_current_admin(tok)
        lvl_cfg = await CardLevelService.get_config(session)
        owners_map = await SearchService.get_card_owners_map(session, [cid])
        return web.json_response({"ok": True, "card": _pack_card_admin(card, request.app[TOKEN_KEY], owners_map.get(cid, []), lvl_cfg)})


async def admin_card_duplicate(request: web.Request) -> web.Response:
    cid = int(request.match_info["card_id"])
    async with get_session() as session:
        tg, _is_super, _perms = await _require_admin(request, session, "cards.add")
        src = await session.get(Card, cid)
        if src is None:
            raise web.HTTPNotFound(text="Karta topilmadi.")
        tok = set_current_admin(int(tg["id"]))
        try:
            clone = await CardService.create_card(
                session=session,
                character_name=src.character_name,
                anime_name=src.anime_name,
                image=src.image,
                rarity=src.rarity,
                base_value=src.base_value,
                drop_weight=src.drop_weight,
                drop_limit=max(1, src.drop_limit or 1),
                media_type=src.media_type or "Anime",
                aliases=list(src.aliases or []),
                metadata_json=dict(src.metadata_json or {}),
            )
            clone.image_file_id = src.image_file_id
            clone.preset_level = int(getattr(src, "preset_level", 1) or 1)
            await session.flush()
            await CardService.apply_shared_profile(
                session,
                clone,
                description=str((dict(src.metadata_json or {}).get("description") or "")).strip() or None,
                aliases=list(src.aliases or []),
                i18n=dict(src.i18n or {}) if isinstance(src.i18n, dict) else None,
            )
            await AdminService.log_action(session, int(tg["id"]), "webapp_clone_card", "card", str(clone.id), {"from": cid})
            await session.commit()
        finally:
            reset_current_admin(tok)
        lvl_cfg = await CardLevelService.get_config(session)
        return web.json_response({"ok": True, "card": _pack_card_admin(clone, request.app[TOKEN_KEY], [], lvl_cfg)})


async def admin_card_delete(request: web.Request) -> web.Response:
    cid = int(request.match_info["card_id"])
    mode = "archive"
    try:
        body = await request.json()
        if body.get("mode") == "refund":
            mode = "refund"
    except Exception:
        pass
    async with get_session() as session:
        tg, _is_super, _perms = await _require_admin(request, session, "cards.delete")
        card = await session.get(Card, cid)
        old_ref = str(card.image or "") if card is not None else ""
        affected = await CardService.soft_delete_card(session, cid, migration_mode=mode)
        await AdminService.log_action(session, int(tg["id"]), "webapp_delete_card", "card", str(cid), {"mode": mode, "affected": affected})
        mark_dirty(cid)
        await session.commit()
        if mode == "refund":
            await _cleanup_unused_local_upload(session, old_ref)
    return web.json_response({"ok": True, "affected": affected, "message": "Karta o‘chirildi."})


async def admin_card_restore(request: web.Request) -> web.Response:
    cid = int(request.match_info["card_id"])
    async with get_session() as session:
        tg, _is_super, _perms = await _require_admin(request, session, "cards.delete")
        card = await CardService.restore_card(session, cid)
        if card is None:
            raise web.HTTPNotFound(text="Karta topilmadi.")
        await AdminService.log_action(session, int(tg["id"]), "webapp_restore_card", "card", str(cid), {})
        mark_dirty(cid)
        await session.commit()
    return web.json_response({"ok": True, "message": "Karta tiklandi."})


async def admin_card_give(request: web.Request) -> web.Response:
    cid = int(request.match_info["card_id"])
    try:
        body = await request.json()
        target_q = str(body.get("to") or "").strip()
        level = max(1, min(50, int(body.get("level") or 1)))
        price = int(body["price"]) if body.get("price") not in (None, "") else None
        if price is not None and not 0 < price <= 10**12:
            raise ValueError("price")
    except Exception:
        return web.json_response({"ok": False, "message": "Foydalanuvchi ID yoki @username va to‘g‘ri narx kiriting."}, status=400)
    async with get_session() as session:
        tg, _is_super, _perms = await _require_admin(request, session, "cards.give")
        user = None
        if target_q.isdigit():
            user = (await session.execute(select(User).where(or_(User.telegram_id == int(target_q), User.id == int(target_q))).limit(1))).scalar_one_or_none()
        if user is None:
            from services.user_service import UserService
            user = await UserService.find_user(session, target_q)
        if user is None:
            return web.json_response({"ok": False, "message": "Foydalanuvchi topilmadi."}, status=404)
        pending = await session.get(Card, cid)
        if pending is not None and is_rankless(pending.media_type) and price is None:
            return web.json_response({"ok": False, "message": "Futbol/Mashina kartasi uchun narx kiriting."}, status=400)
        card = await AdminService.give_card_to_user(
            session, int(tg["id"]), user.id, cid, acquired_price_coins=price if pending is not None and is_rankless(pending.media_type) else None
        )
        if card is None:
            return web.json_response({"ok": False, "message": "Karta berilmadi."}, status=400)
        if price and int(card.base_value or 0) <= 0:
            card.base_value = price
        if level > 1:
            uc = (await session.execute(select(UserCard).where(UserCard.user_id == user.id, UserCard.card_id == cid).order_by(UserCard.id.desc()).limit(1))).scalar_one_or_none()
            if uc:
                uc.level = level
        await session.commit()
        name, recv_tg = card.character_name, user.telegram_id
    try:
        await request.app[BOT_KEY].send_message(recv_tg, f"🎁 Admin sizga karta sovg‘a qildi: {name}", parse_mode=None)
    except Exception:
        pass
    return web.json_response({"ok": True, "message": f"{user.display_name} ga berildi ✅"})


async def admin_card_event(request: web.Request) -> web.Response:
    cid = int(request.match_info["card_id"])
    try:
        body = await request.json()
        copies = int(body.get("copies") or 10)
        hours = int(body.get("hours") or 24)
        coins = int(body["coins"]) if body.get("coins") not in (None, "", 0, "0") else None
        stars = int(body["stars"]) if body.get("stars") not in (None, "", 0, "0") else None
        target = str(body.get("target") or "all").lower()
    except Exception:
        return web.json_response({"ok": False, "message": "Event parametrlari noto‘g‘ri."}, status=400)
    async with get_session() as session:
        tg, is_super, _ = await _require_admin(request, session, "cards.event")
        res = await EventService.create_events(
            session, int(tg["id"]), [cid], copies, coins, stars,
            hours=hours, allow_special=is_super, target_scope=target,
        )
        if not res.success:
            await session.rollback()
            return web.json_response({"ok": False, "message": res.message}, status=400)
        for event in res.events:
            await AdminService.log_action(
                session, int(tg["id"]), "create_limited_event", "event", str(event.id),
                {"target": target, "card_ids": [cid]},
            )
        await session.commit()
    event_ids = [event.id for event in res.events]
    from app.event_announcer import dispatch_event_announcements

    spawn(dispatch_event_announcements(request.app[BOT_KEY], event_ids, target, int(tg["id"])))
    return web.json_response({
        "ok": True,
        "message": "Event yaratildi va e’lon yuborilmoqda ✅",
        "event_id": event_ids[0],
        "event_ids": event_ids,
    })


async def admin_events_batch(request: web.Request) -> web.Response:
    try:
        body = await request.json()
        card_ids = [int(card_id) for card_id in (body.get("card_ids") or [])]
        copies = int(body.get("copies") or 10)
        hours = int(body.get("hours") or 24)
        coins = int(body["coins"]) if body.get("coins") not in (None, "", 0, "0") else None
        stars = int(body["stars"]) if body.get("stars") not in (None, "", 0, "0") else None
        target = str(body.get("target") or "all").lower()
    except (TypeError, ValueError):
        return web.json_response({"ok": False, "message": "Event parametrlari noto‘g‘ri."}, status=400)
    async with get_session() as session:
        tg, is_super, _ = await _require_admin(request, session, "cards.event")
        res = await EventService.create_events(
            session, int(tg["id"]), card_ids, copies, coins, stars,
            hours=hours, allow_special=is_super, target_scope=target,
        )
        if not res.success:
            await session.rollback()
            return web.json_response({"ok": False, "message": res.message}, status=400)
        for event in res.events:
            await AdminService.log_action(
                session, int(tg["id"]), "create_limited_event", "event", str(event.id),
                {"target": target, "card_ids": [int(card_id) for card_id in card_ids]},
            )
        await session.commit()
    event_ids = [event.id for event in res.events]
    from app.event_announcer import dispatch_event_announcements

    spawn(dispatch_event_announcements(request.app[BOT_KEY], event_ids, target, int(tg["id"])))
    return web.json_response({
        "ok": True,
        "message": f"{len(event_ids)} ta event yaratildi va e’lon yuborilmoqda ✅",
        "event_ids": event_ids,
    })


async def admin_card_auction(request: web.Request) -> web.Response:
    cid = int(request.match_info["card_id"])
    try:
        body = await request.json()
        start_price = int(body.get("start_price") or 500)
        hours = int(body.get("hours") or 24)
        min_step = max(1, int(body.get("min_step") or 50))
    except Exception:
        return web.json_response({"ok": False, "message": "Auksion parametrlari noto‘g‘ri."}, status=400)
    async with get_session() as session:
        tg, _is_super, _perms = await _require_admin(request, session, "auction.create")
        ok, msg, auc = await AuctionWishlistService.create_auction(session, cid, start_price, hours, int(tg["id"]), min_step=min_step)
        if not ok:
            await session.rollback()
            return web.json_response({"ok": False, "message": msg}, status=400)
        await session.commit()
        return web.json_response({"ok": True, "message": "Auksion ochildi ✅", "auction_id": auc.id if auc else 0})


async def admin_card_store(request: web.Request) -> web.Response:
    cid = int(request.match_info["card_id"])
    try:
        body = await request.json()
        price = int(body.get("price") or 1000)
        level = max(1, min(50, int(body.get("level") or 1)))
    except Exception:
        return web.json_response({"ok": False, "message": "Narx noto‘g‘ri."}, status=400)
    async with get_session() as session:
        await _require_admin(request, session, "cards.botstore")
        ok, msg, item = await BotStoreService.admin_add_listing(session, cid, price, card_level=level)
        if not ok:
            await session.rollback()
            return web.json_response({"ok": False, "message": msg}, status=400)
        await session.commit()
        return web.json_response({"ok": True, "message": "Bot do‘koniga qo‘yildi ✅", "listing_id": item.id if item else 0})


async def _dispatch_manual_drop(bot, session, group: Group, forced_card: Optional[Card] = None, admin_tg_id: int = 0) -> tuple[bool, str]:
    from services.drop_service import DropService
    from utils.formatting import format_drop_message
    from utils.tg_helpers import get_bot_username

    card = forced_card
    if card is None:
        card, _forced = await DropService.pick_card_for_group(session, group)
    if card is None:
        return False, "Drop uchun mos karta topilmadi."
    if card.is_event_card:
        return False, "Event kartasi guruhga tashlanmaydi."
    drop = await DropService.create_active_drop(session, group, card, force=True)
    bot_username = await get_bot_username(bot)
    active_event = await CardService.get_active_event(session)
    ad_footer = await CommunityService.get_rendered_ad(
        session, bot_username=bot_username, user=None, placement="group"
    )
    if admin_tg_id:
        await AdminService.log_action(
            session, admin_tg_id, "webapp_manual_drop", "group", str(group.id), {"card_id": card.id, "card_code": card.card_code}
        )
    await session.commit()
    caption = format_drop_message(card, active_event=active_event, ad_footer=ad_footer)
    try:
        await deliver_drop(bot, group.telegram_chat_id, card, drop.id, caption)
    except Exception as exc:
        logger.warning("WebApp manual drop send failed: card=%s grp=%s err=%s", card.id, group.telegram_chat_id, exc)
        return False, "Guruhga xabar yuborib bo‘lmadi (bot huquqlarini tekshiring)."
    return True, f"{card.character_name} → {group.title} guruhiga tashlandi ✅"


async def admin_card_drop(request: web.Request) -> web.Response:
    cid = int(request.match_info["card_id"])
    body = {}
    try:
        body = await request.json()
    except Exception:
        pass
    gid = body.get("group_id")
    async with get_session() as session:
        tg, _is_super, _perms = await _require_admin(request, session, "cards.drop")
        card = await session.get(Card, cid)
        if card is None or card.is_deleted:
            raise web.HTTPNotFound(text="Karta topilmadi.")
        if gid:
            grp = await session.get(Group, int(gid))
            if grp is None:
                return web.json_response({"ok": False, "message": "Guruh topilmadi."}, status=404)
            ok, msg = await _dispatch_manual_drop(request.app[BOT_KEY], session, grp, forced_card=card, admin_tg_id=int(tg["id"]))
            return web.json_response({"ok": ok, "message": msg})
        await SettingsService.set_next_priority_card_id(session, cid)
        await AdminService.log_action(session, int(tg["id"]), "webapp_priority_card", "card", str(cid), {})
        await session.commit()
        return web.json_response({"ok": True, "message": "Navbatdagi drop kartasi sifatida belgilandi ✅"})


async def admin_cards_bulk(request: web.Request) -> web.Response:
    try:
        body = await request.json()
        ids = [int(x) for x in (body.get("ids") or [])][:200]
        action = str(body.get("action") or "")
        value = body.get("value")
    except Exception:
        return web.json_response({"ok": False, "message": "Noto‘g‘ri so‘rov."}, status=400)
    if not ids or not action:
        return web.json_response({"ok": False, "message": "Kartalar tanlanmagan."}, status=400)

    needed_perm = (
        "cards.delete"
        if action in ("delete_archive", "restore")
        else "cards.level"
        if action in ("set_rank", "set_limit")
        else "cards.edit"
    )
    async with get_session() as session:
        tg, _is_super, _perms = await _require_admin(request, session, needed_perm)
        cards = (await session.execute(select(Card).where(Card.id.in_(ids)))).scalars().all()
        if not cards:
            return web.json_response({"ok": False, "message": "Kartalar topilmadi."}, status=404)
        ranks = await GameplayService.get_rank_definitions(session)
        tok = set_current_admin(int(tg["id"]))
        count = 0
        try:
            for c in cards:
                if action == "set_rank" and value:
                    matched = next((r for r in ranks if str(r["name"]).lower() == str(value).lower()), None)
                    c.rarity = str(matched["name"]) if matched else get_rarity_meta(str(value)).name
                elif action == "set_media" and value in MEDIA_TYPES:
                    c.media_type = str(value)
                elif action == "enable":
                    c.is_available = True
                elif action == "disable":
                    c.is_available = False
                elif action == "set_limit":
                    lim = max(0, int(value or 0))
                    c.drop_limit = lim
                    if lim == 0:
                        c.drop_weight = 0
                elif action == "delete_archive":
                    c.is_deleted = True
                    c.is_available = False
                elif action == "restore":
                    c.is_deleted = False
                    c.is_available = True
                else:
                    continue
                mark_dirty(c.id)
                count += 1
            await AdminService.log_action(session, int(tg["id"]), f"webapp_bulk_{action}", "cards", str(count), {"ids": ids[:20]})
            await session.commit()
        finally:
            reset_current_admin(tok)
    return web.json_response({"ok": True, "count": count, "message": f"{count} ta karta yangilandi ✅"})


async def admin_users_list(request: web.Request) -> web.Response:
    q = request.query.get("q", "").strip()[:64]
    status = request.query.get("status", "all")
    try:
        page = max(1, int(request.query.get("page", 1)))
        size = max(10, min(50, int(request.query.get("size", 25))))
    except ValueError:
        page, size = 1, 25
    async with get_session() as session:
        await _require_admin(request, session, "users.view")
        conds = []
        if status == "banned":
            conds.append(User.is_banned.is_(True))
        elif status == "vip":
            conds.append(User.vip_until > utcnow())
        elif status == "frozen":
            conds.append(User.is_frozen.is_(True))
        if q:
            like = f"%{q.lower().lstrip('@')}%"
            parts = [
                func.lower(User.first_name).like(like),
                func.lower(func.coalesce(User.username, "")).like(like),
            ]
            if q.isdigit():
                parts.append(User.telegram_id == int(q))
                parts.append(User.id == int(q))
            conds.append(or_(*parts))
        total = int((await session.execute(select(func.count(User.id)).where(*conds))).scalar_one() or 0)
        rows = (
            await session.execute(select(User).where(*conds).order_by(User.last_activity.desc(), User.id.desc()).offset((page - 1) * size).limit(size))
        ).scalars().all()
        token = request.app[TOKEN_KEY]
        return web.json_response({
            "users": [
                {
                    "id": u.id,
                    "tg_id": u.telegram_id,
                    "name": u.first_name,
                    "username": u.username or "",
                    "coins": int(u.coins or 0),
                    "locked": int(u.locked_coins or 0),
                    "cards": int(u.total_cards or 0),
                    "unique": int(u.unique_cards or 0),
                    "level": int(u.level or 1),
                    "banned": bool(u.is_banned),
                    "frozen": bool(u.is_frozen),
                    "vip": bool(CommunityService.is_vip_active(u)),
                    "vip_tier": u.vip_tier or "",
                    "last_activity": ensure_utc(u.last_activity).isoformat() if u.last_activity else "",
                    "avatar": f"/avatar/{u.telegram_id}?s={sign(-u.telegram_id, token)}",
                }
                for u in rows
            ],
            "total": total,
            "page": page,
            "pages": max(1, (total + size - 1) // size),
        })


async def admin_user_action(request: web.Request) -> web.Response:
    uid = int(request.match_info["uid"])
    try:
        body = await request.json()
        action = str(body.get("action") or "")
    except Exception:
        return web.json_response({"ok": False, "message": "Noto‘g‘ri ma’lumot."}, status=400)
    perm_map = {
        "coins": "users.balance",
        "ban": "users.ban",
        "unban": "users.ban",
        "freeze": "users.ban",
        "unfreeze": "users.ban",
        "vip": "users.vip",
        "revoke_vip": "users.vip",
        "message": "users.message",
    }
    needed = perm_map.get(action, "users")
    async with get_session() as session:
        tg, _is_super, _perms = await _require_admin(request, session, needed)
        user = await session.get(User, uid)
        if user is None:
            raise web.HTTPNotFound(text="Foydalanuvchi topilmadi.")
        admin_id = int(tg["id"])
        if action == "coins":
            raw_delta = body.get("delta") if body.get("delta") is not None else body.get("amount")
            delta = int(raw_delta or 0)
            ok, msg, bal = await AdminService.adjust_user_coins(session, admin_id, uid, delta)
            if not ok:
                await session.rollback()
                return web.json_response({"ok": False, "message": msg}, status=400)
            await session.commit()
            return web.json_response({"ok": True, "balance": bal, "message": f"Balans: {bal:,} 🪙"})
        if action in ("ban", "unban"):
            reason = str(body.get("reason") or "Admin qarori")[:200]
            await AdminService.set_global_ban(session, admin_id, uid, ban=(action == "ban"), reason=reason)
            await session.commit()
            return web.json_response({"ok": True, "message": "Bloklandi" if action == "ban" else "Blokdan chiqarildi"})
        if action in ("freeze", "unfreeze"):
            user.is_frozen = action == "freeze"
            await AdminService.log_action(session, admin_id, f"webapp_{action}", "user", str(uid), {})
            await session.commit()
            return web.json_response({"ok": True, "message": "Muzlatildi" if action == "freeze" else "Ochildi"})
        if action == "vip":
            tier = str(body.get("tier") or "Gold")
            days = max(1, min(365, int(body.get("days") or 30)))
            base = ensure_utc(user.vip_until) if CommunityService.is_vip_active(user) else utcnow()
            user.vip_tier = tier
            user.vip_until = base + timedelta(days=days)
            await AdminService.log_action(session, admin_id, "webapp_give_vip", "user", str(uid), {"tier": tier, "days": days})
            await session.commit()
            return web.json_response({"ok": True, "message": f"{tier} VIP +{days} kun berildi"})
        if action == "revoke_vip":
            user.vip_tier = None
            user.vip_until = None
            await AdminService.log_action(session, admin_id, "webapp_revoke_vip", "user", str(uid), {})
            await session.commit()
            return web.json_response({"ok": True, "message": "VIP olib tashlandi"})
        if action == "message":
            text = str(body.get("text") or "").strip()[:3000]
            if not text:
                return web.json_response({"ok": False, "message": "Xabar matnini yozing."}, status=400)
            recv_tg = user.telegram_id
            await session.commit()
            try:
                await request.app[BOT_KEY].send_message(recv_tg, f"✉️ Admin xabari:\n\n{text}", parse_mode=None)
                return web.json_response({"ok": True, "message": "Xabar yuborildi ✅"})
            except Exception as exc:
                return web.json_response({"ok": False, "message": f"Yuborilmadi: {exc}"}, status=400)
    return web.json_response({"ok": False, "message": "Noma’lum amal."}, status=400)


async def admin_ranks(request: web.Request) -> web.Response:
    async with get_session() as session:
        if request.method == "GET":
            await _require_admin(request, session, "ranks")
            ranks = await GameplayService.get_rank_definitions(session)
            mults = await CardLevelService.get_drop_mults(session)
            return web.json_response({
                "ranks": [
                    {
                        **dict(r),
                        "drop_mult": float(mults.get(int(r.get("order", idx)), 1.0)),
                    }
                    for idx, r in enumerate(sorted(ranks, key=lambda x: int(x.get("order", 99))), 1)
                ]
            })
        tg, _is_super, _perms = await _require_admin(request, session, "ranks")
        body = await request.json()
        action = str(body.get("action") or "")
        try:
            if action == "add":
                ranks = await GameplayService.add_rank_flexible(
                    session,
                    name=str(body["name"]).strip(),
                    emoji=str(body.get("emoji") or "⭐").strip(),
                    drop_probability=int(body.get("drop_probability") or 5),
                    drop_limit=int(body.get("drop_limit") or 1),
                    base_value=int(body.get("base_value") or 1000),
                )
            elif action == "edit":
                ranks = await GameplayService.update_single_rank_attr(
                    session,
                    rank_name=str(body["rank_name"]),
                    new_name=str(body["new_name"]).strip() if body.get("new_name") else None,
                    emoji=str(body["emoji"]).strip() if body.get("emoji") else None,
                    drop_probability=int(body["drop_probability"]) if body.get("drop_probability") is not None else None,
                    drop_limit=int(body["drop_limit"]) if body.get("drop_limit") is not None else None,
                    base_value=int(body["base_value"]) if body.get("base_value") is not None else None,
                )
                if body.get("drop_mult") is not None and body.get("order") is not None:
                    mults = await CardLevelService.get_drop_mults(session)
                    mults[int(body["order"])] = max(0.0, float(body["drop_mult"]))
                    await SettingsService.set_value(session, "rank_drop_mult", {str(k): v for k, v in mults.items()})
            elif action == "delete":
                ranks = await GameplayService.delete_rank(session, str(body["name"]))
            elif action == "normalize":
                ranks = await GameplayService.normalize_rank_probabilities(session)
            else:
                return web.json_response({"ok": False, "message": "Noma’lum amal."}, status=400)
            sync_runtime_ranks(ranks)
            await AdminService.log_action(session, int(tg["id"]), f"webapp_rank_{action}", "ranks", str(body.get("name") or body.get("rank_name") or ""), {})
            await session.commit()
            RankingService.invalidate_cache()
            return web.json_response({"ok": True, "ranks": ranks})
        except (ValueError, KeyError) as exc:
            await session.rollback()
            return web.json_response({"ok": False, "message": str(exc)}, status=400)


async def admin_settings(request: web.Request) -> web.Response:
    async with get_session() as session:
        if request.method == "GET":
            await _require_admin(request, session, "settings")
            return web.json_response({
                "drop_rules": await SettingsService.get_drop_rules(session),
                "card_level": await CardLevelService.get_config(session),
                "coin_gift": await CoinGiftService.get_config(session),
                "daily_bonus": await SettingsService.get_daily_config(session),
                "daily_card_enabled": await SettingsService.get_daily_card_enabled(session),
                "referral": await SettingsService.get_referral_config(session),
                "group_reward": await SettingsService.get_group_reward_config(session),
                "welcome_bonus": await WelcomeBonusService.get_amount(session),
                "welcome_text": str(await SettingsService.get_value(session, "welcome_text", "") or ""),
                "maintenance": await SettingsService.get_value(session, "maintenance", {"enabled": False}),
                "ranking_mode": await SettingsService.get_ranking_mode(session),
                "bot_store": await SettingsService.get_bot_store_config(session),
                "commissions": await SettingsService.get_commission_config(session),
                "passive_income": await PassiveIncomeService.get_config(session),
                "battle": await BattleService.get_config(session),
                "games": await GameplayService.get_game_config(session),
            })
        tg, _is_super, _perms = await _require_admin(request, session, "settings")
        body = await request.json()
        section = str(body.get("section") or "")
        data = body.get("data")
        try:
            if section == "drop_rules" and isinstance(data, dict):
                cur = await SettingsService.get_drop_rules(session)
                cur.update(data)
                await SettingsService.set_value(session, "drop_rules", cur)
            elif section == "coin_gift" and isinstance(data, dict):
                for k in ("enabled", "min_amount", "daily_limit", "fee_percent"):
                    if k in data:
                        await CoinGiftService.set_field(session, k, data[k])
            elif section == "daily_bonus" and isinstance(data, dict):
                cur = await SettingsService.get_daily_config(session)
                cur.update({k: int(v) for k, v in data.items() if k in cur})
                await SettingsService.set_value(session, "daily_bonus", cur)
            elif section == "daily_card_enabled":
                await SettingsService.set_daily_card_enabled(session, bool(data))
            elif section == "referral" and isinstance(data, dict):
                await SettingsService.set_referral_config(
                    session,
                    inviter_coins=int(data.get("inviter_coins", 500)),
                    invitee_coins=int(data.get("invitee_coins", 250)),
                )
            elif section == "group_reward" and isinstance(data, dict):
                for k in ("enabled", "per_member", "per_member_coins", "flat_coins", "min_members", "give_epic_card"):
                    if k in data:
                        await SettingsService.set_group_reward_field(session, k, data[k])
            elif section == "welcome_bonus":
                await WelcomeBonusService.set_amount(session, int(data))
            elif section == "welcome_text":
                await SettingsService.set_value(session, "welcome_text", str(data or "")[:4000])
            elif section == "maintenance":
                enabled_val = bool(data.get("enabled")) if isinstance(data, dict) else bool(data)
                await SettingsService.set_value(session, "maintenance", {"enabled": enabled_val})
            elif section == "ranking_mode" and str(data) in {m.value for m in RankingMode}:
                await SettingsService.set_ranking_mode(session, str(data))
                RankingService.invalidate_cache()
            elif section == "bot_store" and isinstance(data, dict):
                cur = await SettingsService.get_bot_store_config(session)
                cur.update(data)
                await SettingsService.set_value(session, "bot_store_config", cur)
            elif section == "commissions" and isinstance(data, dict):
                cur = await SettingsService.get_commission_config(session)
                for k, v in data.items():
                    if isinstance(v, dict):
                        cur[k] = {**(cur.get(k) or {}), **v}
                await SettingsService.set_value(session, "commission_config", cur)
                if isinstance(data.get("coin_gift"), dict):
                    cg = await CoinGiftService.get_config(session)
                    cg["fee_percent"] = int(data["coin_gift"].get("percent", cg["fee_percent"])) if data["coin_gift"].get("enabled", True) else 0
                    await SettingsService.set_value(session, "coin_gift_config", cg)
            elif section == "card_level" and isinstance(data, dict):
                for k, v in data.items():
                    if k != "base_power":
                        await CardLevelService.set_config_value(session, k, v)
            elif section == "passive_income" and isinstance(data, dict):
                await PassiveIncomeService.set_config(session, **data)
            elif section == "battle" and isinstance(data, dict):
                await BattleService.set_config(session, **data)
            elif section == "games" and isinstance(data, dict):
                cur = await GameplayService.get_game_config(session)
                cur.update(data)
                await SettingsService.set_value(session, "game_config", cur)
            else:
                return web.json_response({"ok": False, "message": "Noma’lum sozlama bo‘limi."}, status=400)
            await AdminService.log_action(session, int(tg["id"]), "webapp_edit_settings", "settings", section, {})
            await session.commit()
            return web.json_response({"ok": True, "message": "Saqlandi ✅"})
        except (ValueError, TypeError) as exc:
            await session.rollback()
            return web.json_response({"ok": False, "message": str(exc)}, status=400)


async def admin_market(request: web.Request) -> web.Response:
    async with get_session() as session:
        if request.method == "GET":
            await _require_any_admin_permission(
                request,
                session,
                ("auction", "cards.botstore", "cards.event", "events"),
            )
            token = request.app[TOKEN_KEY]
            aucs, _ = await AuctionWishlistService.list_active_auctions(session, page=1, page_size=40)
            evts = await EventService.get_active_events(session)
            stores, _ = await BotStoreService.list_active_listings(session, page=1, page_size=40)
            lst_rows = (
                await session.execute(
                    select(CardListing, Card, User.first_name, User.username)
                    .join(Card, Card.id == CardListing.card_id)
                    .join(User, User.id == CardListing.seller_id)
                    .where(CardListing.status == "active")
                    .order_by(CardListing.id.desc())
                    .limit(40)
                )
            ).all()
            return web.json_response({
                "listings": [
                    {
                        "id": l.id, "card_id": c.id, "name": c.character_name, "rarity": c.rarity,
                        "img": f"/img/{c.id}?s={sign(c.id, token)}", "price": int(l.price),
                        "seller": f"@{un}" if un else fn,
                    }
                    for l, c, fn, un in lst_rows
                ],
                "auctions": [
                    {
                        "id": a.id, "card_id": c.id, "name": c.character_name, "rarity": c.rarity,
                        "img": f"/img/{c.id}?s={sign(c.id, token)}", "price": int(a.current_price),
                        "bids": int(a.bid_count or 0), "ends": ensure_utc(a.ends_at).isoformat(),
                    }
                    for a, c in aucs
                ],
                "events": [
                    {
                        "id": e.id, "card_id": c.id, "name": c.character_name, "rarity": c.rarity,
                        "img": f"/img/{c.id}?s={sign(c.id, token)}", "coins": e.price_coins, "stars": e.price_stars,
                        "sold": int(e.sold_count or 0), "total": int(e.total_copies or 0),
                        "ends": ensure_utc(e.ends_at).isoformat(),
                        "target": e.target_scope or "all",
                    }
                    for e, c in evts
                ],
                "store": [
                    {
                        "id": s.id, "card_id": c.id, "name": c.character_name, "rarity": c.rarity,
                        "img": f"/img/{c.id}?s={sign(c.id, token)}", "price": int(s.price_coins),
                        "level": int(s.card_level or 1),
                    }
                    for s, c in stores
                ],
            })
        body = await request.json()
        kind = str(body.get("kind") or "")
        action = str(body.get("action") or "")
        item_id = int(body.get("id") or 0)
        if kind == "listing":
            await _require_admin(request, session, "market.cancel")
            lst = await session.get(CardListing, item_id)
            if lst is None or lst.status != "active":
                return web.json_response({"ok": False, "message": "Faol e’lon topilmadi."}, status=404)
            from services.market_service import MarketService
            res = await MarketService.cancel_listing(session, item_id, lst.seller_id)
            if res.success:
                await session.commit()
                return web.json_response({"ok": True, "message": "E’lon bekor qilindi ✅"})
            await session.rollback()
            return web.json_response({"ok": False, "message": res.message}, status=400)
        if kind == "auction":
            await _require_admin(request, session, "auction.cancel" if action == "cancel" else "auction.edit")
            ok, msg = (
                await AuctionWishlistService.admin_cancel_auction(session, item_id)
                if action == "cancel"
                else await AuctionWishlistService.admin_finalize_auction(session, item_id)
            )
            if ok:
                await session.commit()
            else:
                await session.rollback()
            return web.json_response({"ok": ok, "message": msg})
        if kind == "event":
            await _require_admin(request, session, "events.stop")
            ok = await EventService.stop_event(session, item_id)
            await session.commit()
            return web.json_response({"ok": ok, "message": "Event to‘xtatildi." if ok else "Topilmadi."})
        if kind == "store":
            await _require_admin(request, session, "cards.botstore")
            ok = await BotStoreService.admin_remove_listing(session, item_id)
            await session.commit()
            return web.json_response({"ok": ok, "message": "Do‘kondan olindi." if ok else "Topilmadi."})
    return web.json_response({"ok": False, "message": "Noma’lum amal."}, status=400)


async def admin_groups(request: web.Request) -> web.Response:
    async with get_session() as session:
        await _require_admin(request, session, "groups")
        rows = (await session.execute(select(Group).order_by(Group.is_active.desc(), Group.id.desc()).limit(120))).scalars().all()
        token = request.app[TOKEN_KEY]
        return web.json_response({
            "groups": [
                {
                    "id": g.id,
                    "chat_id": g.telegram_chat_id,
                    "title": g.title or str(g.telegram_chat_id),
                    "username": g.username or "",
                    "members": int(g.member_count or 0),
                    "drop_enabled": bool(g.drop_enabled),
                    "auto_drop": bool(g.auto_drop_count),
                    "daily_limit": int(g.daily_drop_count or 0),
                    "blocked": bool(g.is_banned),
                    "active": bool(g.is_active and g.bot_status == "active"),
                    "avatar": f"/avatar/{g.telegram_chat_id}?s={sign(-g.telegram_chat_id, token)}",
                }
                for g in rows
            ]
        })


async def admin_group_action(request: web.Request) -> web.Response:
    gid = int(request.match_info["gid"])
    body = await request.json()
    action = str(body.get("action") or "")
    async with get_session() as session:
        action_permissions = {
            "toggle_drop": "groups.drop_settings",
            "toggle_auto": "groups.drop_settings",
            "set_limit": "groups.drop_settings",
            "drop_now": "groups.drop_now",
            "toggle_block": "groups.block",
        }
        needed = action_permissions.get(action, "groups")
        tg, _is_super, _perms = await _require_admin(request, session, needed)
        g = await session.get(Group, gid)
        if g is None:
            raise web.HTTPNotFound(text="Guruh topilmadi.")
        if action == "toggle_drop":
            g.drop_enabled = not bool(g.drop_enabled)
        elif action == "toggle_auto":
            g.auto_drop_count = not bool(g.auto_drop_count)
        elif action == "toggle_block":
            g.is_banned = not bool(g.is_banned)
        elif action == "set_limit":
            g.daily_drop_count = max(0, min(500, int(body.get("limit") or 0)))
            g.auto_drop_count = False
        elif action == "drop_now":
            ok, msg = await _dispatch_manual_drop(request.app[BOT_KEY], session, g, forced_card=None, admin_tg_id=int(tg["id"]))
            return web.json_response({"ok": ok, "message": msg})
        else:
            return web.json_response({"ok": False, "message": "Noma’lum amal."}, status=400)
        await AdminService.log_action(session, int(tg["id"]), f"webapp_grp_{action}", "group", str(gid), {})
        await session.commit()
        return web.json_response({"ok": True, "message": "Yangilandi ✅"})


async def admin_support(request: web.Request) -> web.Response:
    tid = int(request.match_info.get("tid", 0))
    async with get_session() as session:
        body = await request.json() if request.method == "POST" else {}
        action = str(body.get("action") or "")
        needed = "support.close" if action == "close" else ("support.reply" if "text" in body else "support")
        tg, _is_super, _perms = await _require_admin(request, session, needed)
        if request.method == "GET":
            if not tid:
                tickets = await CommunityService.list_tickets(session)
                return web.json_response({
                    "tickets": [
                        {
                            "id": t.id, "user_id": t.user_id, "subject": t.subject,
                            "status": t.status, "at": ensure_utc(t.created_at).isoformat() if t.created_at else "",
                        }
                        for t in tickets[:60]
                    ]
                })
            found = await CommunityService.get_ticket_with_messages(session, tid)
            if found is None:
                raise web.HTTPNotFound(text="Murojaat topilmadi.")
            ticket, msgs, u = found
            return web.json_response({
                "id": ticket.id,
                "subject": ticket.subject,
                "status": ticket.status,
                "user": {"id": u.id, "name": u.first_name, "username": u.username or ""} if u else None,
                "messages": [{"mine": m.sender_type == "admin", "text": m.body} for m in msgs[-50:]],
            })
        if body.get("action") == "close":
            ticket = await session.get(SupportTicket, tid)
            if ticket is None:
                raise web.HTTPNotFound(text="Murojaat topilmadi.")
            ticket.status = "closed"
            await AdminService.log_action(session, int(tg["id"]), "webapp_ticket_close", "ticket", str(tid), {})
            await session.commit()
            return web.json_response({"ok": True, "message": "Murojaat yopildi."})
        reply_text = str(body.get("text") or "").strip()[:2000]
        if len(reply_text) < 2:
            return web.json_response({"ok": False, "message": "Javob matnini yozing."}, status=400)
        ticket = await CommunityService.reply_ticket(session, tid, "admin", int(tg["id"]), reply_text)
        if ticket is None:
            await session.rollback()
            raise web.HTTPNotFound(text="Murojaat topilmadi.")
        user = await session.get(User, ticket.user_id)
        recv_tg = user.telegram_id if user else None
        subj = ticket.subject
        await session.commit()
        if recv_tg:
            try:
                await request.app[BOT_KEY].send_message(
                    recv_tg, f"💬 Murojaatingizga javob (#{tid} · {subj}):\n\n{reply_text}", parse_mode=None
                )
            except Exception:
                pass
        return web.json_response({"ok": True, "message": "Javob yuborildi ✅"})


async def admin_history(request: web.Request) -> web.Response:
    kind = request.query.get("kind", "actions")
    async with get_session() as session:
        await _require_admin(request, session, "history")
        if kind == "tx":
            rows = (
                await session.execute(
                    select(CoinTransaction, User.first_name, User.username)
                    .outerjoin(User, User.id == CoinTransaction.user_id)
                    .order_by(CoinTransaction.id.desc())
                    .limit(60)
                )
            ).all()
            return web.json_response({
                "items": [
                    {
                        "id": tx.id,
                        "user": f"@{un}" if un else (fn or str(tx.user_id)),
                        "type": tx.tx_type,
                        "amount": int(tx.amount or 0),
                        "desc": tx.description or "",
                        "at": ensure_utc(tx.created_at).isoformat() if tx.created_at else "",
                    }
                    for tx, fn, un in rows
                ]
            })
        rows = (await session.execute(select(AdminAction).order_by(AdminAction.id.desc()).limit(60))).scalars().all()
        return web.json_response({
            "items": [
                {
                    "id": a.id,
                    "admin_id": a.admin_telegram_id,
                    "action": a.action_type,
                    "target": f"{a.target_type}:{a.target_id or ''}",
                    "details": a.details or {},
                    "at": ensure_utc(a.created_at).isoformat() if a.created_at else "",
                }
                for a in rows
            ]
        })


async def admin_broadcast(request: web.Request) -> web.Response:
    try:
        body = await request.json()
        text = str(body.get("text") or "").strip()[:3500]
        target = str(body.get("target") or "all")
    except Exception:
        return web.json_response({"ok": False, "message": "Noto‘g‘ri xabar."}, status=400)
    if len(text) < 2:
        return web.json_response({"ok": False, "message": "Xabar matnini yozing."}, status=400)
    async with get_session() as session:
        tg, _is_super, _perms = await _require_admin(request, session, "message")
        conds = [User.is_banned.is_(False)]
        if target == "active":
            conds.append(User.last_activity >= utcnow() - timedelta(days=7))
        elif target == "vip":
            conds.append(User.vip_until > utcnow())
        tg_ids = [int(x) for (x,) in (await session.execute(select(User.telegram_id).where(*conds))).all()]
        await AdminService.log_action(session, int(tg["id"]), "webapp_broadcast", target, str(len(tg_ids)), {"preview": text[:120]})
        await session.commit()

    bot = request.app[BOT_KEY]

    async def _send_bg():
        sent = 0
        for uid in tg_ids:
            try:
                await bot.send_message(uid, text, parse_mode=None)
                sent += 1
            except Exception:
                pass
            await asyncio.sleep(0.05)
        logger.info("WebApp broadcast completed: %s/%s", sent, len(tg_ids))

    spawn(_send_bg())
    return web.json_response({"ok": True, "queued": len(tg_ids), "message": f"{len(tg_ids)} ta foydalanuvchiga yuborish boshlandi ✅"})


def register_admin_routes(app: web.Application, bot, token: str) -> None:
    app[BOT_KEY] = bot
    app[TOKEN_KEY] = token
    app.add_routes([
        web.get("/api/admin/me", admin_me),
        web.get("/api/admin/dashboard", admin_dashboard),
        web.get("/api/admin/meta-suggest", admin_meta_suggest),
        web.post("/api/admin/check-dups", admin_check_dups),
        web.post("/api/admin/upload", admin_upload),
        web.post("/api/admin/upload/cleanup", admin_upload_cleanup),
        web.get("/api/admin/cards", admin_cards_list),
        web.post("/api/admin/cards", admin_card_create),
        web.post("/api/admin/cards/batch", admin_cards_batch),
        web.post("/api/admin/cards/bulk", admin_cards_bulk),
        web.post("/api/admin/events/batch", admin_events_batch),
        web.get(r"/api/admin/cards/{card_id:\d+}", admin_card_detail),
        web.put(r"/api/admin/cards/{card_id:\d+}", admin_card_update),
        web.post(r"/api/admin/cards/{card_id:\d+}/duplicate", admin_card_duplicate),
        web.post(r"/api/admin/cards/{card_id:\d+}/delete", admin_card_delete),
        web.post(r"/api/admin/cards/{card_id:\d+}/restore", admin_card_restore),
        web.post(r"/api/admin/cards/{card_id:\d+}/give", admin_card_give),
        web.post(r"/api/admin/cards/{card_id:\d+}/event", admin_card_event),
        web.post(r"/api/admin/cards/{card_id:\d+}/auction", admin_card_auction),
        web.post(r"/api/admin/cards/{card_id:\d+}/store", admin_card_store),
        web.post(r"/api/admin/cards/{card_id:\d+}/drop", admin_card_drop),
        web.get("/api/admin/users", admin_users_list),
        web.post(r"/api/admin/users/{uid:\d+}/action", admin_user_action),
        web.get("/api/admin/ranks", admin_ranks),
        web.post("/api/admin/ranks", admin_ranks),
        web.get("/api/admin/settings", admin_settings),
        web.post("/api/admin/settings", admin_settings),
        web.get("/api/admin/market", admin_market),
        web.post("/api/admin/market/action", admin_market),
        web.get("/api/admin/groups", admin_groups),
        web.post(r"/api/admin/groups/{gid:\d+}/action", admin_group_action),
        web.get("/api/admin/support", admin_support),
        web.get(r"/api/admin/support/{tid:\d+}", admin_support),
        web.post(r"/api/admin/support/{tid:\d+}", admin_support),
        web.get("/api/admin/history", admin_history),
        web.post("/api/admin/broadcast", admin_broadcast),
    ])
