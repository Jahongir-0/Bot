import hashlib
import hmac
import logging
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import List, Optional, Tuple

from sqlalchemy import exists, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import get_settings
from models.base import ensure_utc, utcnow
from models.card import Card
from models.limited_event import EventPurchase, LimitedEvent
from models.user import User
from models.user_card import UserCard
from services.user_service import InsufficientCoinsError, UserService
from utils.constants import EVENT_DURATION_HOURS

logger = logging.getLogger(__name__)

MAX_EVENT_COPIES = 100_000
OWN_MSG = "Bu kartadan sizda allaqachon bor — bir xil kartadan faqat bitta nusxa olish mumkin."
EVENT_TARGET_SCOPES = {"groups", "users", "all", "channel", "none", "official"}


@dataclass
class EventResult:
    success: bool
    message: str
    code: str = ""  # ok | owned | sold_out | ended | no_price | funds | invalid | duplicate | refund
    event: Optional[LimitedEvent] = None
    card: Optional[Card] = None


@dataclass
class BatchEventResult:
    success: bool
    message: str
    events: List[LimitedEvent]
    cards: List[Card]


def _sign(order_uid: str, telegram_user_id: int, stars: int) -> str:
    secret = get_settings().stars_payment_secret.encode("utf-8")
    sig = hmac.new(secret, f"evt:{order_uid}:{telegram_user_id}:{stars}".encode("utf-8"), hashlib.sha256).hexdigest()[:16]
    return f"evt:{order_uid}:{sig}"


def verify_payload(payload: str, telegram_user_id: int, stars: int) -> Optional[str]:
    parts = (payload or "").split(":")
    if len(parts) != 3 or parts[0] != "evt":
        return None
    if hmac.compare_digest(payload, _sign(parts[1], telegram_user_id, stars)):
        return parts[1]
    return None


def is_event_payload(payload: str) -> bool:
    return (payload or "").startswith("evt:")


def and_all(conds):
    from sqlalchemy import and_

    return and_(*conds)


