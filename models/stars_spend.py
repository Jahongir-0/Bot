"""Botga sarflangan Telegram Stars hisobi (reyting uchun): har bir MUVAFFAQIYATLI to'lov bitta yozuv."""
from typing import Optional

from sqlalchemy import ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, TimestampMixin


class StarsSpend(Base, TimestampMixin):
    __tablename__ = "stars_spend"
    __table_args__ = (Index("ix_stars_spend_user", "user_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    stars: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # coins | event | vip | level
    charge_id: Mapped[Optional[str]] = mapped_column(String(255), unique=True, nullable=True)
