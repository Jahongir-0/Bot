import pytest
from sqlalchemy import select

from models.card import Card
from models.user import User
from models.user_card import UserCard
from services.user_service import UserService


@pytest.mark.asyncio
async def test_last_price_is_kept_on_the_merged_copy(db_session):
    card = (await db_session.execute(select(Card).limit(1))).scalar_one()
    user = User(telegram_id=880001, first_name="Narx")
    db_session.add(user)
    await db_session.flush()
    copy = UserCard(user_id=user.id, card_id=card.id, acquired_price_coins=100, acquired_price_stars=5)
    db_session.add(copy)
    await db_session.flush()

    await UserService.remember_price(db_session, user.id, card.id, 55_000)

    await db_session.refresh(copy)
    assert (copy.acquired_price_coins, copy.acquired_price_stars) == (55_000, 0)
