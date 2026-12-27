"""Bonus obuna: kanalga/guruhga/havolaga obuna bo'lgan foydalanuvchiga BIR MARTA coin beriladi.

Iqtisodiyotni himoya qilish:
- har bir kanal uchun coin faqat 1 marta (chiqib qayta kirsa ham qaytmaydi) — (telegram_id, kanal) bo'yicha unikal yozuv;
- admin belgilagan summa 5 000 dan oshmaydi, kunlik umumiy chegara bor (standart 2 000 coin/kun);
- Telegram API tekshira olmaydigan havolalar (Instagram/YouTube) uchun havola ochilgach 20 soniya kutish talab qilinadi.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.base import ensure_utc, utcnow
from models.bonus_sub import BonusSubClaim
from models.transaction import CoinTransaction
from models.user import User
from models.v2_features import ForcedChannel
from services.community_service import CommunityService
from services.settings_service import SettingsService
from services.user_service import UserService

logger = logging.getLogger(__name__)

MAX_REWARD = 5000
DEFAULT_DAILY_CAP = 2000
EXTERNAL_WAIT_SEC = 20
KIND_LABELS = {
    "telegram": "📢 Telegram kanal",
    "group": "👥 Telegram guruh",
    "join_request": "📨 Telegram kanal (so‘rov bilan)",
    "external": "🔗 Havola",
    "instagram": "📸 Instagram",
    "youtube": "▶️ YouTube",
    "tiktok": "🎵 TikTok",
}


def kind_label(ch: ForcedChannel) -> str:
    if ch.channel_type == "external":
        return KIND_LABELS.get(ch.link_kind or "", KIND_LABELS["external"])
    return KIND_LABELS.get(ch.channel_type, "📢 Kanal")


def channel_url(ch: ForcedChannel) -> Optional[str]:
    if ch.invite_link:
        return ch.invite_link
    if ch.username:
        return f"https://t.me/{ch.username.lstrip('@')}"
    return None


class BonusSubService:
    @staticmethod
    async def daily_cap(session: AsyncSession) -> int:
        return int(await SettingsService.get_value(session, "bonus_sub_daily_cap", DEFAULT_DAILY_CAP) or DEFAULT_DAILY_CAP)

    @staticmethod
    async def _still_valid(bot, ch: ForcedChannel) -> bool:
        """Muddati o'tgan yoki obunachi limitiga yetgan bonus kanal o'chiriladi."""
        now = utcnow()
        if ch.sub_mode == "daily" and ch.expires_at and ensure_utc(ch.expires_at) <= now:
            ch.is_active = False
            return False
        if ch.sub_mode == "subscribers" and ch.target_subscribers:
            await CommunityService.live_subscriber_count(bot, ch)
            if ch.current_subscribers >= ch.target_subscribers:
                ch.is_active = False
                return False
        return True

    @staticmethod
    async def available(session: AsyncSession, bot, tg_id: int) -> List[ForcedChannel]:
        """Foydalanuvchi hali coin olmagan faol bonus kanallar (olinganlari ro'yxatda KO'RINMAYDI)."""
        claimed = set(
            (
                await session.execute(
                    select(BonusSubClaim.channel_id).where(BonusSubClaim.telegram_id == tg_id, BonusSubClaim.status == "claimed")
                )
            ).scalars().all()
        )
        out: List[ForcedChannel] = []
        for ch in await CommunityService.list_channels(session, active_only=True, purpose="bonus"):
            if ch.id in claimed or ch.bonus_coins <= 0:
                continue
            if not await BonusSubService._still_valid(bot, ch):
                continue
            out.append(ch)
        await session.flush()
        return out

    @staticmethod
    async def mark_opened(session: AsyncSession, tg_id: int, ch: ForcedChannel) -> None:
        row = (
            await session.execute(select(BonusSubClaim).where(BonusSubClaim.telegram_id == tg_id, BonusSubClaim.channel_id == ch.id))
        ).scalar_one_or_none()
        if row is None:
            session.add(BonusSubClaim(telegram_id=tg_id, channel_id=ch.id, status="opened", coins=0))
            await session.flush()

    @staticmethod
    async def mark_join_request(session: AsyncSession, tg_id: int, chat_id: int) -> None:
        ch = (
            await session.execute(select(ForcedChannel).where(ForcedChannel.chat_id == chat_id, ForcedChannel.purpose == "bonus"))
        ).scalar_one_or_none()
        if ch is None:
            return
        row = (
            await session.execute(select(BonusSubClaim).where(BonusSubClaim.telegram_id == tg_id, BonusSubClaim.channel_id == ch.id))
        ).scalar_one_or_none()
        if row is None:
            session.add(BonusSubClaim(telegram_id=tg_id, channel_id=ch.id, status="requested", coins=0))
        elif row.status == "opened":
            row.status = "requested"
        await session.flush()

    @staticmethod
    async def _is_member(bot, ch: ForcedChannel, tg_id: int) -> Optional[bool]:
        try:
            m = await bot.get_chat_member(ch.chat_id, tg_id)
        except Exception as exc:
            logger.debug("bonus obuna tekshiruvi (%s): %s", ch.chat_id, exc)
            return None
        status = getattr(m, "status", "left")
        if status in ("left", "kicked"):
            return False
        if status == "restricted":
            return bool(getattr(m, "is_member", True))
        return True

    @staticmethod
    async def claim(session: AsyncSession, bot, user: User, channel_id: int) -> Tuple[bool, str, int]:
        """(muvaffaqiyat, xabar, berilgan coin)."""
        ch = await session.get(ForcedChannel, channel_id)
        if ch is None or ch.purpose != "bonus" or not ch.is_active:
            return False, "Bu bonus topshirig‘i endi mavjud emas.", 0
        tg_id = int(user.telegram_id)
        row = (
            await session.execute(select(BonusSubClaim).where(BonusSubClaim.telegram_id == tg_id, BonusSubClaim.channel_id == ch.id))
        ).scalar_one_or_none()
        if row is not None and row.status == "claimed":
            return False, "Siz bu bonusni allaqachon olgansiz (bir marta beriladi).", 0
        if not await BonusSubService._still_valid(bot, ch):
            return False, "Bu bonus muddati tugadi.", 0

        # --- obunani tekshirish (turiga qarab)
        if ch.channel_type == "external":
            if row is None or (utcnow() - ensure_utc(row.created_at)).total_seconds() < EXTERNAL_WAIT_SEC:
                return False, f"Avval havolani oching va obuna bo‘ling, so‘ng {EXTERNAL_WAIT_SEC} soniyadan keyin «Tekshirish»ni bosing.", 0
        elif ch.channel_type == "join_request":
            member = await BonusSubService._is_member(bot, ch, tg_id)
            if not (member or (row is not None and row.status == "requested")):
                return False, "Kanalga qo‘shilish so‘rovi topilmadi. Havola orqali «So‘rov yuborish»ni bosing.", 0
        else:
            member = await BonusSubService._is_member(bot, ch, tg_id)
            if member is None:
                return False, "Obunani tekshirib bo‘lmadi. Birozdan keyin qayta urinib ko‘ring.", 0
            if not member:
                return False, "Siz hali obuna bo‘lmagansiz. Obuna bo‘lib, qayta tekshiring.", 0

        reward = min(MAX_REWARD, int(ch.bonus_coins))
        # --- shu foydalanuvchining parallel so'rovlari navbatga qo'yiladi, holat qayta o'qiladi
        await UserService.lock_user(session, user.id)
        row = (
            await session.execute(
                select(BonusSubClaim)
                .where(BonusSubClaim.telegram_id == tg_id, BonusSubClaim.channel_id == ch.id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if row is not None and row.status == "claimed":
            return False, "Siz bu bonusni allaqachon olgansiz (bir marta beriladi).", 0
        # --- kunlik umumiy chegara
        cap = await BonusSubService.daily_cap(session)
        since = utcnow() - timedelta(hours=24)
        got = int(
            (
                await session.execute(
                    select(func.coalesce(func.sum(CoinTransaction.amount), 0)).where(
                        CoinTransaction.user_id == user.id, CoinTransaction.tx_type == "sub_bonus", CoinTransaction.created_at >= since
                    )
                )
            ).scalar_one()
            or 0
        )
        if cap > 0 and got + reward > cap:
            return False, f"Bugungi obuna bonusi chegarasiga yetdingiz ({cap:,} 🪙). Ertaga davom eting!", 0

        if row is None:
            row = BonusSubClaim(telegram_id=tg_id, channel_id=ch.id, status="claimed", coins=reward, claimed_at=utcnow())
            session.add(row)
        else:
            row.status, row.coins, row.claimed_at = "claimed", reward, utcnow()
        await session.flush()
        await UserService.credit_coins(
            session=session,
            user_id=user.id,
            amount=reward,
            tx_type="sub_bonus",
            description=f"Obuna bonusi: {ch.title[:60]}",
            reference_id=f"subbonus:{tg_id}:{ch.id}",
        )
        return True, f"🎉 Obuna tasdiqlandi! +{reward:,} 🪙", reward

    @staticmethod
    async def claim_counts(session: AsyncSession) -> dict:
        rows = (
            await session.execute(
                select(BonusSubClaim.channel_id, func.count(BonusSubClaim.id)).where(BonusSubClaim.status == "claimed").group_by(BonusSubClaim.channel_id)
            )
        ).all()
        return {int(c): int(n) for c, n in rows}
