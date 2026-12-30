import logging
from datetime import timedelta
from typing import List, Optional, Tuple

from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from database.redis_client import get_lock_manager
from models.base import ensure_utc, utcnow
from models.card import Card
from models.transaction import CoinTransaction
from models.user import User
from models.user_card import UserCard
from models.v2_features import (
    Auction,
    AuctionBid,
    CardHistory,
    CardSuggestion,
    CardTrade,
    WishlistItem,
)
from services.community_service import CommunityService
from services.gameplay_service import GameplayService
from services.user_service import InsufficientCoinsError, UserService
from utils.constants import MAX_CARD_PRICE, MIN_CARD_PRICE

logger = logging.getLogger(__name__)


_AUC_BG: set = set()


class AuctionWishlistService:
    # ------------------------------------------------------------------
    # Card History
    # ------------------------------------------------------------------
    @staticmethod
    async def record_history(
        session: AsyncSession,
        card_id: int,
        event_type: str,
        user_card_id: Optional[int] = None,
        from_user_id: Optional[int] = None,
        to_user_id: Optional[int] = None,
        group_id: Optional[int] = None,
        price: Optional[int] = None,
        details: Optional[dict] = None,
    ) -> CardHistory:
        ch = CardHistory(
            card_id=card_id,
            user_card_id=user_card_id,
            event_type=event_type[:32],
            from_user_id=from_user_id,
            to_user_id=to_user_id,
            group_id=group_id,
            price=price,
            details=details or {},
        )
        session.add(ch)
        await session.flush()
        return ch

    @staticmethod
    async def get_card_history(session: AsyncSession, card_id: int, limit: int = 20) -> List[CardHistory]:
        return list(
            (
                await session.execute(
                    select(CardHistory)
                    .where(CardHistory.card_id == card_id)
                    .order_by(CardHistory.id.desc())
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )

    # ------------------------------------------------------------------
    # Auctions
    # ------------------------------------------------------------------
    @staticmethod
    async def create_auction(
        session: AsyncSession,
        card_id: int,
        start_price: int,
        hours: int,
        created_by_tg_id: int,
        min_step: int = 50,
        seller_user_id: Optional[int] = None,
        user_card_id: Optional[int] = None,
        official_only: bool = False,
    ) -> Tuple[bool, str, Optional[Auction]]:
        if start_price <= 0 or hours <= 0:
            return False, "Narx va davomiylik musbat bo‘lishi kerak.", None
        if seller_user_id is not None:
            if not (MIN_CARD_PRICE <= int(start_price) <= MAX_CARD_PRICE):
                return (
                    False,
                    f"Boshlang‘ich narx {MIN_CARD_PRICE:,} dan {MAX_CARD_PRICE:,} 🪙 gacha bo‘lishi kerak.",
                    None,
                )
            if not (1 <= int(hours) <= 72):
                return False, "Auksion davomiyligi 1 soatdan 72 soatgacha bo‘lishi kerak.", None
            active_cnt = int(
                (
                    await session.execute(
                        select(func.count(Auction.id)).where(
                            Auction.seller_user_id == seller_user_id,
                            Auction.status == "active",
                        )
                    )
                ).scalar_one()
                or 0
            )
            if active_cnt >= 3:
                return False, "Bir vaqtda eng ko‘pi bilan 3 ta faol auksion qo‘yishingiz mumkin.", None

        card = await session.get(Card, card_id)
        if card is None or card.is_deleted:
            return False, "Karta topilmadi.", None

        if user_card_id is not None:
            upd = await session.execute(
                update(UserCard)
                .where(
                    UserCard.id == user_card_id,
                    UserCard.user_id == seller_user_id,
                    UserCard.is_locked.is_(False),
                )
                .values(is_locked=True, card_state="AUCTION", updated_at=utcnow())
            )
            if upd.rowcount != 1:
                return False, "Bu karta nusxasi auksion uchun band yoki topilmadi.", None
        else:
            # Admin auksioni: karta hali tashlanmagan/yopiq bo'lsa state AUCTION qilamiz
            card.card_state = "AUCTION"
            card.is_available = False

        now = utcnow()
        auc = Auction(
            card_id=card.id,
            user_card_id=user_card_id,
            seller_user_id=seller_user_id,
            created_by_tg_id=created_by_tg_id,
            start_price=int(start_price),
            current_price=int(start_price),
            min_step=max(10, int(min_step)),
            starts_at=now,
            ends_at=now + timedelta(hours=min(168, int(hours))),
            status="active",
            card_level=max(1, int(getattr(card, "preset_level", 1) or 1)),
        )
        session.add(auc)
        if seller_user_id is None:  # rasmiy (admin) auksion: berilgan qiymat botga sotishda ham shu narx bo'lib qoladi
            card.metadata_json = {**(card.metadata_json or {}), "sale_value": int(start_price)}
            card.base_value = int(start_price)
        await session.flush()
        await AuctionWishlistService.notify_wishlist_watchers(
            session, card.id, "auction", f"🔨 {card.character_name} auksionga qo‘yildi! Boshlang‘ich narx: {start_price:,} 🪙"
        )
        try:
            import asyncio as _asyncio

            from services.hub_service import HubService

            _t = _asyncio.create_task(HubService.mark_new("auction", auc.id, official_only))  # kanal e'loni (tranzaksiya tugagach)
            _AUC_BG.add(_t)
            _t.add_done_callback(_AUC_BG.discard)
        except Exception:
            logger.debug("Auksion e'loni rejalashtirilmadi", exc_info=True)
        return True, "Auksion boshlandi!", auc

    @staticmethod
    async def list_active_auctions(
        session: AsyncSession,
        page: int = 1,
        page_size: int = 10,
        owner_filter: str = "all",
    ) -> Tuple[List[Tuple[Auction, Card]], int]:
        now = utcnow()
        cond = [Auction.status == "active", Auction.ends_at > now]
        if owner_filter == "users":
            cond.append(Auction.seller_user_id.is_not(None))
        elif owner_filter == "admin":
            cond.append(Auction.seller_user_id.is_(None))
        total = int((await session.execute(select(func.count(Auction.id)).where(*cond))).scalar_one() or 0)
        rows = (
            await session.execute(
                select(Auction, Card)
                .join(Card, Card.id == Auction.card_id)
                .where(*cond)
                .order_by(Auction.ends_at.asc())
                .offset((max(1, page) - 1) * page_size)
                .limit(page_size)
            )
        ).all()
        return [(r[0], r[1]) for r in rows], total

    @staticmethod
    async def list_user_created_auctions(
        session: AsyncSession, seller_user_id: int, page: int = 1, page_size: int = 10
    ) -> Tuple[List[Tuple[Auction, Card]], int]:
        now = utcnow()
        cond = [
            Auction.seller_user_id == seller_user_id,
            Auction.status == "active",
            Auction.ends_at > now,
        ]
        total = int((await session.execute(select(func.count(Auction.id)).where(*cond))).scalar_one() or 0)
        rows = (
            await session.execute(
                select(Auction, Card)
                .join(Card, Card.id == Auction.card_id)
                .where(*cond)
                .order_by(Auction.ends_at.asc())
                .offset((max(1, page) - 1) * page_size)
                .limit(page_size)
            )
        ).all()
        return [(r[0], r[1]) for r in rows], total

    @staticmethod
    async def list_user_sellable_cards(
        session: AsyncSession, user_id: int, page: int = 1, page_size: int = 8
    ) -> Tuple[List[Tuple[UserCard, Card]], int]:
        cond = [UserCard.user_id == user_id, UserCard.is_locked.is_(False)]
        total = int((await session.execute(select(func.count(UserCard.id)).where(*cond))).scalar_one() or 0)
        rows = (
            await session.execute(
                select(UserCard, Card)
                .join(Card, Card.id == UserCard.card_id)
                .where(*cond)
                .order_by(UserCard.is_favorite.asc(), UserCard.level.desc(), UserCard.id.desc())
                .offset((max(1, page) - 1) * page_size)
                .limit(page_size)
            )
        ).all()
        return [(r[0], r[1]) for r in rows], total

    @staticmethod
    async def cancel_user_auction(
        session: AsyncSession, auction_id: int, user_id: int
    ) -> Tuple[bool, str]:
        auc = await session.get(Auction, auction_id, with_for_update=True, populate_existing=True)
        if auc is None or auc.seller_user_id != user_id:
            return False, "Auksion topilmadi yoki sizga tegishli emas."
        if auc.status != "active":
            return False, "Bu auksion allaqachon yakunlangan."
        if int(auc.bid_count or 0) > 0:
            return False, "⚠️ Stavka qo‘yilgan auksionni bekor qilib bo‘lmaydi!"
        if auc.user_card_id:
            uc = await session.get(UserCard, auc.user_card_id)
            if uc:
                uc.is_locked = False
                uc.card_state = "OWNED"
        auc.status = "cancelled"
        auc.finalized = True
        await session.flush()
        return True, "✅ Auksion bekor qilindi va kartangiz qaytarildi."

    @staticmethod
    async def get_auction_detail(session: AsyncSession, auction_id: int) -> Optional[Tuple[Auction, Card, Optional[User]]]:
        row = (
            await session.execute(
                select(Auction, Card)
                .join(Card, Card.id == Auction.card_id)
                .where(Auction.id == auction_id)
            )
        ).first()
        if row is None:
            return None
        auc, card = row
        leader = await session.get(User, auc.highest_bidder_id) if auc.highest_bidder_id else None
        return auc, card, leader

    @staticmethod
    async def place_bid(
        session: AsyncSession, auction_id: int, bidder: User, amount: int
    ) -> Tuple[bool, str]:
        lock_mgr = get_lock_manager()
        async with lock_mgr.lock(f"auction_bid:{auction_id}", ttl_ms=5000) as acquired:
            if not acquired:
                return False, "Auksion yangilanmoqda, qayta urining."
            # Qator bazada ham qulflanadi: ikki stavka oldingi liderga ikki marta pul qaytarmasin
            auc = await session.get(Auction, auction_id, with_for_update=True, populate_existing=True)
            if auc is None or auc.status != "active" or ensure_utc(auc.ends_at) <= utcnow():
                return False, "Auksion yakunlangan yoki topilmadi."
            if auc.seller_user_id and auc.seller_user_id == bidder.id:
                return False, "O‘zingiz qo‘ygan auksionga stavka bera olmaysiz."
            if auc.highest_bidder_id == bidder.id:
                return False, "Siz hozir allaqachon eng yuqori stavka egasisiz!"

            min_allowed = auc.start_price if auc.bid_count == 0 else (auc.current_price + auc.min_step)
            if int(amount) < int(min_allowed):
                return False, f"Eng kam stavka: {min_allowed:,} 🪙"

            # Balansni atomik tekshirish va band qilish
            upd_bidder = await session.execute(
                update(User)
                .where(User.id == bidder.id, User.coins >= int(amount))
                .values(
                    coins=User.coins - int(amount),
                    locked_coins=User.locked_coins + int(amount),
                    updated_at=utcnow(),
                )
            )
            if upd_bidder.rowcount != 1:
                return False, f"Coinlaringiz yetarli emas ({amount:,} 🪙 kerak)."

            prev_bidder_id = auc.highest_bidder_id
            prev_amount = auc.current_price

            # Oldingi liderga coinlarni qaytarish
            if prev_bidder_id is not None and auc.bid_count > 0:
                await session.execute(
                    update(User)
                    .where(User.id == prev_bidder_id)
                    .values(
                        coins=User.coins + prev_amount,
                        locked_coins=case(
                            (User.locked_coins <= prev_amount, 0),
                            else_=User.locked_coins - prev_amount,
                        ),
                        updated_at=utcnow(),
                    )
                )
                await session.execute(
                    update(AuctionBid)
                    .where(AuctionBid.auction_id == auc.id, AuctionBid.user_id == prev_bidder_id, AuctionBid.is_refunded.is_(False))
                    .values(is_refunded=True)
                )
                await CommunityService.notify_user(
                    session,
                    prev_bidder_id,
                    "auction",
                    "🔨 Stavkangiz bosib o‘tildi!",
                    f"Auksion #{auc.id} da yangi stavka: {amount:,} 🪙. Sizning {prev_amount:,} 🪙 balansingizga qaytarildi.",
                )

            now = utcnow()
            auc.current_price = int(amount)
            auc.highest_bidder_id = bidder.id
            auc.bid_count = int(auc.bid_count) + 1
            auc.last_bid_at = now
            extended_note = ""
            snipe_min = int((await AuctionWishlistService.get_auction_config(session)).get("anti_snipe_minutes", 20))
            if snipe_min > 0 and ensure_utc(auc.ends_at) - now < timedelta(minutes=snipe_min):
                auc.ends_at = now + timedelta(minutes=snipe_min)
                auc.ending_notified = False
                extended_note = f"\n⏳ <i>Anti-snipe: tugash vaqti +{snipe_min} daqiqaga uzaytirildi!</i>"
            session.add(AuctionBid(auction_id=auc.id, user_id=bidder.id, amount=int(amount), is_refunded=False))
            await session.flush()
            return True, f"✅ Stavka qabul qilindi: {amount:,} 🪙!{extended_note}"

    @staticmethod
    async def _finalize_single_auction(session: AsyncSession, auc: Auction) -> None:
        card = await session.get(Card, auc.card_id)
        if auc.highest_bidder_id is None or auc.bid_count == 0:
            auc.status = "no_bids"
            auc.finalized = True
            if auc.user_card_id:
                uc = await session.get(UserCard, auc.user_card_id)
                if uc:
                    uc.is_locked = False
                    uc.card_state = "OWNED"
            elif card:
                from services.card_cycle_service import CardCycleService

                CardCycleService.mark_admin_used(card)  # admin auksioni: qolgan nusxalar qayta tashlanmaydi
            return

        winner_id = auc.highest_bidder_id
        price = int(auc.current_price)
        await session.execute(
            update(User)
            .where(User.id == winner_id)
            .values(
                locked_coins=case(
                    (User.locked_coins <= price, 0),
                    else_=User.locked_coins - price,
                ),
                auction_wins=User.auction_wins + 1,
                updated_at=utcnow(),
            )
        )
        winner = await session.get(User, winner_id)
        if auc.seller_user_id is None:
            # RASMIY (admin) auksion: g'olib narxi kartaning haqiqiy qiymati bo'ladi (botga sotish va kuch shundan hisoblanadi).
            # O'yinchi auksionlari kartaning qiymatiga ta'sir qilmaydi.
            _c = await session.get(Card, auc.card_id)
            if _c is not None and price > 0:
                _c.metadata_json = {**(_c.metadata_json or {}), "sale_value": int(price)}
                _c.base_value = int(price)
        session.add(
            CoinTransaction(
                user_id=winner_id,
                amount=-price,
                balance_after=winner.coins if winner else 0,
                tx_type="auction_win",
                description=f"Auction #{auc.id} won",
                reference_id=f"auction:{auc.id}",
            )
        )

        if auc.seller_user_id:
            from services.settings_service import SettingsService

            comm_cfg = await SettingsService.get_commission_config(session)
            fee_coins, fee_pct = SettingsService.compute_commission(price, comm_cfg, "auction")
            seller_payout = max(1, price - fee_coins)
            await UserService.credit_coins(
                session,
                auc.seller_user_id,
                seller_payout,
                "auction_sale",
                f"Auction #{auc.id} sold" + (f" (-{fee_pct}% komissiya)" if fee_coins else ""),
                reference_id=f"auction_sale:{auc.id}",
                meta={"commission": fee_coins, "pct": fee_pct},
            )

        if auc.user_card_id:
            uc = await session.get(UserCard, auc.user_card_id)
            if uc:
                from models.market import Offer

                now = utcnow()
                pending_offers = (
                    await session.execute(
                        select(Offer).where(Offer.user_card_id == uc.id, Offer.status == "pending")
                    )
                ).scalars().all()
                for off in pending_offers:
                    off.status = "cancelled"
                    off.resolved_at = now
                    if getattr(off, "offer_type", "coins") == "card" and getattr(off, "offered_user_card_id", None):
                        await session.execute(
                            update(UserCard)
                            .where(UserCard.id == off.offered_user_card_id)
                            .values(is_locked=False, card_state="OWNED", updated_at=now)
                        )
                    elif int(off.amount or 0) > 0:
                        await UserService.credit_coins(
                            session=session,
                            user_id=off.buyer_id,
                            amount=off.amount,
                            tx_type="offer_refund",
                            description="Card won in auction - offer refunded",
                            reference_id=f"offer:{off.id}",
                        )
                if card is not None and await UserService.owns_card(session, winner_id, auc.card_id):
                    from services.card_level_service import CardLevelService

                    await CardLevelService.apply_duplicate(session, winner_id, card)
                    auc.user_card_id = None
                    await session.delete(uc)
                    await session.flush()
                    await UserService.remember_price(session, winner_id, card.id, price)
                else:
                    uc.user_id = winner_id
                    uc.is_locked = False
                    uc.is_favorite = False
                    uc.is_showcased = False
                    uc.card_state = "OWNED"
                    uc.acquired_via = "auction"
                    uc.acquired_price_coins = price
                    uc.acquired_price_stars = 0
            await UserService.recompute_card_counts(session, winner_id, add_xp=50)
            if auc.seller_user_id:
                await UserService.recompute_card_counts(session, auc.seller_user_id)
        else:
            if card is not None and await UserService.owns_card(session, winner_id, auc.card_id):
                from services.card_level_service import CardLevelService

                await CardLevelService.apply_duplicate(session, winner_id, card)
                await UserService.recompute_card_counts(session, winner_id, add_xp=50)
            else:
                try:
                    async with session.begin_nested():
                        uc = UserCard(
                            user_id=winner_id,
                            card_id=auc.card_id,
                            level=max(1, int(auc.card_level or 1)),
                            acquired_via="auction",
                            card_state="OWNED",
                            acquired_price_coins=price,
                        )
                        session.add(uc)
                        await session.flush()
                        uc.serial_number = 10000 + uc.id
                    await UserService.recompute_card_counts(session, winner_id, add_xp=50)
                except IntegrityError:
                    pass
            if card:
                from services.card_cycle_service import CardCycleService

                CardCycleService.mark_admin_used(card)

        auc.status = "ended"
        auc.finalized = True
        await AuctionWishlistService.record_history(
            session,
            auc.card_id,
            "auction_won",
            from_user_id=auc.seller_user_id,
            to_user_id=winner_id,
            price=price,
            details={"auction_id": auc.id},
        )
        await CommunityService.notify_user(
            session,
            winner_id,
            "auction",
            "🏆 Auksionda g‘olib bo‘ldingiz!",
            f"Siz {card.character_name if card else 'karta'} ni {price:,} 🪙 ga yutib oldingiz!",
        )

    @staticmethod
    async def finalize_expired_auctions(session: AsyncSession) -> int:
        now = utcnow()
        due = list(
            (
                await session.execute(
                    select(Auction)
                    .where(Auction.status == "active", Auction.ends_at <= now, Auction.finalized.is_(False))
                    .with_for_update(skip_locked=True)
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )
        done = 0
        for auc in due:
            await AuctionWishlistService._finalize_single_auction(session, auc)
            done += 1
        await session.flush()
        return done

    @staticmethod
    async def get_auction_config(session: AsyncSession) -> dict:
        """Auksion sozlamalari (admin paneldan o'zgartiriladi). anti_snipe_minutes=0 — o'chiq."""
        from services.settings_service import SettingsService

        cfg = {"anti_snipe_minutes": 20}
        stored = await SettingsService.get_value(session, "auction_config", None)
        if isinstance(stored, dict):
            try:
                cfg["anti_snipe_minutes"] = max(0, min(240, int(stored.get("anti_snipe_minutes", 20))))
            except (TypeError, ValueError):
                pass
        return cfg

    @staticmethod
    async def set_auction_config(session: AsyncSession, **fields) -> dict:
        from services.settings_service import SettingsService

        cfg = await AuctionWishlistService.get_auction_config(session)
        cfg.update(fields)
        await SettingsService.set_value(session, "auction_config", cfg)
        return cfg

    @staticmethod
    async def notify_ending_auctions(session: AsyncSession) -> int:
        """Tugashiga <= 20 daqiqa qolgan auksionlar haqida ishtirokchilar va istaganlarga xabar beradi."""
        now = utcnow()
        window_end = now + timedelta(minutes=20)  # eslatma oynasi (anti-snipe sozlamasidan mustaqil)
        ending = list(
            (
                await session.execute(
                    select(Auction).where(
                        Auction.status == "active",
                        Auction.ends_at > now,
                        Auction.ends_at <= window_end,
                        Auction.ending_notified.is_(False),
                    )
                )
            )
            .scalars()
            .all()
        )
        notified_aucs = 0
        for auc in ending:
            auc.ending_notified = True
            card = await session.get(Card, auc.card_id)
            char_name = card.character_name if card else f"Karta #{auc.card_id}"
            bidders = set(
                int(x)
                for x in (
                    await session.execute(select(AuctionBid.user_id).where(AuctionBid.auction_id == auc.id))
                )
                .scalars()
                .all()
            )
            watchers = set(
                int(x)
                for x in (
                    await session.execute(
                        select(WishlistItem.user_id).where(
                            WishlistItem.card_id == auc.card_id,
                            WishlistItem.notify_available.is_(True),
                        )
                    )
                )
                .scalars()
                .all()
            )
            targets = (bidders | watchers) - ({auc.seller_user_id} if auc.seller_user_id else set())
            for uid in targets:
                await CommunityService.notify_user(
                    session,
                    uid,
                    "auction",
                    "⏳ Auksion yakunlanmoqda!",
                    f"Auksion #{auc.id} ({char_name}) tugashiga 20 daqiqadan kam vaqt qoldi! Joriy narx: {int(auc.current_price):,} 🪙",
                )
            notified_aucs += 1
        if notified_aucs:
            await session.flush()
        return notified_aucs

    @staticmethod
    async def admin_finalize_auction(session: AsyncSession, auction_id: int) -> Tuple[bool, str]:
        auc = await session.get(Auction, auction_id, with_for_update=True, populate_existing=True)
        if auc is None or auc.status != "active":
            return False, "Faol auksion topilmadi."
        await AuctionWishlistService._finalize_single_auction(session, auc)
        await session.flush()
        return True, "🏁 Auksion muddatidan oldin yakunlandi!"

    @staticmethod
    async def admin_cancel_auction(session: AsyncSession, auction_id: int) -> Tuple[bool, str]:
        auc = await session.get(Auction, auction_id, with_for_update=True, populate_existing=True)
        if auc is None or auc.status != "active":
            return False, "Faol auksion topilmadi."
        if auc.highest_bidder_id and auc.bid_count > 0:
            refund_amt = int(auc.current_price)
            await session.execute(
                update(User)
                .where(User.id == auc.highest_bidder_id)
                .values(
                    coins=User.coins + refund_amt,
                    locked_coins=case(
                        (User.locked_coins <= refund_amt, 0),
                        else_=User.locked_coins - refund_amt,
                    ),
                    updated_at=utcnow(),
                )
            )
            await CommunityService.notify_user(
                session,
                auc.highest_bidder_id,
                "auction",
                "❌ Auksion bekor qilindi",
                f"Auksion #{auc.id} admin tomonidan bekor qilindi. {refund_amt:,} 🪙 balansingizga qaytarildi.",
            )
        if auc.user_card_id:
            uc = await session.get(UserCard, auc.user_card_id)
            if uc:
                uc.is_locked = False
                uc.card_state = "OWNED"
        else:
            card = await session.get(Card, auc.card_id)
            if card:
                from services.card_cycle_service import CardCycleService

                CardCycleService.mark_admin_used(card)
        auc.status = "cancelled"
        auc.finalized = True
        await session.flush()
        return True, "❌ Auksion bekor qilindi va stavkalar qaytarildi."

    # ------------------------------------------------------------------
    # Wishlist & Card Suggestions
    # ------------------------------------------------------------------
    @staticmethod
    async def is_wishlisted(session: AsyncSession, user_id: int, card_id: int) -> Optional[WishlistItem]:
        return (
            await session.execute(
                select(WishlistItem).where(WishlistItem.user_id == user_id, WishlistItem.card_id == card_id)
            )
        ).scalar_one_or_none()

    @staticmethod
    async def toggle_wishlist(session: AsyncSession, user_id: int, card_id: int) -> Tuple[bool, str]:
        row = await AuctionWishlistService.is_wishlisted(session, user_id, card_id)
        if row is not None:
            await session.delete(row)
            await session.flush()
            return False, "❌ Karta Istaklardan olib tashlandi."
        if await UserService.owns_card(session, user_id, card_id):
            return False, "⚠️ Bu karta sizda allaqachon bor — istaklar ro‘yxatiga qo‘shib bo‘lmaydi."
        session.add(WishlistItem(user_id=user_id, card_id=card_id, notify_available=True))
        await session.flush()
        return True, "💖 Karta Istaklarga qo‘shildi! Guruhga tushsa, bozor yoki auksionga chiqsa xabar beramiz."

    @staticmethod
    async def toggle_wishlist_notify(session: AsyncSession, user_id: int, card_id: int) -> Tuple[bool, str]:
        row = await AuctionWishlistService.is_wishlisted(session, user_id, card_id)
        if row is None:
            if await UserService.owns_card(session, user_id, card_id):
                return False, "⚠️ Bu karta sizda allaqachon bor."
            session.add(WishlistItem(user_id=user_id, card_id=card_id, notify_available=True))
            await session.flush()
            return True, "🔔 Sotuv/Drop xabarnomasi yoqildi (karta Istaklarga ham qo‘shildi)!"
        row.notify_available = not bool(row.notify_available)
        await session.flush()
        if row.notify_available:
            return True, "🔔 Sotuv/Drop xabarnomasi yoqildi!"
        return False, "🔕 Sotuv/Drop xabarnomasi o‘chirildi."

    @staticmethod
    async def get_user_wishlist(session: AsyncSession, user_id: int) -> List[Card]:
        return list(
            (
                await session.execute(
                    select(Card)
                    .join(WishlistItem, WishlistItem.card_id == Card.id)
                    .where(WishlistItem.user_id == user_id, Card.is_deleted.is_(False))
                    .order_by(WishlistItem.id.desc())
                )
            )
            .scalars()
            .all()
        )

    @staticmethod
    async def get_user_wishlist_page(
        session: AsyncSession, user_id: int, page: int = 1, page_size: int = 5
    ) -> Tuple[List[Card], int]:
        cond = [WishlistItem.user_id == user_id, Card.is_deleted.is_(False)]
        total = int(
            (
                await session.execute(
                    select(func.count(WishlistItem.id))
                    .join(Card, Card.id == WishlistItem.card_id)
                    .where(*cond)
                )
            ).scalar_one()
            or 0
        )
        rows = list(
            (
                await session.execute(
                    select(Card)
                    .join(WishlistItem, WishlistItem.card_id == Card.id)
                    .where(*cond)
                    .order_by(WishlistItem.id.desc())
                    .offset((max(1, page) - 1) * page_size)
                    .limit(page_size)
                )
            )
            .scalars()
            .all()
        )
        return rows, total

    @staticmethod
    async def get_most_wanted(session: AsyncSession, limit: int = 10) -> List[Tuple[Card, int]]:
        rows = (
            await session.execute(
                select(Card, func.count(WishlistItem.id).label("cnt"))
                .join(WishlistItem, WishlistItem.card_id == Card.id)
                .where(Card.is_deleted.is_(False))
                .group_by(Card.id)
                .order_by(func.count(WishlistItem.id).desc())
                .limit(limit)
            )
        ).all()
        return [(r[0], int(r[1])) for r in rows]

    @staticmethod
    async def get_most_wanted_page(
        session: AsyncSession, page: int = 1, page_size: int = 5
    ) -> Tuple[List[Tuple[Card, int]], int]:
        total = int(
            (
                await session.execute(
                    select(func.count(func.distinct(WishlistItem.card_id)))
                    .join(Card, Card.id == WishlistItem.card_id)
                    .where(Card.is_deleted.is_(False))
                )
            ).scalar_one()
            or 0
        )
        rows = (
            await session.execute(
                select(Card, func.count(WishlistItem.id).label("cnt"))
                .join(WishlistItem, WishlistItem.card_id == Card.id)
                .where(Card.is_deleted.is_(False))
                .group_by(Card.id)
                .order_by(func.count(WishlistItem.id).desc(), Card.id.asc())
                .offset((max(1, page) - 1) * page_size)
                .limit(page_size)
            )
        ).all()
        return [(r[0], int(r[1])) for r in rows], total

    @staticmethod
    async def notify_wishlist_watchers(
        session: AsyncSession, card_id: int, notif_type: str, body: str
    ) -> int:
        user_ids = list(
            (
                await session.execute(
                    select(WishlistItem.user_id).where(
                        WishlistItem.card_id == card_id,
                        WishlistItem.notify_available.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
        for uid in user_ids:
            await CommunityService.notify_user(session, uid, notif_type, "🔔 Karta xabarnomasi!", body)
        return len(user_ids)

    @staticmethod
    async def create_suggestion(
        session: AsyncSession,
        user_id: int,
        media_type: str,
        anime_name: str,
        character_name: str,
        note: Optional[str] = None,
    ) -> CardSuggestion:
        sug = CardSuggestion(
            user_id=user_id,
            media_type=(media_type or "Anime").strip()[:24],
            anime_name=anime_name.strip()[:160],
            character_name=character_name.strip()[:160],
            note=(note or "").strip()[:500] or None,
            status="pending",
        )
        session.add(sug)
        await session.flush()
        return sug

    @staticmethod
    async def list_suggestions(
        session: AsyncSession,
        status: Optional[str] = "pending",
        page: int = 1,
        page_size: int = 5,
    ) -> Tuple[List[Tuple[CardSuggestion, Optional[User]]], int]:
        cond = []
        if status and status != "all":
            cond.append(CardSuggestion.status == status)
        total = int((await session.execute(select(func.count(CardSuggestion.id)).where(*cond))).scalar_one() or 0)
        rows = (
            await session.execute(
                select(CardSuggestion, User)
                .outerjoin(User, User.id == CardSuggestion.user_id)
                .where(*cond)
                .order_by(CardSuggestion.id.desc())
                .offset((max(1, page) - 1) * page_size)
                .limit(page_size)
            )
        ).all()
        return [(r[0], r[1]) for r in rows], total

    @staticmethod
    async def resolve_suggestion(
        session: AsyncSession, suggestion_id: int, status: str, admin_note: Optional[str] = None
    ) -> Optional[CardSuggestion]:
        sug = await session.get(CardSuggestion, suggestion_id)
        if sug is None:
            return None
        sug.status = status
        if admin_note:
            sug.admin_note = admin_note[:500]
        await session.flush()
        return sug

    # ------------------------------------------------------------------
    # Two-Sided Atomic Card-for-Card Trading
    # ------------------------------------------------------------------
    @staticmethod
    async def create_trade(
        session: AsyncSession, initiator_id: int, partner_id: int, initiator_uc_id: int
    ) -> Tuple[bool, str, Optional[CardTrade]]:
        if initiator_id == partner_id:
            return False, "O‘zingiz bilan trade qila olmaysiz.", None
        claimed = await session.execute(
            update(UserCard)
            .where(UserCard.id == initiator_uc_id, UserCard.user_id == initiator_id, UserCard.is_locked.is_(False))
            .values(is_locked=True, card_state="LOCKED", updated_at=utcnow())
        )
        if claimed.rowcount != 1:
            return False, "Karta topilmadi yoki band.", None
        uc = await session.get(UserCard, initiator_uc_id, populate_existing=True)
        trade = CardTrade(
            initiator_user_id=initiator_id,
            partner_user_id=partner_id,
            initiator_uc_id=uc.id,
            status="pending_pick",
            expires_at=utcnow() + timedelta(hours=12),
        )
        session.add(trade)
        await session.flush()
        return True, "Almashuv taklifi yaratildi!", trade

    @staticmethod
    async def confirm_trade(
        session: AsyncSession, trade_id: int, partner_id: int, partner_uc_id: int
    ) -> Tuple[bool, str]:
        trade = await session.get(CardTrade, trade_id, with_for_update=True, populate_existing=True)
        if trade is None or trade.partner_user_id != partner_id or trade.status != "pending_pick":
            return False, "Almashuv topilmadi yoki yakunlangan."
        if ensure_utc(trade.expires_at) <= utcnow():
            return False, "Almashuv muddati tugagan."

        uc_init = await session.get(UserCard, trade.initiator_uc_id)
        uc_part = await session.get(UserCard, partner_uc_id, with_for_update=True, populate_existing=True)
        if uc_init is not None and uc_init.user_id != trade.initiator_user_id:
            return False, "Taklif qilingan karta endi mavjud emas."
        if uc_init is None or uc_part is None or uc_part.user_id != partner_id or uc_part.is_locked:
            return False, "Tanlangan karta band yoki mavjud emas."
        if uc_init.card_id == uc_part.card_id:
            return False, "Bir xil kartani almashtirib bo‘lmaydi."

        from models.market import Offer
        from services.card_level_service import CardLevelService

        init_id = trade.initiator_user_id
        part_id = trade.partner_user_id
        init_uc_id = uc_init.id
        part_uc_id = uc_part.id
        init_card_id = uc_init.card_id
        part_card_id = uc_part.card_id
        card_init = await session.get(Card, init_card_id)
        card_part = await session.get(Card, part_card_id)

        init_already = await UserService.owns_card(session, init_id, part_card_id)
        part_already = await UserService.owns_card(session, part_id, init_card_id)

        # Pending takliflarni o'chirishdan oldin coinlarni qaytaramiz
        now = utcnow()
        pending_offers = (
            await session.execute(
                select(Offer).where(
                    Offer.user_card_id.in_([init_uc_id, part_uc_id]),
                    Offer.status == "pending",
                )
            )
        ).scalars().all()
        for off in pending_offers:
            off.status = "cancelled"
            off.resolved_at = now
            if getattr(off, "offer_type", "coins") == "card" and getattr(off, "offered_user_card_id", None):
                await session.execute(
                    update(UserCard)
                    .where(UserCard.id == off.offered_user_card_id)
                    .values(is_locked=False, card_state="OWNED", updated_at=now)
                )
            elif int(off.amount or 0) > 0:
                await UserService.credit_coins(
                    session=session,
                    user_id=off.buyer_id,
                    amount=int(off.amount),
                    tx_type="offer_refund",
                    description="Card traded - offer refunded",
                    reference_id=f"offer:{off.id}",
                )

        trade.partner_uc_id = part_uc_id
        trade.status = "accepted"

        await AuctionWishlistService.record_history(
            session, init_card_id, "traded", init_uc_id, init_id, part_id
        )
        await AuctionWishlistService.record_history(
            session, part_card_id, "traded", part_uc_id, part_id, init_id
        )

        # Atomik swap yoki dublikat birlashtirish (+1 daraja)
        dup_notes = []
        if part_already and card_init is not None:
            dup_p = await CardLevelService.apply_duplicate(session, part_id, card_init)
            await session.delete(uc_init)
            if dup_p is not None and not dup_p.maxed:
                dup_notes.append(f"• {card_init.character_name}: {dup_p.level_before} → {dup_p.level_after} daraja")
        else:
            uc_init.user_id = part_id
            uc_init.is_locked = False
            uc_init.is_favorite = False
            uc_init.is_showcased = False
            uc_init.card_state = "OWNED"
            uc_init.acquired_via = "trade"
            uc_init.acquired_price_coins = 0
            uc_init.acquired_price_stars = 0

        if init_already and card_part is not None:
            dup_i = await CardLevelService.apply_duplicate(session, init_id, card_part)
            await session.delete(uc_part)
            if dup_i is not None and not dup_i.maxed:
                dup_notes.append(f"• {card_part.character_name}: {dup_i.level_before} → {dup_i.level_after} daraja")
        else:
            uc_part.user_id = init_id
            uc_part.is_locked = False
            uc_part.is_favorite = False
            uc_part.is_showcased = False
            uc_part.card_state = "OWNED"
            uc_part.acquired_via = "trade"
            uc_part.acquired_price_coins = 0
            uc_part.acquired_price_stars = 0

        # ADOLAT: ikki akkaunt orasida aylantirib XP/ball/savdo sonini oshirib bo'lmaydi
        from services.fair_rating import REASON_TEXT, peer_gate

        rewarded, why = await peer_gate(session, "trade", init_id, part_id, init_card_id)
        if rewarded:
            partners_before = int(
                (
                    await session.execute(
                        select(func.count(CardTrade.id)).where(
                            CardTrade.status == "accepted",
                            CardTrade.id != trade.id,
                            or_(
                                and_(CardTrade.initiator_user_id == init_id, CardTrade.partner_user_id == part_id),
                                and_(CardTrade.initiator_user_id == part_id, CardTrade.partner_user_id == init_id),
                            ),
                        )
                    )
                ).scalar_one()
                or 0
            )
            if partners_before == 0:  # savdo soni = necha XIL odam bilan almashgani
                await session.execute(
                    update(User).where(User.id.in_([init_id, part_id])).values(trade_count=User.trade_count + 1)
                )
            await UserService.recompute_card_counts(session, init_id, add_xp=25)
            await UserService.recompute_card_counts(session, part_id, add_xp=25)
            await GameplayService.add_season_points(session, init_id, points=20, xp=25, trade_done=True, source="trade")
            await GameplayService.add_season_points(session, part_id, points=20, xp=25, trade_done=True, source="trade")
        else:
            await UserService.recompute_card_counts(session, init_id)
            await UserService.recompute_card_counts(session, part_id)
        await session.flush()
        msg = "🤝 Almashuv muvaffaqiyatli yakunlandi!"
        if not rewarded:
            msg += f"\nℹ️ Bu almashuvdan XP va ball berilmadi: {REASON_TEXT.get(why or '', 'adolat qoidasi')}."
        if dup_notes:
            msg += "\n🔁 Dublikatlar darajaga qo‘shildi:\n" + "\n".join(dup_notes)
        return True, msg

    @staticmethod
    async def cancel_trade(
        session: AsyncSession, trade_id: int, initiator_id: int
    ) -> Tuple[bool, str]:
        trade = await session.get(CardTrade, trade_id, with_for_update=True, populate_existing=True)
        if trade is None or trade.initiator_user_id != initiator_id:
            return False, "Almashuv taklifi topilmadi."
        if trade.status != "pending_pick":
            return False, "Bu almashuv allaqachon yakunlangan yoki bekor qilingan."
        trade.status = "cancelled"
        uc = await session.get(UserCard, trade.initiator_uc_id)
        if uc and uc.is_locked:
            uc.is_locked = False
            uc.card_state = "OWNED"
        await session.flush()
        return True, "✅ Almashuv taklifi bekor qilindi va kartangiz qulfdan chiqarildi."

    @staticmethod
    async def expire_stale_trades(session: AsyncSession) -> int:
        now = utcnow()
        stale = list(
            (
                await session.execute(
                    select(CardTrade).where(
                        CardTrade.status == "pending_pick",
                        CardTrade.expires_at <= now,
                    ).with_for_update(skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        count = 0
        for tr in stale:
            tr.status = "expired"
            uc = await session.get(UserCard, tr.initiator_uc_id)
            if uc and uc.is_locked:
                uc.is_locked = False
                uc.card_state = "OWNED"
            count += 1
        if count:
            await session.flush()
        return count
