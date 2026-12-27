import pytest
from sqlalchemy import select

from models.card import Card
from models.group import Group
from models.schedule import ActiveDrop
from services.drop_service import DropService


@pytest.mark.asyncio
async def test_failed_drop_returns_the_copy(db_session):
    card = (await db_session.execute(select(Card).limit(1))).scalar_one()
    group = Group(telegram_chat_id=-100500, title="Test")
    db_session.add(group)
    await db_session.flush()
    before = card.dropped_count

    drop = await DropService.create_active_drop(db_session, group, card, force=True)
    await DropService.discard_failed_drop(db_session, drop.id)

    await db_session.refresh(card)
    assert card.dropped_count == before
    assert await db_session.get(ActiveDrop, drop.id) is None
