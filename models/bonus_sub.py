"""Bonus obuna: foydalanuvchi har bir kanal uchun coinni FAQAT BIR MARTA oladi (chiqib qayta kirsa ham qaytmaydi)."""
from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, TimestampMixin


class BonusSubClaim(Base, TimestampMixin):
    __tablename__ = "bonus_sub_claims"
    __table_args__ = (
        UniqueConstraint("telegram_id", "channel_id", name="uq_bonus_sub_claim"),
        Index("ix_bonus_sub_claims_channel", "channel_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    channel_id: Mapped[int] = mapped_column(Integer, ForeignKey("forced_channels.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="opened")  # opened | requested | claimed
    coins: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    claimed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
