"""Reyting adolati uchun jadvallar: mavsum ballari jurnali va foydalanuvchilar orasidagi harakatlar jurnali."""
from datetime import date
from typing import Optional

from sqlalchemy import BigInteger, Boolean, Date, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, TimestampMixin


class SeasonPointLog(Base, TimestampMixin):
    """Har bir berilgan mavsum balli shu yerga yoziladi: kunlik limit endi bazadan hisoblanadi
    (bot qayta ishga tushsa ham limit nollanmaydi) va ball qayerdan kelgani doim ko'rinib turadi."""

    __tablename__ = "season_point_log"
    __table_args__ = (Index("ix_spl_user_day_src", "user_id", "day", "source"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    season_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    points: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    day: Mapped[date] = mapped_column(Date, nullable=False)


class PeerEvent(Base, TimestampMixin):
    """Ikki o'yinchi orasidagi karta harakati (almashuv, bozor, taklif, sovg'a).
    `rewarded` — shu harakat uchun XP/ball berilgan-berilmagani (bir juftlik bilan takror savdo mukofot olmaydi)."""

    __tablename__ = "peer_events"
    __table_args__ = (Index("ix_peer_pair_time", "user_id", "other_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    other_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    card_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    rewarded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
