"""Ishga tushishdagi karta tekshiruvi: hech narsani o'chirmaydi, faqat adminga ro'yxat beradi."""
from __future__ import annotations

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.card import Card

_SHOW = 10


def _codes(items: list[str]) -> str:
    extra = f" +{len(items) - _SHOW}" if len(items) > _SHOW else ""
    return ", ".join(items[:_SHOW]) + extra


async def build_report(session: AsyncSession) -> str:
    cards = (await session.execute(select(Card).where(Card.is_deleted.is_(False)).order_by(Card.id))).scalars().all()
    same: dict[tuple, list[str]] = defaultdict(list)
    no_text: list[str] = []
    no_alias: list[str] = []
    for card in cards:
        key = tuple(
            " ".join(str(v or "").casefold().split())
            for v in (card.media_type, card.anime_name, card.character_name, card.rarity, card.event_category_id)
        )
        same[key].append(card.card_code)
        md = card.metadata_json if isinstance(card.metadata_json, dict) else {}
        if not str(md.get("description") or "").strip():
            no_text.append(card.card_code)
        if not card.aliases:
            no_alias.append(card.card_code)
    twins = [" = ".join(codes) for codes in same.values() if len(codes) > 1]
    lines = []
    if twins:
        lines.append(f"• Takror bo‘lishi mumkin ({len(twins)}): <code>{_codes(twins)}</code>")
    if no_text:
        lines.append(f"• Ma’lumoti yo‘q ({len(no_text)}): <code>{_codes(no_text)}</code>")
    if no_alias:
        lines.append(f"• Aliasi yo‘q ({len(no_alias)}): <code>{_codes(no_alias)}</code>")
    return "\n\n🔎 <b>Ko‘rib chiqish kerak:</b>\n" + "\n".join(lines) if lines else ""
