from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, TimestampMixin


class CardPuzzle(Base, TimestampMixin):
    """Karta bo'laklari: karta N bo'lakka bo'linadi, har bir bo'lak alohida topshiriq orqali olinadi."""

    __tablename__ = "card_puzzles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    card_id: Mapped[int] = mapped_column(Integer, ForeignKey("cards.id", ondelete="CASCADE"), nullable=False, index=True)
    pieces: Mapped[int] = mapped_column(Integer, nullable=False, default=4)
    # [{"type": "daily", "target": 3}, ...] — har bir bo'lak uchun topshiriq
    tasks: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    difficulty: Mapped[str] = mapped_column(String(16), nullable=False, default="medium")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    ends_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    completed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class UserPuzzle(Base, TimestampMixin):
    __tablename__ = "user_puzzles"
    __table_args__ = (UniqueConstraint("puzzle_id", "user_id", name="uq_user_puzzle"), Index("ix_user_puzzles_user", "user_id"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    puzzle_id: Mapped[int] = mapped_column(Integer, ForeignKey("card_puzzles.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False)
    baselines: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)   # boshlanish paytidagi hisoblagichlar
    claimed: Mapped[list] = mapped_column(JSON, nullable=False, default=list)     # olingan bo'lak indekslari
    completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
