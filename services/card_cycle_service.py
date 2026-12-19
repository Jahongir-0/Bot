"""Karta nusxalari aylanishi: ishlatilgan nusxani bo'shatish, qayta faollashtirish, eski tashlanmagan dropni qaytarish.

Qoidalar:
- Karta nusxalari soni rank bo'yicha: Basic 6 · Elita 5 · Epic 4 · Legend 3 · Mythic 2 · Divine 1 · Eternal 1.
- Foydalanuvchi kartani BOTGA SOTSA yoki BIRLASHTIRSA (nusxa «bot hisobiga» ketadi) — tashlash o'rni bo'shaydi.
  Kimgadir sotsa / sovg'a qilsa — nusxa aylanishda qolgani uchun hech narsa o'zgarmaydi.
- Karta hech kimda qolmasa (hammasi bot hisobiga ketgan) — karta yangidek qayta faol bo'ladi
  (guruhga tushadi, birlashtirish mukofotida chiqadi). Bu admin ishlatgan (ADMIN_USED/event/auksion) kartalarga ham tegishli.
- Admin kartani biror narsaga ishlatsa (userga berish, event, auksion, bot do'koni) — qolgan nusxalar
  tashlanmaydi va birlashtirishda chiqmaydi (ADMIN_USED), toki karta butunlay aylanishdan chiqib ketguncha.
- Sovrin (PRIZE) va Eternal kartalar hech qachon avtomatik faollashmaydi.
- Guruhga tashlangan, lekin 7 kun hech kim olmagan karta xabari o'chiriladi va tashlash o'rni qaytadi.
- Shu qoidalar joriy qilinguncha «egasiz qolib ketgan» eski kartalarga TEGILMAYDI: ular faqat yangi hodisa
  (shu kartaning nusxasi bot hisobiga ketishi) bo'lganda qayta faollashadi.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Optional

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from models.base import utcnow
from models.card import Card
from models.schedule import ActiveDrop
from models.user_card import UserCard
from models.v2_features import Auction, BotStoreListing
from services.settings_service import SettingsService
from utils.constants import get_rarity_meta

logger = logging.getLogger(__name__)

ADMIN_USED = "ADMIN_USED"
UNCLAIMED_DAYS = 7
COPY_LIMITS = {"basic": 6, "elita": 5, "epic": 4, "legend": 3, "mythic": 2, "divine": 1, "eternal": 1}
LIMITS_FLAG = "copy_limits_v2_applied"
_PROTECTED = ("PRIZE",)


def _is_eternal(card: Card) -> bool:
    return str(card.rarity or "").strip().lower() == "eternal"


class CardCycleService:
    # ------------------------------------------------------------------ admin ishlatdi
    @staticmethod
    def mark_admin_used(card: Optional[Card]) -> None:
        """Admin kartani userga berdi / event, auksion, bot do'koniga qo'ydi: qolgan nusxalar tashlanmaydi."""
        if card is None or card.card_state in _PROTECTED or _is_eternal(card):
            return
        card.card_state = ADMIN_USED
        card.is_available = False

    # ------------------------------------------------------------------ nusxa bot hisobiga ketdi
    @staticmethod
    async def _in_active_use(session: AsyncSession, card_id: int) -> bool:
        from models.limited_event import LimitedEvent

        ev = (await session.execute(select(LimitedEvent.id).where(LimitedEvent.card_id == card_id, LimitedEvent.status == "active").limit(1))).first()
        if ev:
            return True
        au = (
            await session.execute(
                select(Auction.id).where(Auction.card_id == card_id, Auction.seller_user_id.is_(None), Auction.finalized.is_(False)).limit(1)
            )
        ).first()
        if au:
            return True
        bs = (
            await session.execute(
                select(BotStoreListing.id).where(BotStoreListing.card_id == card_id, BotStoreListing.source == "admin", BotStoreListing.status == "active").limit(1)
            )
        ).first()
        return bool(bs)

    @staticmethod
    async def reactivate(session: AsyncSession, card: Card) -> None:
        """Karta yangi qo'shilgandek qayta faol: nusxalar rank bo'yicha, guruhga tushadi, birlashtirishda chiqadi."""
        rcfg = await SettingsService.get_rarity_config(session)
        meta = get_rarity_meta(card.rarity)
        limit = int((rcfg.get(card.rarity) or {}).get("drops", meta.default_drop_limit) or meta.default_drop_limit)
        card.dropped_count = 0
        if getattr(card, "event_category_id", None) is not None:
            # Event turiga mansub karta hech qachon oddiy guruh dropiga aylanmaydi
            card.is_event_card = True
            card.drop_weight = 0
            card.is_available = True
            card.card_state = "AVAILABLE"
            return
        card.is_event_card = False
        card.limited_copies = None
        card.drop_limit = max(1, limit)
        if int(card.drop_weight or 0) <= 0:
            card.drop_weight = max(1, int(meta.default_drop_weight or 50))
        card.is_available = True
        card.card_state = "AVAILABLE"

    @staticmethod
    async def release_copy(session: AsyncSession, card_id: int) -> None:
        """Bitta nusxa BOT HISOBIGA ketdi (botga sotildi / birlashtirishda sarflandi / admin olib qo'ydi).
        Chaqirishdan OLDIN foydalanuvchi nusxasi o'chirilgan va flush qilingan bo'lishi kerak."""
        card = await session.get(Card, card_id)
        if card is None or card.is_deleted or card.card_state in _PROTECTED or _is_eternal(card):
            return
        circulating = int((await session.execute(select(func.count(UserCard.id)).where(UserCard.card_id == card_id))).scalar_one() or 0)
        if circulating == 0:
            if await CardCycleService._in_active_use(session, card_id):
                return
            await CardCycleService.reactivate(session, card)
            return
        if card.card_state == ADMIN_USED or card.is_event_card:
            return  # admin ishlatgan karta: hali aylanishda nusxalar bor — qayta tashlanmaydi
        card.dropped_count = max(0, int(card.dropped_count or 0) - 1)
        if not card.is_deleted and card.dropped_count < card.drop_limit:
            card.is_available = True
            card.card_state = "AVAILABLE"

    # ------------------------------------------------------------------ 7 kun olinmagan drop
    @staticmethod
    async def expire_old_drops(bot, session: AsyncSession, limit: int = 150) -> int:
        """7 kun olinmagan drop xabarini o'chiradi va tashlash o'rnini qaytaradi."""
        cutoff = utcnow() - timedelta(days=UNCLAIMED_DAYS)
        rows = (
            await session.execute(
                select(ActiveDrop)
                .where(ActiveDrop.is_claimed.is_(False), ActiveDrop.expired_at.is_(None), ActiveDrop.created_at <= cutoff)
                .order_by(ActiveDrop.id.asc())
                .limit(limit)
            )
        ).scalars().all()
        if not rows:
            return 0
        now = utcnow()
        for d in rows:
            d.expired_at = now
            card = await session.get(Card, d.card_id)
            if card is None or card.is_deleted or card.card_state in _PROTECTED or card.card_state == ADMIN_USED or card.is_event_card:
                continue
            card.dropped_count = max(0, int(card.dropped_count or 0) - 1)
            if card.dropped_count < card.drop_limit:
                card.is_available = True
                card.card_state = "AVAILABLE"
        await session.flush()

        async def _del(d: ActiveDrop) -> None:
            if d.telegram_message_id:
                try:
                    await bot.delete_message(d.telegram_chat_id, int(d.telegram_message_id))
                except Exception:
                    pass

        sem = asyncio.Semaphore(5)

        async def _guard(d: ActiveDrop) -> None:
            async with sem:
                await _del(d)
                await asyncio.sleep(0.05)

        await asyncio.gather(*[_guard(d) for d in rows])
        return len(rows)

    # ------------------------------------------------------------------ bir martalik: nusxa limitlarini yangilash
    @staticmethod
    async def apply_copy_limits_once(session: AsyncSession) -> bool:
        """Rank bo'yicha nusxalar sonini (6/5/4/3/2/1/1) bir marta qo'llaydi: sozlamalar va mavjud kartalar.
        Egasiz qolib ketgan eski kartalarga (tashlangan, lekin hozir hech kimda yo'q) TEGILMAYDI."""
        if await SettingsService.get_value(session, LIMITS_FLAG, False):
            return False
        from services.gameplay_service import GameplayService

        ranks = await GameplayService.get_rank_definitions(session)
        for r in ranks:
            lim = COPY_LIMITS.get(str(r.get("name", "")).strip().lower())
            if lim:
                r["drop_limit"] = lim
        await SettingsService.set_value(session, "rank_definitions", ranks)
        rcfg = await SettingsService.get_rarity_config(session)
        for name, lim in COPY_LIMITS.items():
            for key in list(rcfg.keys()):
                if key.strip().lower() == name:
                    rcfg[key] = dict(rcfg[key], drops=lim)
        await SettingsService.set_value(session, "rarity_config", rcfg)

        owned = select(UserCard.card_id).distinct()
        for name, lim in COPY_LIMITS.items():
            await session.execute(
                update(Card)
                .where(
                    func.lower(Card.rarity) == name,
                    Card.is_deleted.is_(False),
                    Card.is_event_card.is_(False),
                    Card.card_state.not_in(["PRIZE", ADMIN_USED]),
                    Card.drop_limit > 0,
                    Card.drop_limit < lim,
                    # egasiz qolib ketgan eski kartalar tegilmaydi
                    (Card.dropped_count == 0) | Card.id.in_(owned),
                )
                .values(drop_limit=lim)
            )
        await SettingsService.set_value(session, LIMITS_FLAG, True)
        logger.info("Nusxalar soni rank bo'yicha yangilandi: %s", COPY_LIMITS)
        return True
