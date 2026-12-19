from sqlalchemy import BigInteger, Boolean, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, TimestampMixin


class CardChannelPost(Base, TimestampMixin):
    """Karta kanalga tashlangan xabar: o'chirilganda/tahrirlanganda shu xabar yangilanadi."""

    __tablename__ = "card_channel_posts"
    __table_args__ = (
        UniqueConstraint("card_id", "chat_id", name="uq_card_channel_post"),
        Index("ix_card_channel_posts_chat", "chat_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    card_id: Mapped[int] = mapped_column(Integer, ForeignKey("cards.id", ondelete="CASCADE"), nullable=False, index=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    is_photo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    cap_hash: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    img_hash: Mapped[str] = mapped_column(String(32), nullable=False, default="")
