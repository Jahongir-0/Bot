"""KANAL VA JAMOA MARKAZI: shaxsiy kanallar/guruhlar, avtomatik e'lonlar, kunlik top, obuna bonusi, manba statistikasi.

Hamma sozlama `hub_config` kaliti ostida saqlanadi (migratsiya shart emas). Kanal/guruhlar ro'yxati cheksiz:
admin istagancha shaxsiy kanal va guruh qo'sha oladi.
"""
from __future__ import annotations

import asyncio
import html
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.base import utcnow
from models.card import Card
from models.group import Group
from models.schedule import ActiveDrop
from models.transaction import CoinTransaction
from models.user import User
from models.user_card import UserCard
from services.settings_service import SettingsService
from utils.formatting import esc, fmt_coins, get_rarity_meta, mline

logger = logging.getLogger(__name__)

CFG_KEY = "hub_config"
TASHKENT = timezone(timedelta(hours=5))
DEFAULT_CFG: Dict[str, Any] = {
    "channels": [],              # [{"id": -100.., "title": "...", "username": "..."}]
    "groups": [],                # rasmiy (shaxsiy) guruhlar, shu formatda
    "announce_events": True,     # event ochilganda kanalga e'lon
    "announce_auctions": True,   # auksion ochilganda / tugaganda kanalga e'lon
    "daily_top": True,           # kun oxirida top-10 foydalanuvchi va top-10 guruh
    "daily_top_time": "23:30",   # Toshkent vaqti
    "last_daily_top": "",        # oxirgi yuborilgan kun (takrorlanmasligi uchun)
    "sub_bonus_enabled": True,   # kanal a'zolari uchun passiv daromad bonusi
    "sub_bonus_pct": 10,
    "group_daily_bonus_pct": 20, # rasmiy guruh orqali olingan kunlik bonusga qo'shimcha (%)
    "official_rank_mults": {},   # rasmiy guruhdagi rank ehtimollari: {"5": 0.05, ...} (bo'sh = umumiy sozlama)
    "scoped": {},                # {"event:12": True, "auction:5": True} — faqat rasmiy guruh a'zolari uchun
    "event_scope_default": False,    # yangi eventlar faqat rasmiy guruh a'zolari uchun
    "auction_scope_default": False,  # yangi auksionlar faqat rasmiy guruh a'zolari uchun
    "announced_auctions": [],    # natijasi e'lon qilingan auksionlar
    "quiz_reward": 300,
    "tournament_enabled": True,
    "tournament_prizes": [1000, 500, 250],
    "last_tournament": "",
    "polls": {},                 # {"<chat>:<msg>": {"closes": iso, "question": "...", "chat": id, "msg": id}}
    "quizzes": {},               # {"<chat>:<msg>": {"answers": [...], "reward": n, "status": "open", "question": "..."}}
}

