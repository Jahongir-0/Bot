from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, TimestampMixin


class AdminAction(Base, TimestampMixin):
    __tablename__ = "admin_actions"
    __table_args__ = (
        Index("ix_admin_actions_admin_created", "admin_telegram_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    admin_telegram_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    action_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    details: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    old_value: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    new_value: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)


class Ban(Base, TimestampMixin):
    __tablename__ = "bans"
    __table_args__ = (
        Index("ix_bans_user_active", "user_id", "is_active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    group_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("groups.id", ondelete="CASCADE"), nullable=True, index=True)
    banned_by_telegram_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="Qoidalarni buzish")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_permanent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    ban_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    unbanned_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class Setting(Base, TimestampMixin):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)


class AdminProfile(Base, TimestampMixin):
    """Admin jamoasi profili: kasb, XP/daraja, statistika, xabar sozlamalari va to'xtatish holati."""

    __tablename__ = "admin_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False, index=True)
    profession: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    professions: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    xp: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    level: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    stats: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    notify: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    ranking_visible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    alerts: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)   # qoida -> oxirgi ogohlantirish vaqti
    risk_events: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_suspended: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    suspended_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    suspended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_action_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
