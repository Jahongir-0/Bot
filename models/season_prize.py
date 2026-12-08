"""Sezon sovrin kartalari: sezon oxirida top-10 foydalanuvchilarga o'rni bo'yicha beriladi."""
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, TimestampMixin


class SeasonPrizeCard(Base, TimestampMixin):
    """Bitta o'rin (1..10) uchun oldindan qo'shib qo'yilgan karta. Vaqti kelganda o'sha o'rindagi kartalardan
    FAQAT BITTASI tasodifiy beriladi, qolganlari keyingi sezonlar uchun saqlanadi."""

    __tablename__ = "season_prize_cards"
    __table_args__ = (Index("ix_season_prize_place_status", "place", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    card_id: Mapped[int] = mapped_column(Integer, ForeignKey("cards.id", ondelete="CASCADE"), nullable=False, index=True)
    place: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="pending")  # pending | awarded
    season_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    awarded_user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    awarded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
