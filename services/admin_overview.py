"""Admin bo'lim oynalari uchun jonli ko'rsatkichlar (har biri yengil COUNT/SUM so'rovlari)."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import get_settings
from models.admin import AdminAction
from models.card import Card
from models.group import Group
from models.market import CardListing
from models.schedule import ActiveDrop
from models.user import User
from models.v2_features import Auction, CardSuggestion, ScheduledMessage, Season, SecurityIncident, SupportTicket
from services.settings_service import SettingsService

logger = logging.getLogger(__name__)


def _today_start() -> datetime:
    """Bugunning boshi (bot vaqt mintaqasida), UTC ko'rinishida."""
    local = datetime.now(ZoneInfo(get_settings().timezone))
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


async def _count(session: AsyncSession, column, *where) -> int:
    return int(await session.scalar(select(func.count(column)).where(*where)) or 0)


async def section_stats(session: AsyncSession, key: str) -> list[str]:
    """Bo'lim sarlavhasi ostiga chiqadigan qatorlar. Xato bo'lsa bo'sh (menyu baribir ochiladi)."""
    try:
        return await _collect(session, key, _today_start())
    except Exception:
        logger.warning("Bo'lim ko'rsatkichlari olinmadi: %s", key, exc_info=True)
        return []


async def _collect(session: AsyncSession, key: str, today: datetime) -> list[str]:
    if key == "card_master":
        total = await _count(session, Card.id, Card.is_deleted.is_(False))
        new = await _count(session, Card.id, Card.is_deleted.is_(False), Card.created_at >= today)
        removed = await _count(session, Card.id, Card.is_deleted.is_(True))
        ideas = await _count(session, CardSuggestion.id, CardSuggestion.status == "pending")
        return [f"🎴 Jami: <b>{total:,}</b> · bugun qo‘shildi: <b>{new:,}</b>",
                f"♻️ O‘chirilgan: <b>{removed:,}</b> · 💡 kutayotgan taklif: <b>{ideas:,}</b>"]
    if key == "drop_architect":
        groups = await _count(session, Group.id, Group.is_active.is_(True), Group.drop_enabled.is_(True))
        drops = await _count(session, ActiveDrop.id, ActiveDrop.created_at >= today)
        claimed = await _count(session, ActiveDrop.id, ActiveDrop.created_at >= today, ActiveDrop.is_claimed.is_(True))
        return [f"👥 Drop yoqilgan guruhlar: <b>{groups:,}</b>",
                f"📡 Bugun tashlandi: <b>{drops:,}</b> · olindi: <b>{claimed:,}</b>"]
    if key == "economist":
        coins = int(await session.scalar(select(func.coalesce(func.sum(User.coins), 0))) or 0)
        listings = await _count(session, CardListing.id, CardListing.status == "active")
        auctions = await _count(session, Auction.id, Auction.status == "active")
        return [f"🪙 Foydalanuvchilardagi coin: <b>{coins:,}</b>",
                f"🛒 Faol e’lon: <b>{listings:,}</b> · 🔨 auksion: <b>{auctions:,}</b>"]
    if key == "game_master":
        season = (await session.execute(select(Season).where(Season.status == "active").limit(1))).scalars().first()
        if season is None:
            return ["🏆 Faol mavsum yo‘q"]
        return [f"🏆 Mavsum tugashi: <b>{season.ends_at:%d.%m.%Y}</b>"]
    if key == "user_warden":
        users = await _count(session, User.id)
        new = await _count(session, User.id, User.created_at >= today)
        banned = await _count(session, User.id, User.is_banned.is_(True))
        groups = await _count(session, Group.id, Group.is_active.is_(True))
        return [f"👤 Foydalanuvchi: <b>{users:,}</b> · bugun yangi: <b>{new:,}</b>",
                f"🏘 Faol guruh: <b>{groups:,}</b> · 🚫 bloklangan: <b>{banned:,}</b>"]
    if key == "support_envoy":
        tickets = await _count(session, SupportTicket.id, SupportTicket.status == "open")
        return [f"💬 Javob kutayotgan murojaat: <b>{tickets:,}</b>"]
    if key == "analyst":
        actions = await _count(session, AdminAction.id, AdminAction.created_at >= today)
        return [f"📋 Bugungi admin amallari: <b>{actions:,}</b>"]
    if key == "boss":
        incidents = await _count(session, SecurityIncident.id, SecurityIncident.is_resolved.is_(False))
        maint = await SettingsService.get_value(session, "maintenance", {"enabled": False})
        state = "🔴 yoqilgan" if isinstance(maint, dict) and maint.get("enabled") else "🟢 o‘chiq"
        return [f"🛠 Texnik rejim: <b>{state}</b>", f"🔐 Ochiq hodisa: <b>{incidents:,}</b>"]
    if key == "event_director":
        events = await _count(session, ActiveDrop.id, ActiveDrop.created_at >= today, ActiveDrop.is_claimed.is_(False))
        return [f"🎁 Bugun kutayotgan drop: <b>{events:,}</b>"]
    if key == "group_guardian":
        active = await _count(session, Group.id, Group.is_active.is_(True))
        return [f"🏘 Faol guruh: <b>{active:,}</b>"]
    if key == "fraud_hunter":
        banned = await _count(session, User.id, User.is_banned.is_(True))
        return [f"🚫 Bloklangan foydalanuvchi: <b>{banned:,}</b>"]
    if key == "community_manager":
        planned = await _count(session, ScheduledMessage.id, ScheduledMessage.status == "pending")
        return [f"🗓 Rejalashtirilgan xabar: <b>{planned:,}</b>"]
    if key == "merchant":
        listings = await _count(session, CardListing.id, CardListing.status == "active")
        auctions = await _count(session, Auction.id, Auction.status == "active")
        return [f"🛒 Faol e’lon: <b>{listings:,}</b> · 🔨 auksion: <b>{auctions:,}</b>"]
    return []
