from contextlib import asynccontextmanager

import pytest
from sqlalchemy import select

import handlers.group_admin as group_admin
from models.user_card import UserCard
from services.admin_service import AdminService
from services.card_service import CardService
from services.user_service import UserService


@pytest.mark.parametrize("selected_level", [1, 4])
@pytest.mark.asyncio
async def test_giving_existing_card_does_not_upgrade_above_selected_level(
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
    assert user_card.level == 4
    assert "o‘zgartirilmadi" in message
