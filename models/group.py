from datetime import date, datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, TimestampMixin, utcnow


class Group(Base, TimestampMixin):
    __tablename__ = "groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_chat_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="Anime Group")
    username: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    daily_drop_count: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    drop_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    language: Mapped[str] = mapped_column(String(10), nullable=False, default="uz")
    coin_multiplier: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    allowed_features: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=lambda: {
            "drops": True,
            "market": True,
            "search": True,
            "daily": True,
            "ranking": True,
            "transfer": True,
        },
    )
    admin_permissions: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=lambda: {"group_admins_can_view_schedule": False},
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)

    # Kunlik drop soni a'zolar soniga qarab avtomatik hisoblanadi (auto_drop_count=True bo'lsa)
    member_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    member_count_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    auto_drop_count: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    add_reward_claimed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    added_by_user_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    is_banned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    ban_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    ban_reason: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    bot_status: Mapped[str] = mapped_column(String(16), nullable=False, default="active", server_default="active", index=True)
    left_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status_reason: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)


def active_group_conditions() -> list:
    """Faol guruh sharti: bot guruhda turibdi. Chiqib ketgan/chiqarilgan guruhlar umumiy hisobga KIRMAYDI."""
    return [Group.is_active.is_(True), Group.bot_status == "active"]


def left_group_condition():
    """Bot chiqib ketgan yoki chiqarib yuborilgan guruhlar sharti."""
    return (Group.bot_status.in_(["left", "kicked"])) | Group.is_active.is_(False)


class GroupMember(Base, TimestampMixin):
    __tablename__ = "group_members"
    __table_args__ = (
        UniqueConstraint("group_id", "user_id", name="uq_group_members_group_user"),
        Index("ix_group_members_group_last_seen", "group_id", "last_seen"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(Integer, ForeignKey("groups.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class GroupDayActivity(Base):
    """Guruhdagi kunlik faollik: kim necha xabar yozgan va botdan necha marta foydalangan.

    Nakrutka (soxta) guruhlarni aniqlash uchun: a'zolar ko'p, lekin yozadiganlar yo'q yoki botdan
    foydalanmaydigan guruhlar shu jadval orqali ajratiladi. Yozuvlar 45 kundan keyin tozalanadi.
    """

    __tablename__ = "group_day_activity"
    __table_args__ = (
        UniqueConstraint("group_id", "user_id", "day", name="uq_group_day_activity"),
        Index("ix_group_day_activity_group_day", "group_id", "day"),
        Index("ix_group_day_activity_user_day", "user_id", "day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(Integer, ForeignKey("groups.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    msgs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    bot_actions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
