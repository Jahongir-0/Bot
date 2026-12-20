from typing import Optional

from sqlalchemy import BigInteger, Boolean, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, TimestampMixin


class EventCategory(Base, TimestampMixin):
    """Event turi (masalan «New Year»): nomi va kartalar qiymati. Kartalar rank o'rniga shu turga biriktiriladi."""

    __tablename__ = "event_categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    value: Mapped[int] = mapped_column(Integer, nullable=False, default=1000)
    emoji: Mapped[str] = mapped_column(String(8), nullable=False, default="🎯")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
