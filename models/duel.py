"""Do'stona duel: username orqali taklif, ikkala tomon kartalarini yashirin tanlaydi, 3 raund."""
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Index, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, TimestampMixin


class BattleDuel(Base, TimestampMixin):
    __tablename__ = "battle_duels"
    __table_args__ = (Index("ix_battle_duels_status", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    challenger_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    opponent_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="pending")  # pending|accepted|declined|expired|done
    team_a: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)  # taklif qilganning UserCard.id lari
    team_b: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    winner_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