class EventService:
    # ------------------------------------------------------------------
    # Admin: nomzod kartalar va event yaratish
    # ------------------------------------------------------------------
    @staticmethod
    def _candidate_conditions(mode: str = "", allow_special: bool = False):
        """Event uchun yaroqli kartalar.

        mode: "" — oddiy rankdagi (tashlanmagan, egasiz) kartalar; "ev" — barcha event-tur kartalari;
              "cat<ID>" — bitta event turi kartalari; "sp" — maxsus/Eternal kartalar (faqat bosh admin).
        """
        from sqlalchemy import and_, or_

        has_owner = exists().where(UserCard.card_id == Card.id)
        in_active_event = exists().where(LimitedEvent.card_id == Card.id, LimitedEvent.status == "active")
        normal = and_(
            Card.is_available.is_(True), Card.is_deleted.is_(False), Card.is_event_card.is_(False),
            Card.dropped_count == 0, Card.drop_limit > 0, ~has_owner,
        )
        event_cards = and_(Card.event_category_id.is_not(None), Card.is_deleted.is_(False), ~in_active_event)
        special = and_(
            Card.is_deleted.is_(False), Card.is_event_card.is_(False), ~has_owner, ~in_active_event,
            or_(Card.card_state == "PRIZE", func.lower(Card.rarity) == "eternal"),
        )
        if mode.startswith("cat") and mode[3:].isdigit():
            return [event_cards, Card.event_category_id == int(mode[3:])]
        if mode == "ev":
            return [event_cards]
        if mode == "sp" and allow_special:
            return [special]
        if mode.startswith("rank-"):
            rarity = mode.split("-", 1)[1].strip().lower()
            if rarity == "event":
                return [event_cards]
            return [normal, func.lower(Card.rarity) == rarity]
        return [normal]

    @staticmethod
    async def get_candidate(session: AsyncSession, card_id: int, allow_special: bool = False) -> Optional[Card]:
        """Karta (qaysi ro'yxatdan bo'lmasin) eventga yaroqlimi?"""
        from sqlalchemy import or_

        parts = [and_all(EventService._candidate_conditions("")), and_all(EventService._candidate_conditions("ev"))]
        if allow_special:
            parts.append(and_all(EventService._candidate_conditions("sp", True)))
        return (await session.execute(select(Card).where(Card.id == card_id, or_(*parts)))).scalar_one_or_none()

    @staticmethod
    async def list_candidates(session: AsyncSession, page: int = 1, page_size: int = 6, mode: str = "", allow_special: bool = False) -> Tuple[List[Card], int]:
        """Event uchun nomzod kartalar (rejim bo'yicha)."""
        conds = EventService._candidate_conditions(mode, allow_special)
        total = (await session.execute(select(func.count(Card.id)).where(*conds))).scalar_one()
        rows = (
            await session.execute(
                select(Card)
                .where(*conds)
                .order_by(Card.anime_name.asc(), Card.character_name.asc(), Card.id.asc())
                .offset((max(1, page) - 1) * page_size)
                .limit(page_size)
            )
        ).scalars().all()
        return list(rows), int(total or 0)

    @staticmethod
    async def create_event(
        session: AsyncSession,
        admin_telegram_id: int,
        card_id: int,
        total_copies: int,
        price_coins: Optional[int],
        price_stars: Optional[int],
        hours: int = EVENT_DURATION_HOURS,
        allow_special: bool = False,
        target_scope: str = "all",
    ) -> EventResult:
        target_scope = str(target_scope or "all").lower()
        if target_scope not in EVENT_TARGET_SCOPES:
            return EventResult(False, "E’lon manzili noto‘g‘ri.", "invalid")
        if not (1 <= int(total_copies) <= MAX_EVENT_COPIES):
            return EventResult(False, f"Nusxa soni 1 dan {MAX_EVENT_COPIES:,} gacha bo‘lishi kerak.", "invalid")
        if not (1 <= int(hours) <= 720):
            return EventResult(False, "Event davomiyligi 1 dan 720 soatgacha (30 kun) bo‘lishi kerak.", "invalid")
        if not price_coins and not price_stars:
            return EventResult(False, "Kamida bitta narx (coin yoki Stars) belgilanishi kerak.", "no_price")

        card = await EventService.get_candidate(session, card_id, allow_special)
        if card is None:
            return EventResult(False, "Bu karta endi event uchun yaroqsiz (tashlangan yoki kimdadir bor).", "invalid")

        now = utcnow()
        if str(card.rarity or "").lower() == "eternal" or card.card_state == "PRIZE":
            # Bosh admin maxsus/Eternal kartani eventga qo'ydi: ommaviy bo'lishiga ruxsat belgisi
            card.metadata_json = {**(card.metadata_json or {}), "allow_public": True}
            if card.card_state == "PRIZE":
                card.card_state = "EVENT"
        card.is_event_card = True
        card.limited_copies = int(total_copies)
        card.drop_limit = 0
        card.drop_weight = 0
        _sale = int(price_coins or 0)
        if _sale <= 0 and price_stars:  # faqat Stars narxi: Stars tarifidagi coin qiymati olinadi
            from services.card_level_service import CardLevelService
            from services.settings_service import SettingsService

            _sale = CardLevelService.stars_to_coins(int(price_stars), await SettingsService.get_stars_packages(session))
        if _sale > 0:  # event boshlanganda berilgan qiymat: botga sotishda va kuchda ham shu qiymat
            card.metadata_json = {**(card.metadata_json or {}), "sale_value": _sale}
            card.base_value = _sale
        event = LimitedEvent(
            card_id=card.id,
            total_copies=int(total_copies),
            sold_count=0,
            price_coins=int(price_coins) if price_coins else None,
            price_stars=int(price_stars) if price_stars else None,
            starts_at=now,
            ends_at=now + timedelta(hours=int(hours)),
            status="active",
            created_by_tg_id=admin_telegram_id,
            card_level=max(1, int(getattr(card, "preset_level", 1) or 1)),
            target_scope=target_scope,
        )
        session.add(event)
        await session.flush()
        from services.auction_wishlist_service import AuctionWishlistService

        await AuctionWishlistService.notify_wishlist_watchers(
            session,
            card.id,
            "event",
            f"🎯 {card.character_name} limitli Eventga qo‘yildi! /event orqali ko‘ring.",
        )
        return EventResult(True, "Event yaratildi.", "ok", event=event, card=card)

    @staticmethod
    async def create_events(
        session: AsyncSession,
        admin_telegram_id: int,
        card_ids: List[int],
        total_copies: int,
        price_coins: Optional[int],
        price_stars: Optional[int],
        hours: int = EVENT_DURATION_HOURS,
        allow_special: bool = False,
        target_scope: str = "all",
    ) -> BatchEventResult:
        normalized_ids = list(dict.fromkeys(int(card_id) for card_id in card_ids))
        if not normalized_ids:
            return BatchEventResult(False, "Kamida bitta karta tanlang.", [], [])
        if len(normalized_ids) > 50:
            return BatchEventResult(False, "Bir vaqtda eng ko‘pi bilan 50 ta karta event qilinadi.", [], [])
        for card_id in normalized_ids:
            if await EventService.get_candidate(session, card_id, allow_special) is None:
                return BatchEventResult(
                    False,
                    f"#{card_id}: bu karta endi event uchun yaroqsiz.",
                    [],
                    [],
                )

        events: List[LimitedEvent] = []
        cards: List[Card] = []
        for card_id in normalized_ids:
            result = await EventService.create_event(
                session,
                admin_telegram_id,
                card_id,
                total_copies,
                price_coins,
                price_stars,
                hours=hours,
                allow_special=allow_special,
                target_scope=target_scope,
            )
            if not result.success or result.event is None or result.card is None:
                return BatchEventResult(
                    False,
                    f"#{card_id}: {result.message}",
                    events,
                    cards,
                )
            events.append(result.event)
            cards.append(result.card)
        return BatchEventResult(
            True,
            f"{len(events)} ta karta uchun event yaratildi.",
            events,
            cards,
        )

    @staticmethod
    async def stop_event(session: AsyncSession, event_id: int) -> bool:
        res = await session.execute(
            update(LimitedEvent)
            .where(LimitedEvent.id == event_id, LimitedEvent.status == "active")
            .values(status="cancelled", updated_at=utcnow())
        )
        return res.rowcount == 1

    # ------------------------------------------------------------------
    # O'qish
    # ------------------------------------------------------------------
    @staticmethod
    async def get_active_events(session: AsyncSession) -> List[Tuple[LimitedEvent, Card]]:
        now = utcnow()
        rows = (
            await session.execute(
                select(LimitedEvent, Card)
                .join(Card, Card.id == LimitedEvent.card_id)
                .where(
                    LimitedEvent.status == "active",
                    LimitedEvent.ends_at > now,
                    LimitedEvent.sold_count < LimitedEvent.total_copies,
                )
                .order_by(LimitedEvent.ends_at.asc())
            )
        ).all()
        return [(r[0], r[1]) for r in rows]

    @staticmethod
    async def get_recent_events(session: AsyncSession, limit: int = 8) -> List[Tuple[LimitedEvent, Card]]:
        rows = (
            await session.execute(
                select(LimitedEvent, Card)
                .join(Card, Card.id == LimitedEvent.card_id)
                .order_by(LimitedEvent.id.desc())
                .limit(limit)
            )
        ).all()
        return [(r[0], r[1]) for r in rows]

    @staticmethod
    async def get_event_with_card(session: AsyncSession, event_id: int) -> Optional[Tuple[LimitedEvent, Card]]:
        row = (
            await session.execute(
                select(LimitedEvent, Card)
                .join(Card, Card.id == LimitedEvent.card_id)
                .where(LimitedEvent.id == event_id)
            )
        ).first()
        return (row[0], row[1]) if row else None

    # ------------------------------------------------------------------
    # Karta berish (umumiy atomik qism)
    # ------------------------------------------------------------------
    @staticmethod
    async def _allocate(
        session: AsyncSession,
        event: LimitedEvent,
        card: Card,
        user_id: int,
        price_coins: int = 0,
        price_stars: int = 0,
    ) -> EventResult:
        """Nusxani atomik band qiladi va userga beradi. Coin reward BERILMAYDI (event karta)."""
        if await UserService.owns_card(session, user_id, card.id):
            return EventResult(False, OWN_MSG, "owned", event=event, card=card)

        now = utcnow()
        # Alohida savepoint: xato bo'lsa faqat shu urinish bekor bo'ladi, tashqi tranzaksiya buzilmaydi
        savepoint = await session.begin_nested()
        # Hisoblagich faqat bazada, atomik yangilanadi (ORM obyektini qo'lda o'zgartirmaymiz: ikki marta sanash xavfi)
        upd = await session.execute(
            update(LimitedEvent)
            .where(
                LimitedEvent.id == event.id,
                LimitedEvent.status == "active",
                LimitedEvent.ends_at > now,
                LimitedEvent.sold_count < LimitedEvent.total_copies,
            )
            .values(sold_count=LimitedEvent.sold_count + 1, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        if upd.rowcount != 1:
            await savepoint.rollback()
            fresh = await session.get(LimitedEvent, event.id)
            sold_out = fresh is not None and fresh.sold_count >= fresh.total_copies
            return EventResult(
                False,
                "😔 Event kartalari sotilib bo‘ldi." if sold_out else "⌛ Event tugagan.",
                "sold_out" if sold_out else "ended",
                event=event,
                card=card,
            )

        try:
            target_lvl = max(1, int(getattr(event, "card_level", 1) or 1))
            uc = UserCard(
                user_id=user_id,
                card_id=card.id,
                acquired_via="event",
                card_state="OWNED",
                level=target_lvl,
                acquired_price_coins=max(0, int(price_coins or 0)),
                acquired_price_stars=max(0, int(price_stars or 0)),
            )
            session.add(uc)
            await session.flush()
            uc.serial_number = 10000 + uc.id
        except IntegrityError:
            await savepoint.rollback()
            return EventResult(False, OWN_MSG, "owned", event=event, card=card)

        await session.execute(
            update(LimitedEvent)
            .where(LimitedEvent.id == event.id, LimitedEvent.sold_count >= LimitedEvent.total_copies)
            .values(status="sold_out", updated_at=now)
            .execution_options(synchronize_session=False)
        )
        await UserService.recompute_card_counts(session, user_id, add_xp=40)

        from services.auction_wishlist_service import AuctionWishlistService
        await AuctionWishlistService.record_history(
            session, card.id, "event_bought", uc.id, to_user_id=user_id, details={"event_id": event.id}
        )

        await session.flush()
        # Haqiqiy qiymatni bazadan o'qiymiz (qo'lda +1 qilmaymiz)
        await session.refresh(event)
        if int(event.sold_count) > int(event.total_copies):
            # Hech qachon limitdan oshmasin (himoya)
            await savepoint.rollback()
            await session.refresh(event)
            return EventResult(False, "😔 Event kartalari sotilib bo‘ldi.", "sold_out", event=event, card=card)
        await savepoint.commit()
        return EventResult(True, "ok", "ok", event=event, card=card)

    # ------------------------------------------------------------------
    # Coin bilan sotib olish
    # ------------------------------------------------------------------
    @staticmethod
    async def buy_with_coins(session: AsyncSession, event_id: int, user: User | int) -> EventResult:
        if isinstance(user, int):
            user = await session.get(User, user)
            if user is None:
                return EventResult(False, "Foydalanuvchi topilmadi.", "invalid")
        pair = await EventService.get_event_with_card(session, event_id)
        if pair is None:
            return EventResult(False, "Event topilmadi.", "invalid")
        event, card = pair
        if not event.price_coins:
            return EventResult(False, "Bu event kartasi coin bilan sotilmaydi. ⭐ Stars bilan oling.", "no_price")

        fresh_coins = int(
            (await session.execute(select(User.coins).where(User.id == user.id))).scalar_one_or_none() or 0
        )
        if fresh_coins < int(event.price_coins):
            return EventResult(False, "❌ Coinlaringiz yetarli emas!", "funds", event=event, card=card)

        try:
            async with session.begin_nested():
                res = await EventService._allocate(
                    session, event, card, user.id, price_coins=int(event.price_coins)
                )
                if not res.success:
                    return res
                await UserService.debit_coins(
                    session=session,
                    user_id=user.id,
                    amount=int(event.price_coins),
                    tx_type="event_buy",
                    description=f"Event card: {card.character_name}",
                    reference_id=f"event:{event.id}",
                )
        except InsufficientCoinsError:
            return EventResult(False, "❌ Coinlaringiz yetarli emas!", "funds", event=event, card=card)

        session.add(
            EventPurchase(
                order_uid=uuid.uuid4().hex,
                event_id=event.id,
                user_id=user.id,
                method="coins",
                price=int(event.price_coins),
                status="paid",
            )
        )
        await session.flush()
        return res

    # ------------------------------------------------------------------
    # Stars bilan sotib olish
    # ------------------------------------------------------------------
    @staticmethod
    async def create_stars_order(
        session: AsyncSession, event_id: int, user: User
    ) -> Tuple[EventResult, Optional[str]]:
        pair = await EventService.get_event_with_card(session, event_id)
        if pair is None:
            return EventResult(False, "Event topilmadi.", "invalid"), None
        event, card = pair
        if not event.price_stars:
            return EventResult(False, "Bu event kartasi Stars bilan sotilmaydi.", "no_price"), None
        if event.status != "active" or ensure_utc(event.ends_at) <= utcnow():
            return EventResult(False, "⌛ Event tugagan.", "ended"), None
        if event.sold_count >= event.total_copies:
            return EventResult(False, "😔 Event kartalari sotilib bo‘ldi.", "sold_out"), None
        if await UserService.owns_card(session, user.id, card.id):
            return EventResult(False, OWN_MSG, "owned"), None

        order = EventPurchase(
            order_uid=uuid.uuid4().hex,
            event_id=event.id,
            user_id=user.id,
            method="stars",
            price=int(event.price_stars),
            status="pending",
        )
        session.add(order)
        await session.flush()
        payload = _sign(order.order_uid, user.telegram_id, int(event.price_stars))
        return EventResult(True, "ok", "ok", event=event, card=card), payload

    @staticmethod
    async def validate_pre_checkout(
        session: AsyncSession, payload: str, user: User, currency: str, total_amount: int
    ) -> Tuple[bool, str]:
        order_uid = verify_payload(payload, user.telegram_id, total_amount)
        if currency != "XTR" or order_uid is None:
            return False, "To‘lovni tasdiqlab bo‘lmadi."
        order = (
            await session.execute(select(EventPurchase).where(EventPurchase.order_uid == order_uid))
        ).scalar_one_or_none()
        if order is None or order.user_id != user.id or order.status != "pending" or order.price != total_amount:
            return False, "Buyurtma topilmadi yoki allaqachon ishlatilgan."
        pair = await EventService.get_event_with_card(session, order.event_id)
        if pair is None:
            return False, "Event topilmadi."
        event, card = pair
        if event.status != "active" or ensure_utc(event.ends_at) <= utcnow():
            return False, "Event tugagan."
        if event.sold_count >= event.total_copies:
            return False, "Event kartalari sotilib bo‘lgan."
        if await UserService.owns_card(session, user.id, card.id):
            return False, "Bu kartadan sizda allaqachon bor."
        return True, ""

    @staticmethod
    async def complete_stars_purchase(
        session: AsyncSession,
        payload: str,
        user: User,
        currency: str,
        total_amount: int,
        charge_id: str,
    ) -> EventResult:
        """code: ok | duplicate | refund (pul olingan, lekin karta berib bo'lmadi => Stars qaytarilishi kerak)."""
        dup = (
            await session.execute(
                select(EventPurchase.id).where(EventPurchase.telegram_payment_charge_id == charge_id)
            )
        ).first()
        if dup is not None:
            return EventResult(False, "Takroriy to‘lov xabari.", "duplicate")

        order_uid = verify_payload(payload, user.telegram_id, total_amount)
        if currency != "XTR" or order_uid is None:
            return EventResult(False, "To‘lov tasdiqlanmadi.", "refund")
        order = (
            await session.execute(select(EventPurchase).where(EventPurchase.order_uid == order_uid))
        ).scalar_one_or_none()
        if order is None or order.user_id != user.id or order.price != total_amount:
            return EventResult(False, "Buyurtma topilmadi.", "refund")
        if order.status != "pending":
            return EventResult(False, "Buyurtma allaqachon yopilgan.", "duplicate" if order.status == "paid" else "refund")

        pair = await EventService.get_event_with_card(session, order.event_id)
        if pair is None:
            return EventResult(False, "Event topilmadi.", "refund")
        event, card = pair

        res = await EventService._allocate(
            session, event, card, user.id, price_stars=int(event.price_stars or total_amount)
        )
        if not res.success:
            res.code = "refund"
            return res

        order.status = "paid"
        order.telegram_payment_charge_id = charge_id
        await session.flush()
        return res

    # ------------------------------------------------------------------
    # Tugash / yakunlash
    # ------------------------------------------------------------------
    @staticmethod
    async def close_expired(session: AsyncSession) -> int:
        res = await session.execute(
            update(LimitedEvent)
            .where(LimitedEvent.status == "active", LimitedEvent.ends_at <= utcnow())
            .values(status="ended", updated_at=utcnow())
        )
        return int(res.rowcount or 0)

    @staticmethod
    async def get_unfinalized(session: AsyncSession) -> List[LimitedEvent]:
        rows = (
            await session.execute(
                select(LimitedEvent).where(LimitedEvent.status != "active", LimitedEvent.finalized.is_(False))
            )
        ).scalars().all()
        return list(rows)
