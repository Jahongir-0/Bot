"""Stars sarfi hisobi va «eng ko'p Stars sarflaganlar» reytingi."""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import List, Optional, Tuple

from sqlalchemy.exc import IntegrityError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.base import utcnow
from models.limited_event import EventPurchase
from models.stars_spend import StarsSpend
from models.transaction import StarPayment
from models.user import User

logger = logging.getLogger(__name__)
_BACKFILLED = False

KIND_LABELS = {"coins": "coin paketlari", "event": "eventlar", "vip": "VIP", "level": "daraja oshirish"}


class StarsLedgerService:
    @staticmethod
    async def record(
        session: AsyncSession, user_id: int, stars: int, kind: str, charge_id: Optional[str]
    ) -> bool:
        """To'lovni atomik yozadi; mavjud chek uchun ``False`` qaytaradi."""
        if stars <= 0:
            return False
        try:
            async with session.begin_nested():
                if charge_id:
                    exists = (
                        await session.execute(
                            select(StarsSpend.id).where(StarsSpend.charge_id == charge_id)
                        )
                    ).first()
                    if exists:
                        return False
                session.add(
                    StarsSpend(
                        user_id=user_id,
                        stars=int(stars),
                        kind=kind,
                        charge_id=charge_id,
                    )
                )
                await session.flush()
        except IntegrityError:
            return False

        try:
            # Stars ishlatganlarga mavsum reytingida ozgina ko'proq ball
            from services.gameplay_service import GameplayService

            async with session.begin_nested():  # ball xatosi faqat o'zini bekor qiladi
                await GameplayService.add_stars_points(session, user_id, int(stars))
        except Exception:  # reyting balli xatosi to'langan xizmatni bekor qilmasin
            logger.exception("Stars reyting balli yozilmadi (charge=%s)", charge_id)
        return True

    @staticmethod
    async def is_recorded(session: AsyncSession, charge_id: str) -> bool:
        """Bu chek bo'yicha xizmat allaqachon berilganmi (Telegram xabarni qayta yuborishi mumkin)."""
        return (await session.execute(select(StarsSpend.id).where(StarsSpend.charge_id == charge_id))).first() is not None

    @staticmethod
    async def ensure_backfill(session: AsyncSession) -> None:
        """Eski to'lovlarni (coin paketlari va event) hisobga bir marta ko'chiradi. VIP/daraja avval yozilmagan edi."""
        global _BACKFILLED
        if _BACKFILLED:
            return
        _BACKFILLED = True
        try:
            rows = (
                await session.execute(
                    select(StarPayment.user_id, StarPayment.stars_amount, StarPayment.telegram_payment_charge_id, StarPayment.created_at)
                    .where(StarPayment.status == "paid")
                )
            ).all()
            for uid, stars, charge, created in rows:
                if charge and not (await session.execute(select(StarsSpend.id).where(StarsSpend.charge_id == charge))).first():
                    s = StarsSpend(user_id=uid, stars=int(stars), kind="coins", charge_id=charge)
                    s.created_at = created
                    session.add(s)
            ev = (
                await session.execute(
                    select(EventPurchase.user_id, EventPurchase.price, EventPurchase.telegram_payment_charge_id, EventPurchase.created_at)
                    .where(EventPurchase.status == "paid", EventPurchase.method == "stars")
                )
            ).all()
            for uid, price, charge, created in ev:
                if charge and not (await session.execute(select(StarsSpend.id).where(StarsSpend.charge_id == charge))).first():
                    s = StarsSpend(user_id=uid, stars=int(price), kind="event", charge_id=charge)
                    s.created_at = created
                    session.add(s)
            await session.commit()
        except Exception as exc:
            logger.warning("Stars hisobini ko'chirishda xato: %s", exc)
            await session.rollback()

    @staticmethod
    async def top(session: AsyncSession, period: str = "all", limit: int = 10) -> List[Tuple[User, int, int]]:
        """[(foydalanuvchi, jami Stars, to'lovlar soni)] — eng ko'p sarflaganlar tepada."""
        from services.admin_service import AdminService

        await StarsLedgerService.ensure_backfill(session)
        excluded = await AdminService.get_excluded_admin_user_ids(session)
        stmt = (
            select(User, func.sum(StarsSpend.stars).label("total"), func.count(StarsSpend.id))
            .join(StarsSpend, StarsSpend.user_id == User.id)
            .where(User.is_banned.is_(False))
        )
        if excluded:
            stmt = stmt.where(User.id.not_in(excluded))
        if period == "weekly":
            stmt = stmt.where(StarsSpend.created_at >= utcnow() - timedelta(days=7))
        elif period == "monthly":
            stmt = stmt.where(StarsSpend.created_at >= utcnow() - timedelta(days=30))
        rows = (await session.execute(stmt.group_by(User.id).order_by(func.sum(StarsSpend.stars).desc()).limit(limit))).all()
        return [(r[0], int(r[1] or 0), int(r[2] or 0)) for r in rows]

    @staticmethod
    async def totals(session: AsyncSession, period: str = "all") -> Tuple[int, int]:
        """(jami Stars, to'lovchilar soni)."""
        stmt = select(func.coalesce(func.sum(StarsSpend.stars), 0), func.count(func.distinct(StarsSpend.user_id)))
        if period == "weekly":
            stmt = stmt.where(StarsSpend.created_at >= utcnow() - timedelta(days=7))
        elif period == "monthly":
            stmt = stmt.where(StarsSpend.created_at >= utcnow() - timedelta(days=30))
        row = (await session.execute(stmt)).one()
        return int(row[0] or 0), int(row[1] or 0)
