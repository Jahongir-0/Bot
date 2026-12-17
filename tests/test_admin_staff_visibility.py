from contextlib import asynccontextmanager

import pytest

from admin.v2 import staff
from models.v2_features import AdminRole
from services.admin_staff_service import AdminStaffService
from utils.callback_data import AdmV2Cb


def _actions(markup):
    return {
        AdmV2Cb.unpack(button.callback_data).act
        for row in markup.inline_keyboard
        for button in row
        if button.callback_data and button.callback_data.startswith("av2:")
    }


@pytest.mark.asyncio
async def test_admin_profile_cannot_change_own_notifications_or_ranking(db_session):
    tg_id = 71001
    await AdminStaffService.get_profile(db_session, tg_id)

    text, markup = await staff._profile_view(db_session, tg_id, tg_id, False)
    actions = _actions(markup)

    assert "Xabar toifalari" not in text
    assert "🏆 Reytingda:" not in text
    assert "ntf" not in actions
    assert "ntg" not in actions
    assert "rankvis" not in actions
    assert "v" in actions


@pytest.mark.asyncio
async def test_owner_can_manage_own_notification_and_ranking_settings(db_session):
    owner_id = 999999
    text, markup = await staff._profile_view(db_session, owner_id, owner_id, True)

    assert "🏆 Reytingda:" in text
    assert {"ntf", "rankvis"} <= _actions(markup)


@pytest.mark.asyncio
async def test_roster_hides_private_admins_and_private_status_from_regular_admins(monkeypatch):
    rows = [
        {
            "tg": 71011,
            "owner": False,
            "name": "Visible One",
            "profession": "card_master",
            "level": 4,
            "xp": 300,
            "ranking_visible": True,
            "suspended": True,
            "risk": 2,
            "stats": {},
        },
        {
            "tg": 71012,
            "owner": False,
            "name": "Private Admin",
            "profession": "group_guardian",
            "level": 10,
            "xp": 900,
            "ranking_visible": False,
            "suspended": False,
            "risk": 0,
            "stats": {},
        },
        {
            "tg": 71013,
            "owner": False,
            "name": "Visible Two",
            "profession": "group_guardian",
            "level": 2,
            "xp": 100,
            "ranking_visible": True,
            "suspended": False,
            "risk": 0,
            "stats": {},
        },
    ]

    @asynccontextmanager
    async def fake_session():
        yield object()

    async def fake_roster(_session):
        return rows

    monkeypatch.setattr(staff, "get_session", fake_session)
    monkeypatch.setattr(AdminStaffService, "roster", staticmethod(fake_roster))

    public_text, _ = await staff._roster_view(71099)
    owner_text, _ = await staff._roster_view(999999)

    assert "🥇 <b>Visible One</b>" in public_text
    assert "🥈 <b>Visible Two</b>" in public_text
    assert "Private Admin" not in public_text
    assert "⏸" not in public_text
    assert "🚨" not in public_text
    assert "Private Admin" in owner_text
    assert "Reytingda yashirin" in owner_text


@pytest.mark.asyncio
async def test_roster_service_includes_ranking_visibility(db_session):
    tg_id = 71021
    profile, _ = await AdminStaffService.get_profile(db_session, tg_id)
    profile.ranking_visible = False
    db_session.add(
        AdminRole(
            telegram_id=tg_id,
            role_name="Moderator",
            permissions=[],
            is_active=True,
        )
    )
    await db_session.flush()

    rows = await AdminStaffService.roster(db_session)

    assert next(row for row in rows if row["tg"] == tg_id)["ranking_visible"] is False
