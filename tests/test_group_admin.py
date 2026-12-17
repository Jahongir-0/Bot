from contextlib import asynccontextmanager

import pytest
from sqlalchemy import select

import handlers.group_admin as group_admin
from models.user_card import UserCard
from services.admin_service import AdminService
from services.card_service import CardService
from services.card_level_service import CardLevelService
from services.user_service import UserService


@pytest.mark.parametrize("selected_level", [1, 4])
@pytest.mark.asyncio
async def test_giving_existing_card_increases_level_by_one(
    db_session, monkeypatch, selected_level
):
    user = await UserService.upsert_user(db_session, 70050, "group_admin_test", "Group Admin Test")
    card = await CardService.create_card(
        db_session, "Group Admin Hero", "Group Admin Anime", "https://x/group-admin.png", "Epic", 4000
    )
    await AdminService.give_card_to_user(db_session, 999999, user.id, card.id, level=4)
    user_card = (
        await db_session.execute(
            select(UserCard).where(UserCard.user_id == user.id, UserCard.card_id == card.id)
        )
    ).scalar_one()

    @asynccontextmanager
    async def session_context():
        yield db_session

    async def ignore_dm(*_args):
        return None

    monkeypatch.setattr(group_admin, "get_session", session_context)
    monkeypatch.setattr(group_admin, "_dm", ignore_dm)

    ok, message = await group_admin.op_give_card(None, 999999, user.id, card.id, selected_level)

    await db_session.refresh(user_card)
    assert ok
    assert user_card.level == 5
    assert "4 → 5" in message


@pytest.mark.asyncio
async def test_giving_max_level_card_reports_it_without_granting_duplicate(
    db_session, monkeypatch
):
    await CardLevelService.set_config_value(db_session, "max_level", 4)
    user = await UserService.upsert_user(db_session, 70051, "maxed_card_test", "Maxed Card Test")
    card = await CardService.create_card(
        db_session, "Maxed Hero", "Maxed Anime", "https://x/maxed.png", "Epic", 4000
    )
    user_card = UserCard(user_id=user.id, card_id=card.id, level=4, acquired_via="drop")
    db_session.add(user_card)
    await db_session.flush()
    initial_coins = user.coins

    @asynccontextmanager
    async def session_context():
        yield db_session

    dm_messages = []

    async def capture_dm(_bot, _tg_id, text):
        dm_messages.append(text)

    monkeypatch.setattr(group_admin, "get_session", session_context)
    monkeypatch.setattr(group_admin, "_dm", capture_dm)

    ok, message = await group_admin.op_give_card(None, 999999, user.id, card.id, 4)

    await db_session.refresh(user_card)
    await db_session.refresh(user)
    assert not ok
    assert user_card.level == 4
    assert user.coins == initial_coins
    assert "maksimal" in message
    assert dm_messages and "maksimal" in dm_messages[0]
