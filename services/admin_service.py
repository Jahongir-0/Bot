from datetime import timedelta
from typing import Dict, List, Optional, Tuple

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from models.admin import AdminAction, Ban
from models.base import utcnow
from models.card import Card
from models.event import Event
from models.group import Group, GroupMember
from models.market import CardListing, Offer
from models.user import User
from models.user_card import UserCard
from services.user_service import InsufficientCoinsError, UserService
from utils.grouping import anime_key, character_key, get_anime_key_of, get_character_key_of, get_group_reps
from utils.constants import MEDIA_GROUPS, list_rarities, media_group_types


class AdminService:
    @staticmethod
    async def is_protected_admin_user(session: AsyncSession, user: User) -> bool:
        from config.settings import get_settings
        from models.v2_features import AdminRole

        if user is None:
            return False
        settings = get_settings()
        if user.telegram_id in settings.admin_ids:
            return True
        if user.username and user.username.lower() in settings.admin_usernames:
            return True
        role = (
            await session.execute(
                select(AdminRole.id)
                .where(AdminRole.telegram_id == user.telegram_id, AdminRole.is_active.is_(True))
                .limit(1)
            )
        ).scalar_one_or_none()
        return role is not None

    @staticmethod
    async def get_hidden_admin_tg_ids(session: AsyncSession) -> List[int]:
        """Reyting/qidiruv/statistikada KO'RINMASLIGI belgilangan adminlar (Telegram ID). Standart: hech kim (hamma ko'rinadi)."""
        from services.settings_service import SettingsService

        raw = await SettingsService.get_value(session, "admin_hidden_ids", [])
        out: List[int] = []
        for x in raw if isinstance(raw, list) else []:
            try:
                out.append(int(x))
            except (TypeError, ValueError):
                continue
        return out

    @staticmethod
    async def get_excluded_admin_user_ids(session: AsyncSession) -> List[int]:
        """Hisobotlardan chiqariladigan foydalanuvchilar: faqat o'zi «yashirin» deb belgilagan adminlar."""
        hidden = await AdminService.get_hidden_admin_tg_ids(session)
        if not hidden:
            return []
        rows = (await session.execute(select(User.id).where(User.telegram_id.in_(hidden)))).scalars().all()
        return [int(uid) for uid in rows]

    @staticmethod
    async def ensure_admins_unbanned(session: AsyncSession) -> int:
        from sqlalchemy import or_
        from config.settings import get_settings
        from models.v2_features import AdminRole

        settings = get_settings()
        tg_ids = set(settings.admin_ids)
        role_tgs = (
            await session.execute(select(AdminRole.telegram_id).where(AdminRole.is_active.is_(True)))
        ).scalars().all()
        tg_ids.update(int(x) for x in role_tgs if x)

        conds = []
        if tg_ids:
            conds.append(User.telegram_id.in_(list(tg_ids)))
        if settings.admin_usernames:
            conds.append(func.lower(User.username).in_([u.lower() for u in settings.admin_usernames]))
        if not conds:
            return 0

        admins = (await session.execute(select(User).where(or_(*conds)))).scalars().all()
        healed = 0
        now = utcnow()
        for adm in admins:
            if adm.is_banned or adm.is_frozen or adm.ban_until is not None:
                adm.is_banned = False
                adm.is_frozen = False
                adm.ban_until = None
                adm.ban_reason = None
                active_bans = (
                    await session.execute(select(Ban).where(Ban.user_id == adm.id, Ban.is_active.is_(True)))
                ).scalars().all()
                for b in active_bans:
                    b.is_active = False
                    b.unbanned_at = now
                healed += 1
        if healed:
            await session.flush()
        return healed

    @staticmethod
    async def log_action(
        session: AsyncSession,
        admin_telegram_id: int,
        action_type: str,
        target_type: str,
        target_id: Optional[str] = None,
        details: Optional[dict] = None,
    ) -> None:
        from services.admin_staff_logic import canonical_action

        action_type, details = canonical_action(action_type, details)
        session.add(
            AdminAction(
                admin_telegram_id=admin_telegram_id,
                action_type=action_type,
                target_type=target_type,
                target_id=target_id,
                details=details or {},
            )
        )
        await session.flush()
        from services.admin_staff_service import AdminStaffService  # XP + xavf nazorati

        await AdminStaffService.record_action(session, admin_telegram_id, action_type, target_type, target_id, details)

    @staticmethod
    async def get_global_stats(session: AsyncSession) -> Dict[str, int]:
        total_users = int((await session.execute(select(func.count(User.id)))).scalar_one() or 0)
        banned_users = int(
            (await session.execute(select(func.count(User.id)).where(User.is_banned.is_(True)))).scalar_one() or 0
        )
        total_groups = int((await session.execute(select(func.count(Group.id)).where(Group.is_active.is_(True), Group.bot_status == "active"))).scalar_one() or 0)
        total_cards = int(
            (await session.execute(select(func.count(Card.id)).where(Card.is_deleted.is_(False)))).scalar_one() or 0
        )
        total_copies = int((await session.execute(select(func.count(UserCard.id)))).scalar_one() or 0)
        active_listings = int(
            (
                await session.execute(
                    select(func.count(CardListing.id)).where(CardListing.status == "active")
                )
            ).scalar_one()
            or 0
        )
        total_coins = int((await session.execute(select(func.sum(User.coins)))).scalar_one() or 0)

        return {
            "total_users": total_users,
            "banned_users": banned_users,
            "total_groups": total_groups,
            "total_cards": total_cards,
            "total_copies": total_copies,
            "active_listings": active_listings,
            "total_coins": total_coins,
        }

    @staticmethod
    async def get_user_groups(session: AsyncSession, user_id: int) -> List[str]:
        rows = (
            await session.execute(
                select(Group.title)
                .join(GroupMember, GroupMember.group_id == Group.id)
                .where(GroupMember.user_id == user_id)
            )
        ).scalars().all()
        return list(rows)

    @staticmethod
    async def adjust_user_coins(
        session: AsyncSession,
        admin_telegram_id: int,
        user_id: int,
        delta: int,
    ) -> Tuple[bool, str, int]:
        if delta == 0:
            return False, "Miqdor 0 bo‘lishi mumkin emas.", 0
        if delta > 0:
            new_bal = await UserService.credit_coins(
                session=session,
                user_id=user_id,
                amount=delta,
                tx_type="admin_grant",
                description=f"Admin +{delta} coins",
                reference_id=f"admin:{admin_telegram_id}",
            )
        else:
            try:
                new_bal = await UserService.debit_coins(
                    session=session,
                    user_id=user_id,
                    amount=abs(delta),
                    tx_type="admin_deduct",
                    description=f"Admin {delta} coins",
                    reference_id=f"admin:{admin_telegram_id}",
                )
            except InsufficientCoinsError:
                return False, "Foydalanuvchida buncha coin yo‘q (manfiy balansga ruxsat yo‘q).", 0

        await AdminService.log_action(
            session,
            admin_telegram_id,
            "adjust_coins",
            "user",
            str(user_id),
            {"delta": delta, "balance_after": new_bal},
        )
        return True, f"Balans yangilandi: {new_bal:,} 🪙", new_bal

    @staticmethod
    async def give_card_to_user(
        session: AsyncSession,
        admin_telegram_id: int,
        user_id: int,
        card_id: int,
        acquired_price_coins: Optional[int] = None,
        level: Optional[int] = None,
    ) -> Optional[Card]:
        from services.card_level_service import CardLevelService
        from services.settings_service import SettingsService

        card = await session.get(Card, card_id)
        user = await session.get(User, user_id)
        if card is None or user is None:
            return None
        dup = None
        from services.card_cycle_service import CardCycleService

        CardCycleService.mark_admin_used(card)  # admin ishlatdi: qolgan nusxalar tashlanmaydi
        if await UserService.owns_card(session, user_id, card_id):
            dup = await CardLevelService.apply_duplicate(session, user.id, card)
        else:
            if acquired_price_coins is None:
                rcfg = await SettingsService.get_rarity_config(session)
                acq_price = CardLevelService.rank_value_for_card(card, rcfg)
            else:
                acq_price = max(0, int(acquired_price_coins))
            grant_lvl = max(1, int(level if level is not None else (getattr(card, "preset_level", 1) or 1)))
            try:
                async with session.begin_nested():
                    new_uc = UserCard(
                        user_id=user.id,
                        card_id=card.id,
                        level=grant_lvl,
                        acquired_via="admin_grant",
                        acquired_price_coins=acq_price,
                    )
                    session.add(new_uc)
                    await session.flush()
                    new_uc.serial_number = 10000 + new_uc.id
            except IntegrityError:
                # A concurrent grant may commit after owns_card() checked the
                # table. Treat that row as the owned card and apply the normal
                # duplicate-card behavior without poisoning this transaction.
                existing = (
                    await session.execute(
                        select(UserCard).where(
                            UserCard.user_id == user.id,
                            UserCard.card_id == card.id,
                        )
                    )
                ).scalar_one_or_none()
                if existing is None:
                    raise
                dup = await CardLevelService.apply_duplicate(session, user.id, card)
        await UserService.recompute_card_counts(session, user.id, add_xp=10)
        await AdminService.log_action(
            session,
            admin_telegram_id,
            "give_card",
            "user",
            str(user.id),
            {
                "card_id": card.id,
                "card_code": card.card_code,
                "duplicate_level_up": dup.level_after if dup else None,
            },
        )
        await session.flush()
        return card

    @staticmethod
    async def _revoke_user_card(session: AsyncSession, admin_telegram_id: int, uc: UserCard) -> None:
        """Bitta karta nusxasini foydalanuvchidan olib tashlaydi va uni qayta tashlash/tarqatish uchun bo'shatadi."""
        from models.v2_features import CardHistory

        user_id, card_id = uc.user_id, uc.card_id
        # Bu nusxaga yuborilgan faol takliflar escrow coin ushlab turadi: o'chirishdan oldin qaytaramiz
        now = utcnow()
        pending = (await session.execute(select(Offer).where(Offer.user_card_id == uc.id, Offer.status == "pending"))).scalars().all()
        for off in pending:
            off.status = "cancelled"
            off.resolved_at = now
            from services.offer_service import OfferService

            await OfferService.refund_or_unlock_offer(session, off, "offer_refund", "Card removed by admin - offer refunded")
        await session.execute(update(Offer).where(Offer.user_card_id == uc.id).values(user_card_id=None))
        card = await session.get(Card, card_id)
        if card is not None:
            session.add(
                CardHistory(
                    card_id=card.id,
                    user_card_id=None,
                    event_type="admin_revoked",
                    from_user_id=user_id,
                    to_user_id=None,
                    details={"user_card_id": uc.id, "admin_telegram_id": admin_telegram_id},
                )
            )
        await session.delete(uc)
        await session.flush()
        from services.card_cycle_service import CardCycleService

        await CardCycleService.release_copy(session, card_id)

    @staticmethod
    async def remove_card_from_user(
        session: AsyncSession,
        admin_telegram_id: int,
        user_id: int,
        card_id: int,
    ) -> bool:
        uc = (
            await session.execute(
                select(UserCard)
                .where(UserCard.user_id == user_id, UserCard.card_id == card_id, UserCard.is_locked.is_(False))
                .limit(1)
            )
        ).scalar_one_or_none()
        if uc is None:
            return False
        uc_id = uc.id
        await AdminService._revoke_user_card(session, admin_telegram_id, uc)
        await UserService.recompute_card_counts(session, user_id)
        await AdminService.log_action(session, admin_telegram_id, "remove_card", "user", str(user_id), {"card_id": card_id, "user_card_id": uc_id})
        return True

    @staticmethod
    async def remove_all_cards_from_user(session: AsyncSession, admin_telegram_id: int, user_id: int) -> Tuple[int, int]:
        """Foydalanuvchining HAMMA kartalarini bir yo'la oladi. (olingan nusxalar, qulflangani sababli qolganlar)."""
        rows = (await session.execute(select(UserCard).where(UserCard.user_id == user_id, UserCard.is_locked.is_(False)))).scalars().all()
        locked_left = int(
            (await session.execute(select(func.count(UserCard.id)).where(UserCard.user_id == user_id, UserCard.is_locked.is_(True)))).scalar_one() or 0
        )
        n = 0
        for uc in rows:
            await AdminService._revoke_user_card(session, admin_telegram_id, uc)
            n += 1
        if n:
            await UserService.recompute_card_counts(session, user_id)
        await AdminService.log_action(session, admin_telegram_id, "remove_all_cards", "user", str(user_id), {"removed": n, "locked_left": locked_left})
        return n, locked_left

    @staticmethod
    async def remove_all_coins_from_user(session: AsyncSession, admin_telegram_id: int, user_id: int) -> int:
        """Foydalanuvchining butun balansini yechib oladi. Yechilgan miqdorni qaytaradi."""
        user = await session.get(User, user_id)
        if user is None or int(user.coins or 0) <= 0:
            return 0
        amount = int(user.coins)
        ok, _msg, _bal = await AdminService.adjust_user_coins(session, admin_telegram_id, user_id, -amount)
        return amount if ok else 0

    @staticmethod
    async def set_global_ban(
        session: AsyncSession,
        admin_telegram_id: int,
        user_id: int,
        ban: bool,
        reason: str = "Admin qarori",
    ) -> Optional[User]:
        user = await session.get(User, user_id)
        if user is None:
            return None
        if ban and await AdminService.is_protected_admin_user(session, user):
            raise PermissionError("Bu admin! Uni ban qilib bo‘lmaydi.")
        user.is_banned = ban
        if not ban:
            user.ban_until = None
            user.ban_reason = None
        now = utcnow()
        if ban:
            session.add(
                Ban(
                    user_id=user.id,
                    banned_by_telegram_id=admin_telegram_id,
                    reason=reason,
                    is_active=True,
                )
            )
        else:
            active_bans = (
                await session.execute(
                    select(Ban).where(Ban.user_id == user.id, Ban.is_active.is_(True))
                )
            ).scalars().all()
            for b in active_bans:
                b.is_active = False
                b.unbanned_at = now

        await AdminService.log_action(
            session,
            admin_telegram_id,
            "ban_user" if ban else "unban_user",
            "user",
            str(user.id),
            {"reason": reason},
        )
        await session.flush()
        return user

    @staticmethod
    async def create_event(
        session: AsyncSession,
        admin_telegram_id: int,
        name: str,
        duration_hours: int,
        coin_multiplier: float = 1.0,
        boosted_rarity: Optional[str] = None,
        rarity_weight_multiplier: float = 1.0,
    ) -> Event:
        now = utcnow()
        ev = Event(
            name=name[:128],
            description=f"{coin_multiplier}x coins" + (f" | {boosted_rarity} x{rarity_weight_multiplier}" if boosted_rarity else ""),
            coin_multiplier=max(1.0, coin_multiplier),
            boosted_rarity=boosted_rarity,
            rarity_weight_multiplier=max(1.0, rarity_weight_multiplier),
            starts_at=now,
            ends_at=now + timedelta(hours=max(1, duration_hours)),
            is_active=True,
        )
        session.add(ev)
        await session.flush()
        await AdminService.log_action(
            session,
            admin_telegram_id,
            "create_event",
            "event",
            str(ev.id),
            {"name": ev.name, "hours": duration_hours},
        )
        return ev

    @staticmethod
    async def filter_cards(
        session: AsyncSession,
        filter_mode: str = "all",
        query: str = "",
        page: int = 1,
        page_size: int = 5,
    ) -> Tuple[List[Card], int]:
        stmt = select(Card).where(Card.is_deleted.is_(False))
        cnt_stmt = select(func.count(Card.id)).where(Card.is_deleted.is_(False))

        if filter_mode == "available":
            stmt = stmt.where(Card.is_available.is_(True))
            cnt_stmt = cnt_stmt.where(Card.is_available.is_(True))
        elif filter_mode == "disabled":
            stmt = stmt.where(Card.is_available.is_(False))
            cnt_stmt = cnt_stmt.where(Card.is_available.is_(False))
        elif filter_mode == "rarity" and query:
            stmt = stmt.where(func.lower(Card.rarity) == query.lower())
            cnt_stmt = cnt_stmt.where(func.lower(Card.rarity) == query.lower())
        elif filter_mode == "search" and query:
            pat = f"%{query}%"
            stmt = stmt.where(Card.character_name.ilike(pat) | Card.anime_name.ilike(pat))
            cnt_stmt = cnt_stmt.where(Card.character_name.ilike(pat) | Card.anime_name.ilike(pat))

        total = int((await session.execute(cnt_stmt)).scalar_one() or 0)
        offset = (max(1, page) - 1) * page_size
        cards = list(
            (await session.execute(stmt.order_by(Card.id.desc()).offset(offset).limit(page_size)))
            .scalars()
            .all()
        )
        return cards, total

    # ------------------------------------------------------------------
    # Guruhlangan ro'yxat: anime bo'limi -> personaj -> kartalar (variantlar)
    # ------------------------------------------------------------------
    @staticmethod
    def _availability_clause(filter_mode: str):
        if filter_mode == "available":
            return Card.is_available.is_(True)
        if filter_mode == "disabled":
            return Card.is_available.is_(False)
        return None

    @staticmethod
    async def get_anime_sections(
        session: AsyncSession,
        filter_mode: str = "all",
        page: int = 1,
        page_size: int = 6,
    ) -> Tuple[List[dict], int]:
        stmt = (
            select(
                func.min(Card.id),
                func.min(Card.anime_name),
                func.count(func.distinct(character_key())),
                func.count(func.distinct(Card.id)),
                func.count(UserCard.id),
            )
            .outerjoin(UserCard, UserCard.card_id == Card.id)
            .where(Card.is_deleted.is_(False))
            .group_by(anime_key())
            .order_by(func.min(Card.anime_name).asc())
        )
        clause = AdminService._availability_clause(filter_mode)
        if clause is not None:
            stmt = stmt.where(clause)
        rows = (await session.execute(stmt)).all()
        total = len(rows)
        start = (max(1, page) - 1) * page_size
        items = [
            {"rep_id": int(r[0]), "name": str(r[1]), "characters": int(r[2]), "cards": int(r[3]), "copies": int(r[4])}
            for r in rows[start : start + page_size]
        ]
        return items, total

    @staticmethod
    async def get_anime_characters(
        session: AsyncSession,
        anime_rep_id: int,
        filter_mode: str = "all",
        page: int = 1,
        page_size: int = 6,
    ) -> Optional[Tuple[str, List[dict], int]]:
        a_key = await get_anime_key_of(session, anime_rep_id)
        if a_key is None:
            return None
        stmt = (
            select(
                func.min(Card.id),
                func.min(Card.character_name),
                func.min(Card.anime_name),
                func.count(func.distinct(Card.id)),
                func.count(UserCard.id),
                func.count(func.distinct(UserCard.user_id)),
            )
            .outerjoin(UserCard, UserCard.card_id == Card.id)
            .where(Card.is_deleted.is_(False), anime_key() == a_key)
            .group_by(character_key())
            .order_by(func.min(Card.character_name).asc())
        )
        clause = AdminService._availability_clause(filter_mode)
        if clause is not None:
            stmt = stmt.where(clause)
        rows = (await session.execute(stmt)).all()
        if not rows:
            return None
        total = len(rows)
        start = (max(1, page) - 1) * page_size
        items = [
            {
                "rep_id": int(r[0]),
                "name": str(r[1]),
                "cards": int(r[3]),
                "copies": int(r[4]),
                "owners": int(r[5]),
            }
            for r in rows[start : start + page_size]
        ]
        return str(rows[0][2]), items, total

    @staticmethod
    async def get_character_cards(
        session: AsyncSession,
        char_rep_id: int,
        filter_mode: str = "all",
    ) -> Optional[Tuple[str, str, List[Tuple[Card, int, int]], int]]:
        """Personajning barcha kartalari: [(Card, nusxalar, egalar)], anime_rep_id bilan."""
        a_key = await get_anime_key_of(session, char_rep_id)
        c_key = await get_character_key_of(session, char_rep_id)
        if a_key is None or c_key is None:
            return None
        stmt = (
            select(Card, func.count(UserCard.id), func.count(func.distinct(UserCard.user_id)))
            .outerjoin(UserCard, UserCard.card_id == Card.id)
            .where(Card.is_deleted.is_(False), anime_key() == a_key, character_key() == c_key)
            .group_by(Card.id)
            .order_by(Card.id.asc())
        )
        clause = AdminService._availability_clause(filter_mode)
        if clause is not None:
            stmt = stmt.where(clause)
        rows = (await session.execute(stmt)).all()
        if not rows:
            return None
        reps = await get_group_reps(session, char_rep_id)
        anime_rep = reps[0] if reps else char_rep_id
        cards = [(r[0], int(r[1]), int(r[2])) for r in rows]
        return cards[0][0].character_name, cards[0][0].anime_name, cards, anime_rep

    @staticmethod
    async def get_card_group_reps(session: AsyncSession, card_id: int) -> Optional[Tuple[int, int]]:
        return await get_group_reps(session, card_id)

    @staticmethod
    async def get_card_ownership_and_drops(
        session: AsyncSession,
        card_id: int,
    ) -> Tuple[List[Tuple[str, int]], int]:
        """Returns ([(owner_display_name, qty), ...], total_drops_sent)."""
        from models.schedule import ActiveDrop

        owner_rows = (
            await session.execute(
                select(User.username, User.first_name, User.telegram_id, func.count(UserCard.id))
                .join(UserCard, UserCard.user_id == User.id)
                .where(UserCard.card_id == card_id)
                .group_by(User.id, User.username, User.first_name, User.telegram_id)
                .order_by(func.count(UserCard.id).desc())
            )
        ).all()
        owners = []
        for uname, fname, tg_id, cnt in owner_rows:
            label = f"@{uname}" if uname else (fname or str(tg_id))
            owners.append((label, int(cnt)))

        drops_sent = int(
            (
                await session.execute(
                    select(func.count(ActiveDrop.id)).where(ActiveDrop.card_id == card_id)
                )
            ).scalar_one()
            or 0
        )
        return owners, drops_sent

    @staticmethod
    async def get_users_paginated(
        session: AsyncSession,
        filter_mode: str = "all",
        page: int = 1,
        page_size: int = 6,
    ) -> Tuple[List[User], int]:
        stmt = select(User)
        cnt_stmt = select(func.count(User.id))
        if filter_mode == "active":
            stmt = stmt.where(User.is_banned.is_(False))
            cnt_stmt = cnt_stmt.where(User.is_banned.is_(False))
        elif filter_mode == "banned":
            stmt = stmt.where(User.is_banned.is_(True))
            cnt_stmt = cnt_stmt.where(User.is_banned.is_(True))

        total = int((await session.execute(cnt_stmt)).scalar_one() or 0)
        offset = (max(1, page) - 1) * page_size
        users = list(
            (await session.execute(stmt.order_by(User.last_activity.desc()).offset(offset).limit(page_size)))
            .scalars()
            .all()
        )
        return users, total

    @staticmethod
    async def get_user_cards_for_admin(
        session: AsyncSession,
        user_id: int,
        limit: int = 12,
        offset: int = 0,
    ) -> List[Tuple[Card, int]]:
        rows = (
            await session.execute(
                select(Card, func.count(UserCard.id))
                .join(UserCard, UserCard.card_id == Card.id)
                .where(UserCard.user_id == user_id, UserCard.is_locked.is_(False))
                .group_by(Card.id)
                .order_by(func.count(UserCard.id).desc(), Card.id.asc())
                .offset(offset)
                .limit(limit)
            )
        ).all()
        return [(r[0], int(r[1])) for r in rows]

    @staticmethod
    async def count_user_card_kinds_for_admin(session: AsyncSession, user_id: int) -> int:
        return int(
            (
                await session.execute(
                    select(func.count(func.distinct(UserCard.card_id))).where(
                        UserCard.user_id == user_id, UserCard.is_locked.is_(False)
                    )
                )
            ).scalar_one()
            or 0
        )

    @staticmethod
    async def get_upcoming_schedules_all_groups(
        session: AsyncSession,
        limit: int = 15,
    ) -> List[tuple]:
        from models.schedule import DropSchedule

        rows = (
            await session.execute(
                select(DropSchedule, Group, Card)
                .join(Group, Group.id == DropSchedule.group_id)
                .outerjoin(Card, Card.id == DropSchedule.card_id)
                .where(DropSchedule.status == "pending")
                .order_by(DropSchedule.scheduled_at.asc())
                .limit(limit)
            )
        ).all()
        return list(rows)

    _MEDIA_GROUPS = {key: list(g.types) for key, g in MEDIA_GROUPS.items()}

    @staticmethod
    async def _card_tab_conds(session: AsyncSession, tab: str) -> list:
        """Kartalar ro'yxati bo'limlari (filtrlari) sharti. Har bir karta o'z joyida chiqadi:

        - sent_group: guruhga tashlanganlar
        - not_sent: hali tashlanmaganlar, lekin TUSHISHI MUMKINLARI (tushmaydigan rank/yopiq/maxsus kartalar chiqmaydi)
        - owned / unowned: userda bor / hech kimda yo'q (egasiz)
        - in_auction, event, prize (maxsus sovrin kartalari), media guruhlari, rank.<nom>
        """
        from models.v2_features import Auction
        from services.card_level_service import CardLevelService

        conds = [Card.is_deleted.is_(True)] if tab == "deleted" else [Card.is_deleted.is_(False)]
        if tab.startswith("evcat."):
            tail = tab.split(".", 1)[1]
            conds.append(Card.event_category_id == int(tail)) if tail.isdigit() else conds.append(Card.event_category_id.is_not(None))
            return conds
        if tab.startswith("rank."):
            conds.append(func.lower(Card.rarity) == tab.split(".", 1)[1].strip().lower())
            conds.append(Card.event_category_id.is_(None))  # event kartalari rank ro'yxatida emas, o'z bo'limida chiqadi
            return conds
        if tab not in ("all", "prize", "deleted", "owned"):
            conds.append(Card.card_state != "PRIZE")  # sovrin kartalari boshqa ro'yxatlarda chiqmaydi
        if tab == "sent_group":
            conds.append(Card.dropped_count > 0)
        elif tab == "not_sent":
            mults = await CardLevelService.get_drop_mults(session)
            blocked = [r.lower() for r in list_rarities() if CardLevelService.rarity_mult(mults, r) <= 0]
            blocked.append("eternal")
            conds += [
                Card.dropped_count == 0,
                Card.is_event_card.is_(False),
                Card.is_available.is_(True),
                Card.drop_weight > 0,
                func.lower(Card.rarity).not_in(blocked),
            ]
        elif tab == "owned":
            conds.append(Card.id.in_(select(UserCard.card_id).distinct()))
        elif tab == "unowned":
            conds.append(~Card.id.in_(select(UserCard.card_id).distinct()))
        elif tab == "in_auction":
            conds.append((Card.card_state == "AUCTION") | Card.id.in_(select(Auction.card_id).where(Auction.status == "active").distinct()))
        elif tab == "event":
            conds.append(Card.is_event_card.is_(True))
        elif tab == "limited":
            conds.append(Card.limited_copies.is_not(None))
        elif tab == "prize":
            conds.append((Card.card_state == "PRIZE") | (func.lower(Card.rarity) == "eternal"))
        elif tab in AdminService._MEDIA_GROUPS:
            conds.append(Card.media_type.in_(AdminService._MEDIA_GROUPS[tab]))
        return conds

    @staticmethod
    async def get_v2_cards_by_tab(
        session: AsyncSession,
        tab: str = "all",
        query: str = "",
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[List[Card], int]:
        from models.schedule import ActiveDrop

        conds = await AdminService._card_tab_conds(session, tab)

        rel = None
        if query.strip():
            from services.search_service import _tokens_cond, relevance_order
            from utils.search_text import tokenize

            q = query.strip()
            if q.isdigit():
                conds.append((Card.id == int(q)) | (func.lower(Card.card_code) == f"crd-{int(q):04d}"))
            else:
                toks = tokenize(q)
                if toks:
                    # har bir so'z nomda / animeda / taxallusda / kodda bo'lishi kerak (tartibdan qat'i nazar)
                    conds.append(await _tokens_cond(session, toks, "any"))
                else:
                    pat = f"%{q}%"
                    conds.append(Card.character_name.ilike(pat) | Card.anime_name.ilike(pat) | Card.card_code.ilike(pat))
                rel = relevance_order("any", q)

        total = int((await session.execute(select(func.count(Card.id)).where(*conds))).scalar_one() or 0)
        offset = (max(1, page) - 1) * page_size
        if tab == "sent_group":
            last_drop_sq = (
                select(ActiveDrop.card_id.label("cid"), func.max(ActiveDrop.created_at).label("last_dt"))
                .group_by(ActiveDrop.card_id)
                .subquery()
            )
            stmt = (
                select(Card)
                .outerjoin(last_drop_sq, last_drop_sq.c.cid == Card.id)
                .where(*conds)
                .order_by(last_drop_sq.c.last_dt.desc().nullslast(), Card.id.desc())
                .offset(offset)
                .limit(page_size)
            )
        else:
            order = ([rel] if rel is not None else []) + [Card.id.desc()]
            stmt = select(Card).where(*conds).order_by(*order).offset(offset).limit(page_size)

        cards = list((await session.execute(stmt)).scalars().all())
        return cards, total

    @staticmethod
    async def get_special_cards_paginated(session: AsyncSession, page: int = 1, page_size: int = 10) -> Tuple[List[Card], int]:
        """Maxsus sovrin / Eternal kartalar (egasiz) — bosh admin ularni auksion yoki eventga qo'sha oladi."""
        has_owner = select(UserCard.card_id).where(UserCard.card_id == Card.id).exists()
        conds = [Card.is_deleted.is_(False), ~has_owner, (Card.card_state == "PRIZE") | (func.lower(Card.rarity) == "eternal")]
        total = int((await session.execute(select(func.count(Card.id)).where(*conds))).scalar_one() or 0)
        rows = (await session.execute(select(Card).where(*conds).order_by(Card.id.desc()).offset((max(1, page) - 1) * page_size).limit(page_size))).scalars().all()
        return list(rows), total

    @staticmethod
    async def card_tab_counts(session: AsyncSession) -> Dict[str, int]:
        """Filtr tugmalaridagi sonlar (admin ko'rishi uchun)."""
        out: Dict[str, int] = {}
        for tab in ("all", "sent_group", "not_sent", "owned", "unowned", "in_auction", "event", "prize"):
            conds = await AdminService._card_tab_conds(session, tab)
            out[tab] = int((await session.execute(select(func.count(Card.id)).where(*conds))).scalar_one() or 0)
        for g, types in AdminService._MEDIA_GROUPS.items():
            out[g] = int(
                (await session.execute(select(func.count(Card.id)).where(Card.is_deleted.is_(False), Card.card_state != "PRIZE", Card.media_type.in_(types)))).scalar_one() or 0
            )
        rows = (
            await session.execute(
                select(func.lower(Card.rarity), func.count(Card.id))
                .where(Card.is_deleted.is_(False), Card.event_category_id.is_(None))
                .group_by(func.lower(Card.rarity))
            )
        ).all()
        for r, n in rows:
            out[f"rank.{r}"] = int(n)
        ev_rows = (
            await session.execute(
                select(Card.event_category_id, func.count(Card.id))
                .where(Card.is_deleted.is_(False), Card.event_category_id.is_not(None))
                .group_by(Card.event_category_id)
            )
        ).all()
        for cid, n in ev_rows:
            out[f"evcat.{cid}"] = int(n)
        return out

    @staticmethod
    async def card_owner_counts(session: AsyncSession, card_ids: List[int]) -> Dict[int, int]:
        if not card_ids:
            return {}
        rows = (
            await session.execute(select(UserCard.card_id, func.count(UserCard.id)).where(UserCard.card_id.in_(card_ids)).group_by(UserCard.card_id))
        ).all()
        return {int(c): int(n) for c, n in rows}

    @staticmethod
    async def card_acquire_breakdown(session: AsyncSession, card_id: int) -> Dict[str, int]:
        """Karta userlarga qanday yetib borgan: drop, sotib olish, sovg'a, event, auksion, admin va h.k."""
        rows = (
            await session.execute(select(UserCard.acquired_via, func.count(UserCard.id)).where(UserCard.card_id == card_id).group_by(UserCard.acquired_via))
        ).all()
        return {str(v or "drop"): int(n) for v, n in rows}

    @staticmethod
    async def get_card_admin_analytics(session: AsyncSession, card_id: int) -> Dict[str, int]:
        from models.v2_features import Auction, CardHistory, WishlistItem

        wish_cnt = int(
            (await session.execute(select(func.count(WishlistItem.id)).where(WishlistItem.card_id == card_id))).scalar_one()
            or 0
        )
        act_row = (
            await session.execute(
                select(func.count(CardListing.id), func.min(CardListing.price), func.max(CardListing.price)).where(
                    CardListing.card_id == card_id, CardListing.status == "active"
                )
            )
        ).first()
        active_cnt = int((act_row[0] if act_row else 0) or 0)
        active_min = int((act_row[1] if act_row else 0) or 0)
        active_max = int((act_row[2] if act_row else 0) or 0)

        sold_row = (
            await session.execute(
                select(func.count(CardListing.id), func.avg(CardListing.price)).where(
                    CardListing.card_id == card_id, CardListing.status == "sold"
                )
            )
        ).first()
        sold_cnt = int((sold_row[0] if sold_row else 0) or 0)
        avg_sold = int(round(float(sold_row[1]))) if (sold_row and sold_row[1] is not None) else 0

        if sold_cnt == 0:
            hist_row = (
                await session.execute(
                    select(func.count(CardHistory.id), func.avg(CardHistory.price)).where(
                        CardHistory.card_id == card_id,
                        CardHistory.event_type.in_(["sold_market", "sold_to_bot", "bot_store_buy", "auction_won"]),
                        CardHistory.price.is_not(None),
                    )
                )
            ).first()
            if hist_row and int(hist_row[0] or 0) > 0:
                sold_cnt = int(hist_row[0] or 0)
                avg_sold = int(round(float(hist_row[1] or 0)))

        active_auc = int(
            (
                await session.execute(
                    select(func.count(Auction.id)).where(Auction.card_id == card_id, Auction.status == "active")
                )
            ).scalar_one()
            or 0
        )
        return {
            "wishlist": wish_cnt,
            "market_active": active_cnt,
            "market_min": active_min,
            "market_max": active_max,
            "sold_count": sold_cnt,
            "avg_sold": avg_sold,
            "active_auction": active_auc,
        }

    @staticmethod
    async def get_v2_media_titles(
        session: AsyncSession,
        media_group: str = "anime",
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[List[Tuple[int, str, int]], int]:
        """Media nomlari card soni bo'yicha kamayish tartibida: [(rep_id, title, count)]."""
        conds = [Card.is_deleted.is_(False)]
        if media_group in MEDIA_GROUPS:
            conds.append(Card.media_type.in_(media_group_types(media_group)))

        rows = (
            await session.execute(
                select(func.min(Card.id), func.min(Card.anime_name), func.count(Card.id))
                .where(*conds)
                .group_by(anime_key())
                .order_by(func.count(Card.id).desc(), func.min(Card.anime_name).asc())
            )
        ).all()
        total = len(rows)
        start = (max(1, page) - 1) * page_size
        return [(int(r[0]), str(r[1]), int(r[2])) for r in rows[start : start + page_size]], total

    @staticmethod
    async def get_v2_cards_by_media_title(
        session: AsyncSession,
        media_group: str,
        rep_card_id: int,
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[str, List[Card], int]:
        a_key = await get_anime_key_of(session, rep_card_id)
        if a_key is None:
            return "", [], 0
        conds = [Card.is_deleted.is_(False), anime_key() == a_key]
        if media_group in MEDIA_GROUPS:
            conds.append(Card.media_type.in_(media_group_types(media_group)))

        total = int((await session.execute(select(func.count(Card.id)).where(*conds))).scalar_one() or 0)
        offset = (max(1, page) - 1) * page_size
        cards = list(
            (await session.execute(select(Card).where(*conds).order_by(Card.id.desc()).offset(offset).limit(page_size)))
            .scalars()
            .all()
        )
        title = cards[0].anime_name if cards else ""
        return title, cards, total

    @staticmethod
    async def get_undropped_cards_paginated(
        session: AsyncSession,
        page: int = 1,
        page_size: int = 20,
        query: str = "",
    ) -> Tuple[List[Card], int]:
        conds = [
            Card.is_deleted.is_(False),
            Card.is_available.is_(True),
            Card.is_event_card.is_(False),
            Card.dropped_count == 0,
        ]
        if query.strip():
            pat = f"%{query.strip()}%"
            conds.append(Card.character_name.ilike(pat) | Card.anime_name.ilike(pat) | Card.card_code.ilike(pat))
        total = int((await session.execute(select(func.count(Card.id)).where(*conds))).scalar_one() or 0)
        offset = (max(1, page) - 1) * page_size
        cards = list(
            (await session.execute(select(Card).where(*conds).order_by(Card.id.desc()).offset(offset).limit(page_size)))
            .scalars()
            .all()
        )
        return cards, total

    @staticmethod
    async def get_unowned_cards_paginated(
        session: AsyncSession,
        page: int = 1,
        page_size: int = 20,
        query: str = "",
    ) -> Tuple[List[Card], int]:
        """Hech kimda yo'q (egasiz) oddiy kartalar — admin berish uchun."""
        conds = [
            Card.is_deleted.is_(False),
            Card.is_available.is_(True),
            Card.is_event_card.is_(False),
            Card.card_state != "PRIZE",
            ~Card.id.in_(select(UserCard.card_id).distinct()),
        ]
        clean = query.strip().replace("%", "").replace("_", "")
        if clean:
            pat = f"%{clean}%"
            conds.append(Card.character_name.ilike(pat) | Card.anime_name.ilike(pat) | Card.card_code.ilike(pat))
        total = int((await session.execute(select(func.count(Card.id)).where(*conds))).scalar_one() or 0)
        pages = max(1, -(-total // page_size))
        offset = (min(max(1, page), pages) - 1) * page_size
        cards = list(
            (await session.execute(select(Card).where(*conds).order_by(Card.id.desc()).offset(offset).limit(page_size)))
            .scalars()
            .all()
        )
        return cards, total

    @staticmethod
    async def search_users_for_admin(
        session: AsyncSession,
        query: str,
        limit: int = 20,
    ) -> List[User]:
        from sqlalchemy import and_, case, or_

        from utils.search_text import tokenize

        q = query.strip().lstrip("@")
        if not q:
            return []
        low = q.lower()
        conds = [User.username.ilike(f"%{q}%"), User.first_name.ilike(f"%{q}%")]
        toks = tokenize(q)
        if len(toks) > 1:
            # «Ali Valiyev» kabi ko'p so'zli qidiruv: har bir so'z ism yoki username da bo'lsa yetarli
            conds.append(and_(*[or_(User.first_name.ilike(f"%{t}%"), User.username.ilike(f"%{t}%")) for t in toks]))
        if q.isdigit():
            conds.append(User.telegram_id == int(q))
            conds.append(User.id == int(q))
        rank = case(
            (func.lower(User.username) == low, 0),
            (func.lower(User.first_name) == low, 1),
            (func.lower(User.username).like(f"{low}%"), 2),
            (func.lower(User.first_name).like(f"{low}%"), 3),
            else_=4,
        )
        return list(
            (
                await session.execute(
                    select(User).where(or_(*conds)).order_by(rank, User.last_activity.desc()).limit(limit)
                )
            )
            .scalars()
            .all()
        )

    @staticmethod
    async def get_users_for_card_grant(
        session: AsyncSession,
        admin_telegram_id: int,
        page: int = 1,
        page_size: int = 12,
        query: str = "",
    ) -> Tuple[List[User], int]:
        from sqlalchemy import case, or_

        conds = [User.is_banned.is_(False)]
        q = query.strip().lstrip("@")
        if q:
            q_conds = [User.username.ilike(f"%{q}%"), User.first_name.ilike(f"%{q}%")]
            if q.isdigit():
                q_conds.append(User.telegram_id == int(q))
                q_conds.append(User.id == int(q))
            conds.append(or_(*q_conds))

        total = int((await session.execute(select(func.count(User.id)).where(*conds))).scalar_one() or 0)
        offset = (max(1, page) - 1) * page_size
        self_first = case((User.telegram_id == admin_telegram_id, 0), else_=1)
        users = list(
            (
                await session.execute(
                    select(User)
                    .where(*conds)
                    .order_by(self_first.asc(), User.last_activity.desc(), User.id.asc())
                    .offset(offset)
                    .limit(page_size)
                )
            )
            .scalars()
            .all()
        )
        return users, total

    @staticmethod
    async def get_group_analytics(session: AsyncSession, group_id: int) -> dict:
        from models.schedule import ActiveDrop

        active_members = int(
            (await session.execute(select(func.count(GroupMember.id)).where(GroupMember.group_id == group_id))).scalar_one() or 0
        )
        total_drops = int(
            (await session.execute(select(func.count(ActiveDrop.id)).where(ActiveDrop.group_id == group_id))).scalar_one() or 0
        )
        claimed_drops = int(
            (
                await session.execute(
                    select(func.count(ActiveDrop.id)).where(ActiveDrop.group_id == group_id, ActiveDrop.claimed_by_user_id.is_not(None))
                )
            ).scalar_one()
            or 0
        )
        top_users = (
            await session.execute(
                select(User, func.count(ActiveDrop.id).label("cnt"))
                .join(ActiveDrop, ActiveDrop.claimed_by_user_id == User.id)
                .where(ActiveDrop.group_id == group_id)
                .group_by(User.id)
                .order_by(func.count(ActiveDrop.id).desc())
                .limit(10)
            )
        ).all()
        return {
            "active_members": active_members,
            "total_drops": total_drops,
            "claimed_drops": claimed_drops,
            "top_users": [(r[0], int(r[1])) for r in top_users],
        }

    @staticmethod
    async def get_v2_activity_report(session: AsyncSession) -> dict:
        from models.schedule import ActiveDrop
        from models.transaction import DailyReward
        from models.v2_features import GameSession, Quiz, SecurityIncident, SupportTicket

        now = utcnow()
        day_ago = now - timedelta(hours=24)
        today = now.date()

        active_users_24h = int(
            (await session.execute(select(func.count(User.id)).where(User.last_activity >= day_ago))).scalar_one() or 0
        )
        active_groups = int(
            (await session.execute(select(func.count(Group.id)).where(Group.is_active.is_(True)))).scalar_one() or 0
        )
        games_total = int(
            (await session.execute(select(func.count(GameSession.id)).where(GameSession.game_type != "pack"))).scalar_one()
            or 0
        )
        games_today = int(
            (
                await session.execute(
                    select(func.count(GameSession.id)).where(
                        GameSession.game_type != "pack",
                        GameSession.created_date == today,
                    )
                )
            ).scalar_one()
            or 0
        )
        daily_claims_today = int(
            (await session.execute(select(func.count(DailyReward.id)).where(DailyReward.reward_date == today))).scalar_one() or 0
        )
        quizzes_total = int((await session.execute(select(func.count(Quiz.id)))).scalar_one() or 0)
        open_tickets = int(
            (await session.execute(select(func.count(SupportTicket.id)).where(SupportTicket.status == "open"))).scalar_one() or 0
        )
        unresolved_sec = int(
            (await session.execute(select(func.count(SecurityIncident.id)).where(SecurityIncident.is_resolved.is_(False)))).scalar_one() or 0
        )
        top_groups = (
            await session.execute(
                select(Group.title, func.count(ActiveDrop.id).label("c"))
                .join(ActiveDrop, ActiveDrop.group_id == Group.id)
                .where(ActiveDrop.claimed_by_user_id.is_not(None))
                .group_by(Group.id, Group.title)
                .order_by(func.count(ActiveDrop.id).desc())
                .limit(5)
            )
        ).all()
        top_users = (
            await session.execute(
                select(User).order_by(User.last_activity.desc(), User.total_cards.desc()).limit(5)
            )
        ).scalars().all()
        return {
            "active_users_24h": active_users_24h,
            "active_groups": active_groups,
            "games_total": games_total,
            "games_today": games_today,
            "daily_claims_today": daily_claims_today,
            "quizzes_total": quizzes_total,
            "open_tickets": open_tickets,
            "unresolved_sec": unresolved_sec,
            "top_groups": [(str(r[0]), int(r[1])) for r in top_groups],
            "top_users": list(top_users),
        }