_MEMBER_CACHE: Dict[Tuple[int, int], Tuple[float, bool]] = {}
_bot: Optional[Bot] = None
_bot_username: Optional[str] = None


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class HubService:
    # ------------------------------------------------------------------ sozlamalar
    @staticmethod
    def bind_bot(bot: Bot) -> None:
        global _bot
        _bot = bot

    @staticmethod
    def get_bot() -> Optional[Bot]:
        return _bot

    @staticmethod
    async def get_config(session: AsyncSession) -> Dict[str, Any]:
        cfg = {k: (list(v) if isinstance(v, list) else dict(v) if isinstance(v, dict) else v) for k, v in DEFAULT_CFG.items()}
        stored = await SettingsService.get_value(session, CFG_KEY, None)
        if isinstance(stored, dict):
            for k in DEFAULT_CFG:
                if k in stored:
                    cfg[k] = stored[k]
        for k in ("channels", "groups", "announced_auctions", "tournament_prizes"):
            if not isinstance(cfg.get(k), list):
                cfg[k] = list(DEFAULT_CFG[k])
        for k in ("official_rank_mults", "scoped", "polls", "quizzes"):
            if not isinstance(cfg.get(k), dict):
                cfg[k] = {}
        return cfg

    @staticmethod
    async def save_config(session: AsyncSession, cfg: Dict[str, Any]) -> None:
        await SettingsService.set_value(session, CFG_KEY, cfg)

    @staticmethod
    async def update(session: AsyncSession, **fields) -> Dict[str, Any]:
        cfg = await HubService.get_config(session)
        cfg.update(fields)
        await HubService.save_config(session, cfg)
        return cfg

    @staticmethod
    def chat_ids(cfg: Dict[str, Any], kind: str) -> List[int]:
        return [int(c["id"]) for c in cfg.get(kind, []) if c.get("id")]

    @staticmethod
    async def quiz_comments_ready(bot: Bot, channels: List[Dict[str, Any]]) -> Tuple[bool, str]:
        """Viktorina izohlari uchun kanal muhokama guruhi va bot huquqlarini tekshiradi."""
        try:
            bot_id = (await bot.get_me()).id
        except TelegramAPIError as exc:
            logger.warning("Viktorina izohlari uchun botni tekshirib bo'lmadi: %s", exc)
            return False, "Bot huquqini tekshirib bo‘lmadi. Keyinroq qayta urinib ko‘ring."

        for channel in channels:
            channel_id = channel.get("id")
            label = str(channel.get("title") or channel_id or "kanal")
            try:
                channel_chat = await bot.get_chat(int(channel_id))
            except (TelegramAPIError, TypeError, ValueError) as exc:
                logger.warning("Viktorina kanali tekshirilmadi (%s): %s", label, exc)
                return False, f"{label}: kanalni tekshirib bo‘lmadi."

            discussion_id = channel_chat.linked_chat_id
            if discussion_id is None:
                return False, f"{label}: kanalga muhokama guruhini ulang va izohlarni oching."

            try:
                discussion = await bot.get_chat(discussion_id)
                member = await bot.get_chat_member(discussion_id, bot_id)
            except TelegramAPIError as exc:
                logger.warning("Viktorina izoh guruhi tekshirilmadi (%s): %s", label, exc)
                return False, f"{label}: botni izoh guruhiga administrator qilib qo‘shing."

            if discussion.type not in ("group", "supergroup"):
                return False, f"{label}: bog‘langan muhokama guruhi yaroqsiz."
            if member.status not in ("administrator", "creator"):
                return False, f"{label}: botni izoh guruhiga administrator qilib qo‘shing."
            permissions = discussion.permissions
            if permissions and permissions.can_send_messages is False:
                return False, f"{label}: izoh guruhida xabar yozishga ruxsat bering."

        return True, ""

    # ------------------------------------------------------------------ kanal/guruh qo'shish
    @staticmethod
    async def add_chat(session: AsyncSession, bot: Bot, kind: str, ref: str) -> Tuple[bool, str]:
        """kind: 'channels' | 'groups'. ref: @username yoki chat ID. Bot u yerda bo'lishi (kanalda admin) shart."""
        ref = (ref or "").strip()
        if not ref:
            return False, "Bo‘sh qiymat."
        target: Any = int(ref) if ref.lstrip("-").isdigit() else (ref if ref.startswith("@") else f"@{ref.lstrip('/').split('/')[-1]}")
        try:
            chat = await bot.get_chat(target)
        except Exception as exc:
            return False, f"Topilmadi: {str(exc)[:80]}. Bot shu {'kanal' if kind == 'channels' else 'guruh'}da bo‘lishi kerak."
        if kind == "channels" and chat.type != "channel":
            return False, "Bu kanal emas."
        if kind == "groups" and chat.type not in ("group", "supergroup"):
            return False, "Bu guruh emas."
        try:
            me = await bot.get_me()
            m = await bot.get_chat_member(chat.id, me.id)
            if kind == "channels" and m.status not in ("administrator", "creator"):
                return False, "Botni kanalda ADMIN qiling (xabar yuborish huquqi bilan), keyin qayta urinib ko‘ring."
        except Exception as exc:
            return False, f"Botning huquqini tekshirib bo‘lmadi: {str(exc)[:80]}"
        cfg = await HubService.get_config(session)
        if any(int(c["id"]) == int(chat.id) for c in cfg[kind]):
            return False, "Allaqachon qo‘shilgan."
        cfg[kind].append({"id": int(chat.id), "title": chat.title or str(chat.id), "username": chat.username or ""})
        await HubService.save_config(session, cfg)
        return True, chat.title or str(chat.id)

    @staticmethod
    async def remove_chat(session: AsyncSession, kind: str, chat_id: int) -> None:
        cfg = await HubService.get_config(session)
        cfg[kind] = [c for c in cfg[kind] if int(c["id"]) != int(chat_id)]
        await HubService.save_config(session, cfg)

    @staticmethod
    async def is_official_group(session: AsyncSession, chat_id: int) -> bool:
        cfg = await HubService.get_config(session)
        return int(chat_id) in HubService.chat_ids(cfg, "groups")

    @staticmethod
    async def official_mults(session: AsyncSession, base: Dict[int, float]) -> Dict[int, float]:
        """Rasmiy guruh uchun alohida rank ehtimollari (umumiy sozlama ustiga yoziladi)."""
        cfg = await HubService.get_config(session)
        out = dict(base)
        for k, v in (cfg.get("official_rank_mults") or {}).items():
            try:
                out[int(k)] = max(0.0, float(v))
            except (TypeError, ValueError):
                continue
        return out

    # ------------------------------------------------------------------ havolalar
    @staticmethod
    async def link(payload: str = "") -> str:
        global _bot_username
        if _bot_username is None and _bot is not None:
            _bot_username = (await _bot.get_me()).username
        base = f"https://t.me/{_bot_username}" if _bot_username else "https://t.me"
        return f"{base}?start={payload}" if payload else base

    @staticmethod
    async def button_row(label: str, payload: str) -> List[InlineKeyboardButton]:
        return [InlineKeyboardButton(text=label, url=await HubService.link(f"src_{payload}"))]

    # ------------------------------------------------------------------ kanalga yuborish
    @staticmethod
    async def send_to_chat(
        bot: Bot, chat_id: int, text: str, photo: Optional[str] = None, markup: Optional[InlineKeyboardMarkup] = None
    ):
        for attempt in range(3):
            try:
                if photo:
                    try:
                        return await bot.send_photo(chat_id, photo=photo, caption=text[:1020], reply_markup=markup)
                    except TelegramRetryAfter:
                        raise
                    except Exception as exc:
                        logger.debug("Rasm bilan yuborilmadi (%s): %s — matn bilan", chat_id, exc)
                return await bot.send_message(chat_id, text[:4000], reply_markup=markup, disable_web_page_preview=True)
            except TelegramRetryAfter as exc:
                if attempt < 2:
                    await asyncio.sleep(float(exc.retry_after) + 0.5)
                else:
                    logger.warning("Kanalga yuborish limiti %s: %s", chat_id, exc)
            except Exception as exc:
                logger.warning("Kanalga yuborib bo'lmadi %s: %s", chat_id, exc)
                return None
        return None

    @staticmethod
    async def post_to_channels(
        text: str,
        photo: Optional[str] = None,
        markup: Optional[InlineKeyboardMarkup] = None,
        extra_chats: Optional[List[int]] = None,
        only_chat: Optional[int] = None,
        raise_on_failure: bool = False,
    ) -> List[Tuple[int, int]]:
        bot = _bot
        if bot is None:
            if raise_on_failure:
                raise RuntimeError("Kanal uchun bot ulanmagan")
            return []
        from database.session import get_session

        async with get_session() as session:
            cfg = await HubService.get_config(session)
        targets = [only_chat] if only_chat else HubService.chat_ids(cfg, "channels")
        targets = list(targets) + [c for c in (extra_chats or []) if c not in targets]
        sent: List[Tuple[int, int]] = []
        failures = 0
        for cid in targets:
            msg = await HubService.send_to_chat(bot, cid, text, photo, markup)
            if msg is not None:
                sent.append((cid, msg.message_id))
            else:
                failures += 1
            await asyncio.sleep(0.05)
        if failures and raise_on_failure:
            raise RuntimeError(f"{failures} ta kanal/guruhga yuborib bo'lmadi")
        return sent

    @staticmethod
    async def mark_new(kind: str, obj_id: int, official: bool = False) -> None:
        """Yangi event/auksion yaratilganda: standart doira (faqat rasmiy guruh) belgisini qo'yadi va e'lon qiladi."""
        from database.session import get_session

        try:
            await asyncio.sleep(2)
            async with get_session() as session:
                cfg = await HubService.get_config(session)
                if (official or cfg.get(f"{kind}_scope_default")) and cfg["groups"]:
                    cfg["scoped"][f"{kind}:{obj_id}"] = True
                    if len(cfg["scoped"]) > 500:
                        for k in list(cfg["scoped"].keys())[:250]:
                            cfg["scoped"].pop(k, None)
                    await HubService.save_config(session, cfg)
                    await session.commit()
            if kind == "event":
                await HubService.announce_event(obj_id)
            else:
                await HubService.announce_auction(obj_id)
        except Exception:
            logger.exception("Kanal e'loni yuborilmadi (%s %s)", kind, obj_id)
            if kind == "event":
                raise

    # ------------------------------------------------------------------ e'lonlar: event / auksion
    @staticmethod
    def _bar(done: int, total: int, width: int = 10) -> str:
        total = max(1, total)
        fill = max(0, min(width, round(width * done / total)))
        return "▰" * fill + "▱" * (width - fill)

    @staticmethod
    async def announce_event(event_id: int) -> None:
        from database.session import get_session
        from models.limited_event import LimitedEvent

        await asyncio.sleep(3)  # tranzaksiya yakunlansin
        async with get_session() as session:
            cfg = await HubService.get_config(session)
            ev = await session.get(LimitedEvent, event_id)
            card = await session.get(Card, ev.card_id) if ev else None
        if ev is None or card is None:
            return
        target = str(ev.target_scope or "all").lower()
        scoped = bool(cfg.get("scoped", {}).get(f"event:{event_id}"))
        if target not in ("channel", "groups", "users", "all", "official"):
            return
        if target == "official" and not scoped and not cfg.get("groups"):
            return
        if target != "official":
            scoped = False
        meta = get_rarity_meta(card.rarity)
        price = []
        if ev.price_coins:
            price.append(f"💰 <b>{fmt_coins(ev.price_coins)}</b> 🪙")
        if ev.price_stars:
            price.append(f"⭐ <b>{fmt_coins(ev.price_stars)}</b> Stars")
        ends = _aware(ev.ends_at).astimezone(TASHKENT).strftime("%d.%m %H:%M")
        text = (
            f"{meta.emoji}━━━━━━━━━━━━━━{meta.emoji}\n"
            "🎁 <b>YANGI EVENT!</b>\n\n"
            f"🎴 <b>{esc(card.character_name)}</b>\n"
            f"{mline(card.anime_name, meta.emoji + ' <b>' + esc(meta.name) + '</b>')}\n\n"
            "<blockquote>"
            f"💎 Narx: {' · '.join(price) or '—'}\n"
            f"📦 Nusxalar: <b>{ev.total_copies}</b> ta (cheklangan!)\n"
            f"⏳ Tugaydi: <b>{ends}</b> (Toshkent)"
            "</blockquote>\n"
            + ("\n🔒 <b>Rasmiy hamjamiyat e’loni.</b>\n" if scoped else "\n")
            + "⚡ Ulgurib qoling — nusxalar tez tugaydi!\n"
            f"{meta.emoji}━━━━━━━━━━━━━━{meta.emoji}"
        )
        rows = [await HubService.button_row("🎁 Botda olish", "ch_event")]
        official = HubService.chat_ids(cfg, "groups")
        if scoped and official:
            tg_url = None
            g = cfg["groups"][0]
            if g.get("username"):
                tg_url = f"https://t.me/{g['username']}"
            if tg_url:
                rows.append([InlineKeyboardButton(text="👥 Guruhga qo‘shilish", url=tg_url)])
        markup = InlineKeyboardMarkup(inline_keyboard=rows)
        from utils.tg_helpers import card_image_ref

        photo = card_image_ref(card)
        await HubService.post_to_channels(
            text, photo, markup, extra_chats=official if scoped else None, raise_on_failure=True
        )

    @staticmethod
    async def announce_auction(auction_id: int) -> None:
        from database.session import get_session
        from models.v2_features import Auction

        await asyncio.sleep(3)
        async with get_session() as session:
            cfg = await HubService.get_config(session)
            scoped = bool(cfg.get("scoped", {}).get(f"auction:{auction_id}"))
            if not cfg["announce_auctions"] and not scoped:
                return
            auc = await session.get(Auction, auction_id)
            card = await session.get(Card, auc.card_id) if auc else None
        if auc is None or card is None:
            return
        if auc.seller_user_id is not None:
            return  # foydalanuvchi qo'ygan auksion kanalga tashlanmaydi: faqat admin paneldan qo'shilganlar
        meta = get_rarity_meta(card.rarity)
        ends = _aware(auc.ends_at).astimezone(TASHKENT).strftime("%d.%m %H:%M")
        text = (
            f"{meta.emoji}━━━━━━━━━━━━━━{meta.emoji}\n"
            "🔨 <b>YANGI AUKSION!</b>\n\n"
            f"🎴 <b>{esc(card.character_name)}</b> · Lvl {auc.card_level}\n"
            f"{mline(card.anime_name, meta.emoji + ' <b>' + esc(meta.name) + '</b>')}\n\n"
            "<blockquote>"
            f"💰 Boshlang‘ich narx: <b>{fmt_coins(auc.start_price)}</b> 🪙\n"
            f"📈 Minimal qadam: <b>{fmt_coins(auc.min_step)}</b> 🪙\n"
            f"⏳ Tugaydi: <b>{ends}</b> (Toshkent)"
            "</blockquote>\n"
            + ("\n🔒 <b>Faqat rasmiy guruh a’zolari uchun!</b>\n" if scoped else "\n")
            + "🏆 Eng yuqori taklif bergan yutadi!\n"
            f"{meta.emoji}━━━━━━━━━━━━━━{meta.emoji}"
        )
        rows = [await HubService.button_row("🔨 Stavka qo‘yish", "ch_auction")]
        official = HubService.chat_ids(cfg, "groups")
        markup = InlineKeyboardMarkup(inline_keyboard=rows)
        from utils.tg_helpers import card_image_ref

        await HubService.post_to_channels(
            text, card_image_ref(card), markup, extra_chats=official if (scoped or cfg["announce_auctions"]) else None
        )

    @staticmethod
    async def announce_auction_results() -> int:
        """Yaqinda tugagan auksionlar natijasini kanalga e'lon qiladi (har biri bir martadan)."""
        from database.session import get_session
        from models.v2_features import Auction

        done = 0
        async with get_session() as session:
            cfg = await HubService.get_config(session)
            if not cfg["announce_auctions"]:
                return 0
            since = utcnow() - timedelta(minutes=30)
            rows = (
                await session.execute(
                    select(Auction).where(Auction.finalized.is_(True), Auction.ends_at >= since, Auction.bid_count > 0, Auction.seller_user_id.is_(None))
                )
            ).scalars().all()
            announced = list(cfg["announced_auctions"])
            for auc in rows:
                if auc.id in announced:
                    continue
                card = await session.get(Card, auc.card_id)
                winner = await session.get(User, auc.highest_bidder_id) if auc.highest_bidder_id else None
                if card is None or winner is None:
                    announced.append(auc.id)
                    continue
                meta = get_rarity_meta(card.rarity)
                text = (
                    f"{meta.emoji}━━━━━━━━━━━━━━{meta.emoji}\n"
                    "🏁 <b>AUKSION YAKUNLANDI!</b>\n\n"
                    f"🎴 <b>{esc(card.character_name)}</b> · {meta.emoji} {esc(meta.name)}\n"
                    f"🏆 G‘olib: <b>{esc(winner.display_name)}</b>\n"
                    f"💰 Yakuniy narx: <b>{fmt_coins(auc.current_price)}</b> 🪙 ({auc.bid_count} ta stavka)\n"
                    f"{meta.emoji}━━━━━━━━━━━━━━{meta.emoji}"
                )
                from utils.tg_helpers import card_image_ref

                markup = InlineKeyboardMarkup(inline_keyboard=[await HubService.button_row("🔨 Keyingi auksionlar", "ch_auc_end")])
                await HubService.post_to_channels(text, card_image_ref(card), markup, extra_chats=HubService.chat_ids(cfg, "groups"))
                announced.append(auc.id)
                done += 1
            cfg["announced_auctions"] = announced[-300:]
            await HubService.save_config(session, cfg)
            await session.commit()
        return done

    # ------------------------------------------------------------------ kunlik top
    @staticmethod
    def day_bounds(day: Optional[datetime] = None) -> Tuple[datetime, datetime, str]:
        """Toshkent kunining [boshi, oxiri) UTC da va kun belgisi."""
        now = (day or utcnow()).astimezone(TASHKENT)
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return start.astimezone(timezone.utc), (start + timedelta(days=1)).astimezone(timezone.utc), start.date().isoformat()

    @staticmethod
    async def compute_daily_top(session: AsyncSession, start: datetime, end: datetime, limit: int = 10) -> Dict[str, list]:
        from services.admin_service import AdminService

        excluded = set(await AdminService.get_excluded_admin_user_ids(session))
        pts: Dict[int, Dict[str, int]] = {}

        def add(uid: int, key: str, n: int) -> None:
            pts.setdefault(uid, {}).setdefault(key, 0)
            pts[uid][key] += int(n)

        for uid, n in (
            await session.execute(
                select(UserCard.user_id, func.count(UserCard.id)).where(UserCard.created_at >= start, UserCard.created_at < end).group_by(UserCard.user_id)
            )
        ).all():
            add(uid, "cards", n)
        trade_types = ("market_buy", "market_sell", "offer_accepted_sale", "auction_win", "auction_sale", "paid_transfer_buy", "paid_transfer_sell")
        for uid, n in (
            await session.execute(
                select(CoinTransaction.user_id, func.count(CoinTransaction.id))
                .where(CoinTransaction.created_at >= start, CoinTransaction.created_at < end, CoinTransaction.tx_type.in_(trade_types))
                .group_by(CoinTransaction.user_id)
            )
        ).all():
            add(uid, "trades", n)
        for uid, n in (
            await session.execute(
                select(Group.added_by_user_id, func.count(Group.id))
                .where(Group.created_at >= start, Group.created_at < end, Group.added_by_user_id.is_not(None), Group.is_active.is_(True))
                .group_by(Group.added_by_user_id)
            )
        ).all():
            add(uid, "groups", n)
        scored = []
        for uid, d in pts.items():
            if uid in excluded:
                continue
            score = d.get("cards", 0) * 2 + d.get("trades", 0) * 3 + d.get("groups", 0) * 10
            scored.append((score, uid, d))
        scored.sort(key=lambda x: -x[0])
        top = scored[:limit]
        users = {
            u.id: u
            for u in (await session.execute(select(User).where(User.id.in_([u for _s, u, _d in top] or [0]), User.is_banned.is_(False)))).scalars().all()
        }
        users_top = [(users[uid], score, d) for score, uid, d in top if uid in users]

        # Guruhlar: shu kuni kartalari ko'p olingan faol guruhlar
        g_rows = (
            await session.execute(
                select(
                    ActiveDrop.group_id,
                    func.count(ActiveDrop.id),
                    func.count(func.distinct(ActiveDrop.claimed_by_user_id)),
                )
                .where(ActiveDrop.is_claimed.is_(True), ActiveDrop.claimed_at >= start, ActiveDrop.claimed_at < end)
                .group_by(ActiveDrop.group_id)
            )
        ).all()
        g_scored = sorted(((int(c) * 3 + int(u) * 2, gid, int(c), int(u)) for gid, c, u in g_rows), key=lambda x: -x[0])[:limit]
        groups = {
            g.id: g for g in (await session.execute(select(Group).where(Group.id.in_([g for _s, g, _c, _u in g_scored] or [0]), Group.is_banned.is_(False), Group.is_active.is_(True)))).scalars().all()
        }
        groups_top = [(groups[gid], score, claims, uniq) for score, gid, claims, uniq in g_scored if gid in groups]
        return {"users": users_top, "groups": groups_top}

    @staticmethod
    def format_daily_top(day_label: str, top: Dict[str, list]) -> str:
        medals = ["🥇", "🥈", "🥉"]

        def mk(i: int) -> str:
            return medals[i] if i < 3 else f"<b>{i + 1}.</b>"

        lines = [
            "🏆━━━━━━━━━━━━━━🏆",
            f"📅 <b>KUNLIK REYTING</b> — {html.escape(day_label)}",
            "🏆━━━━━━━━━━━━━━🏆",
            "",
            "👑 <b>ENG FAOL FOYDALANUVCHILAR</b>",
        ]
        if top["users"]:
            for i, (u, score, d) in enumerate(top["users"]):
                parts = []
                if d.get("cards"):
                    parts.append(f"🎴{d['cards']}")
                if d.get("trades"):
                    parts.append(f"🤝{d['trades']}")
                if d.get("groups"):
                    parts.append(f"🏘{d['groups']}")
                lines.append(f"{mk(i)} {esc(u.display_name)} — <b>{score}</b> ball  <i>{' '.join(parts)}</i>")
        else:
            lines.append("<i>Bugun faollik bo‘lmadi</i>")
        lines += ["", "🏘 <b>ENG FAOL GURUHLAR</b>"]
        if top["groups"]:
            for i, (g, score, claims, uniq) in enumerate(top["groups"]):
                name = f"@{g.username}" if g.username else esc(g.title[:30])
                lines.append(f"{mk(i)} {name} — <b>{score}</b> ball  <i>🎴{claims} · 👥{uniq}</i>")
        else:
            lines.append("<i>Bugun faol guruh bo‘lmadi</i>")
        lines += [
            "",
            "<blockquote>📊 Ball: karta olish ×2 · savdo ×3 · guruh qo‘shish ×10\n"
            "Guruh: olingan karta ×3 · faol o‘yinchi ×2</blockquote>",
            "🔥 Ertangi reytingda siz ham bo‘ling!",
        ]
        return "\n".join(lines)

    @staticmethod
    async def run_daily_top(force: bool = False) -> bool:
        """Scheduler chaqiradi: belgilangan vaqtda (Toshkent) kunlik top kanalga yuboriladi (kuniga bir marta)."""
        from database.session import get_session

        bot = _bot
        if bot is None:
            return False
        async with get_session() as session:
            cfg = await HubService.get_config(session)
            if not cfg["channels"] and not force:
                return False
            if not cfg["daily_top"] and not force:
                return False
            now_t = utcnow().astimezone(TASHKENT)
            start, end, label = HubService.day_bounds()
            if not force:
                try:
                    hh, mm = (int(x) for x in str(cfg["daily_top_time"]).split(":"))
                except Exception:
                    hh, mm = 23, 30
                if cfg["last_daily_top"] == label or (now_t.hour, now_t.minute) < (hh, mm):
                    return False
            top = await HubService.compute_daily_top(session, start, end)
            cfg["last_daily_top"] = label
            await HubService.save_config(session, cfg)
            await session.commit()
        text = HubService.format_daily_top(label, top)
        markup = InlineKeyboardMarkup(inline_keyboard=[await HubService.button_row("🎴 Botda o‘ynash", "ch_daily_top")])
        await HubService.post_to_channels(text, None, markup)
        return True

    # ------------------------------------------------------------------ obuna bonusi (real vaqt)
    @staticmethod
    async def is_member(bot: Bot, chat_id: int, tg_id: int, max_age: float = 45.0) -> Optional[bool]:
        key = (chat_id, tg_id)
        hit = _MEMBER_CACHE.get(key)
        now = time.monotonic()
        if hit and now - hit[0] < max_age:
            return hit[1]
        try:
            m = await bot.get_chat_member(chat_id, tg_id)
        except Exception as exc:
            logger.debug("get_chat_member(%s,%s): %s", chat_id, tg_id, exc)
            return None
        ok = m.status in ("member", "administrator", "creator") or (m.status == "restricted" and getattr(m, "is_member", False))
        _MEMBER_CACHE[key] = (now, ok)
        if len(_MEMBER_CACHE) > 5000:
            _MEMBER_CACHE.clear()
        return ok

    @staticmethod
    async def membership_since(session: AsyncSession, bot: Optional[Bot], user: User, cfg: Optional[Dict[str, Any]] = None) -> Optional[datetime]:
        """Foydalanuvchi kanallardan biriga HOZIR a'zo bo'lsa — a'zolik boshlangan paytni qaytaradi.
        Chiqib ketsa yozuv o'chadi, qayta kirsa vaqt YANGIDAN boshlanadi (retroaktiv bonus yo'q)."""
        cfg = cfg or await HubService.get_config(session)
        if bot is None or not cfg["sub_bonus_enabled"] or not cfg["channels"]:
            return None
        member = False
        for cid in HubService.chat_ids(cfg, "channels"):
            r = await HubService.is_member(bot, cid, user.telegram_id)
            if r:
                member = True
                break
            if r is None:  # Telegram javob bermadi: oldingi holatni saqlaymiz
                st = user.stats if isinstance(user.stats, dict) else {}
                since = (st.get("sub") or {}).get("since")
                if since:
                    return _aware(datetime.fromisoformat(since))
        st = dict(user.stats) if isinstance(user.stats, dict) else {}
        sub = dict(st.get("sub") or {})
        if member:
            if not sub.get("since"):
                sub["since"] = utcnow().isoformat()
                st["sub"] = sub
                user.stats = st
            return _aware(datetime.fromisoformat(sub["since"]))
        if sub.get("since"):
            st.pop("sub", None)
            user.stats = st
        return None

    # ------------------------------------------------------------------ manba statistikasi
    @staticmethod
    def record_source(user: User, tag: str) -> bool:
        """Yangi foydalanuvchi qaysi havola orqali kelganini eslab qoladi (faqat bir marta)."""
        tag = (tag or "").strip()[:40]
        if not tag:
            return False
        st = dict(user.stats) if isinstance(user.stats, dict) else {}
        if st.get("src"):
            return False
        st["src"] = tag
        user.stats = st
        return True

    @staticmethod
    async def source_stats(session: AsyncSession) -> List[Tuple[str, int, int]]:
        """[(manba, jami, 7 kun)] — ko'p kelgani birinchi."""
        week = utcnow() - timedelta(days=7)
        rows = (await session.execute(select(User.stats, User.created_at).where(User.stats.is_not(None)))).all()
        total: Dict[str, int] = {}
        recent: Dict[str, int] = {}
        for stats, created in rows:
            tag = (stats or {}).get("src") if isinstance(stats, dict) else None
            if not tag:
                continue
            total[tag] = total.get(tag, 0) + 1
            if created and _aware(created) >= week:
                recent[tag] = recent.get(tag, 0) + 1
        return sorted(((t, n, recent.get(t, 0)) for t, n in total.items()), key=lambda x: -x[1])

    # ------------------------------------------------------------------ doirasi cheklangan (faqat rasmiy guruh) event/auksion
    @staticmethod
    async def scope_allows(session: AsyncSession, bot: Bot, tg_id: int, kind: str, obj_id: int) -> Tuple[bool, str]:
        cfg = await HubService.get_config(session)
        if not cfg.get("scoped", {}).get(f"{kind}:{obj_id}"):
            return True, ""
        groups = cfg["groups"]
        if not groups:
            return True, ""
        for cid in HubService.chat_ids(cfg, "groups"):
            if await HubService.is_member(bot, cid, tg_id):
                return True, ""
        g = groups[0]
        link = f"https://t.me/{g['username']}" if g.get("username") else ""
        return False, "🔒 Bu faqat rasmiy guruh a’zolari uchun." + (f" Qo‘shiling: {link}" if link else "")


    # ------------------------------------------------------------------ haftalik turnir
    @staticmethod
    async def run_tournament(force: bool = False) -> bool:
        """Yakshanba kechqurun (22:00 Toshkent) jang turniri g'oliblari: haftalik g'alabalar bo'yicha top-3."""
        from database.session import get_session
        from services.battle_service import week_key
        from services.user_service import UserService

        bot = _bot
        if bot is None:
            return False
        now_t = utcnow().astimezone(TASHKENT)
        wk = week_key()
        async with get_session() as session:
            cfg = await HubService.get_config(session)
            if not cfg["tournament_enabled"] and not force:
                return False
            if cfg["last_tournament"] == wk:
                return False  # bir haftaning sovrini faqat bir marta to'lanadi (qo'lda bosilsa ham)
            if not force and (now_t.weekday() != 6 or now_t.hour < 22):
                return False
            users = (await session.execute(select(User).where(User.stats.is_not(None), User.is_banned.is_(False)).limit(20000))).scalars().all()
            ranked = []
            for u in users:
                b = (u.stats or {}).get("battle") if isinstance(u.stats, dict) else None
                if isinstance(b, dict) and b.get("week") == wk and int(b.get("week_wins", 0)) > 0:
                    ranked.append((int(b["week_wins"]), u))
            ranked.sort(key=lambda x: -x[0])
            prizes = [int(x) for x in cfg["tournament_prizes"]][:3]
            winners = ranked[: len(prizes)]
            for (wins, u), prize in zip(winners, prizes):
                if prize > 0:
                    await UserService.credit_coins(session, u.id, prize, "battle_reward", "Haftalik jang turniri sovrini", meta={"week": wk, "wins": wins})
            cfg["last_tournament"] = wk
            await HubService.save_config(session, cfg)
            await session.commit()
            result = [(u.display_name, u.telegram_id, wins, prize) for (wins, u), prize in zip(winners, prizes)]
        medals = ["🥇", "🥈", "🥉"]
        lines = ["🏆━━━━━━━━━━━━━━🏆", f"⚔️ <b>HAFTALIK JANG TURNIRI</b> — {wk}", "🏆━━━━━━━━━━━━━━🏆", ""]
        if result:
            for i, (name, _tg, wins, prize) in enumerate(result):
                lines.append(f"{medals[i]} <b>{esc(name)}</b> — {wins} g‘alaba · sovrin <b>{fmt_coins(prize)}</b> 🪙")
        else:
            lines.append("<i>Bu hafta hech kim jang qilmadi.</i>")
        lines += ["", "🔥 Yangi hafta boshlandi — turnirda qatnashing: ⚔️ Jang!"]
        markup = InlineKeyboardMarkup(inline_keyboard=[await HubService.button_row("⚔️ Jangga kirish", "ch_tournament")])
        await HubService.post_to_channels("\n".join(lines), None, markup, extra_chats=None)
        for name, tg, wins, prize in result:
            try:
                await bot.send_message(tg, f"🏆 Haftalik turnirda g‘olib bo‘ldingiz! {wins} g‘alaba · sovrin <b>+{fmt_coins(prize)}</b> 🪙")
            except Exception:
                pass
        return True

    # ------------------------------------------------------------------ so'rovnoma (poll) yopish
    @staticmethod
    async def close_due_polls() -> int:
        from database.session import get_session

        bot = _bot
        if bot is None:
            return 0
        closed = 0
        async with get_session() as session:
            cfg = await HubService.get_config(session)
            polls = dict(cfg["polls"])
            for key, info in list(polls.items()):
                try:
                    if _aware(datetime.fromisoformat(info["closes"])) > utcnow():
                        continue
                    poll = await bot.stop_poll(int(info["chat"]), int(info["msg"]))
                except Exception as exc:
                    logger.debug("Poll yopilmadi %s: %s", key, exc)
                    polls.pop(key, None)
                    continue
                total = max(1, int(poll.total_voter_count))
                rows = sorted(poll.options, key=lambda o: -o.voter_count)
                lines = ["📊━━━━━━━━━━━━━━📊", f"🗳 <b>SO‘ROVNOMA NATIJASI</b>\n{esc(poll.question)}", ""]
                for i, o in enumerate(rows):
                    pct = round(o.voter_count * 100 / total)
                    lines.append(f"{'🏆' if i == 0 else '▫️'} {esc(o.text)} — <b>{o.voter_count}</b> ovoz ({pct}%) {HubService._bar(o.voter_count, total)}")
                lines += ["", f"👥 Jami ovoz: <b>{poll.total_voter_count}</b>"]
                await HubService.post_to_channels("\n".join(lines), None, None, only_chat=int(info["chat"]))
                polls.pop(key, None)
                closed += 1
            cfg["polls"] = polls
            await HubService.save_config(session, cfg)
            await session.commit()
        return closed
