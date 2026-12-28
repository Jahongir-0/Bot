from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from admin.handlers import groups, users
from admin.v2 import cards
from aiogram.utils.keyboard import InlineKeyboardBuilder
from keyboards.admin import admin_groups_list_kb, admin_users_list_kb
from keyboards.v2 import _cards_pager, admin_v2_media_titles_kb, admin_v2_title_cards_kb, admin_v2_view_cards_kb
from models.group import Group
from utils.callback_data import AdmV2Cb, AdminCb
from utils.constants import PAGE_SIZE


@pytest.mark.asyncio
async def test_admin_users_list_clamps_removed_last_page(monkeypatch):
    session = object()

    @asynccontextmanager
    async def session_factory():
        yield session

    monkeypatch.setattr(users, "get_session", session_factory)
    user = SimpleNamespace(
        id=1, is_banned=False, display_name="User", coins=10, total_cards=2
    )
    fetch = AsyncMock(side_effect=[([], 21), ([user], 21)])
    monkeypatch.setattr(users.AdminService, "get_users_paginated", fetch)
    render = AsyncMock()
    monkeypatch.setattr(users, "edit_or_answer", render)
    callback = SimpleNamespace(from_user=SimpleNamespace(id=123), message=None)

    await users._show_admin_users_list(callback, "all", 3)

    assert fetch.await_args_list[0].kwargs["page"] == 3
    assert fetch.await_args_list[1].kwargs["page"] == 2
    assert fetch.await_args_list[1].kwargs["page_size"] == PAGE_SIZE
    assert "sahifa 2/2" in render.await_args.args[1]
    assert render.await_args.kwargs["reply_markup"] is not None


def _page_button(markup):
    return next(button for row in markup.inline_keyboard for button in row if button.text == "2/3")


def test_card_list_page_buttons_open_jump_with_context():
    cases = [
        (admin_v2_view_cards_kb(123, [], "evcat.10", 2, 60), "v.evcat.10", 0),
        (admin_v2_media_titles_kb(123, [], "anime", 2, 60), "t.anime", 0),
        (admin_v2_title_cards_kb(123, [], 42, "anime", 2, 60), "m.anime", 42),
    ]
    for markup, ext, tid in cases:
        cb = AdmV2Cb.unpack(_page_button(markup).callback_data)
        assert (cb.act, cb.ext, cb.tid, cb.p) == ("jump", ext, tid, 2)

    builder = InlineKeyboardBuilder()
    _cards_pager(builder, 123, 2, 3, "srch_res")
    cb = AdmV2Cb.unpack(_page_button(builder.as_markup()).callback_data)
    assert (cb.act, cb.ext) == ("jump", "s.")


def test_user_and_group_page_buttons_preserve_filters():
    users_cb = AdminCb.unpack(_page_button(admin_users_list_kb(123, [], "banned", 2, 60)).callback_data)
    groups_cb = AdminCb.unpack(_page_button(admin_groups_list_kb(123, [], "groups", 2, 60, filter_mode="left")).callback_data)
    assert (users_cb.action, users_cb.extra, users_cb.page) == ("jump", "banned", 2)
    assert (groups_cb.action, groups_cb.extra, groups_cb.page) == ("jump", "left", 2)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("module", "handler", "render_name", "data", "expected"),
    [
        (users, users.fsm_admin_users_page_jump, "_show_admin_users_list", {"page_filter": "banned"}, ("banned", 3)),
        (groups, groups.fsm_admin_groups_page_jump, "_show_admin_groups_list", {"page_section": "groups", "page_filter": "left"}, ("groups", "left", 3)),
    ],
)
async def test_page_jump_validates_input_and_preserves_filter(monkeypatch, module, handler, render_name, data, expected):
    monkeypatch.setattr(module, "has_admin_perm", lambda *_args: True)
    render = AsyncMock()
    monkeypatch.setattr(module, render_name, render)
    state = SimpleNamespace(get_data=AsyncMock(return_value={"owner_tg_id": 123, **data}), clear=AsyncMock())
    message = SimpleNamespace(from_user=SimpleNamespace(id=123), text="noto‘g‘ri", answer=AsyncMock())

    await handler(message, state, {"users", "groups"})
    message.answer.assert_awaited_once()
    state.clear.assert_not_awaited()
    render.assert_not_awaited()

    message.text = "3"
    await handler(message, state, {"users", "groups"})
    state.clear.assert_awaited_once()
    render.assert_awaited_once_with(message, *expected)


@pytest.mark.asyncio
async def test_card_jump_dispatches_selected_page_and_filter(monkeypatch):
    monkeypatch.setattr(cards, "has_admin_perm", lambda *_args: True)
    monkeypatch.setattr(cards, "safe_delete", AsyncMock())
    render = AsyncMock()
    monkeypatch.setattr(cards, "_render_cards_tab", render)
    state = SimpleNamespace(
        get_data=AsyncMock(return_value={"owner_tg_id": 123, "jump_act": "view_tabs", "jump_ext": "evcat.10"}),
        clear=AsyncMock(),
    )
    message = SimpleNamespace(from_user=SimpleNamespace(id=123), text="3", answer=AsyncMock(),
                              message_id=1, bot=object(), chat=SimpleNamespace(id=123))

    await cards.fsm_v2_page_jump(message, state, {"cards"})
    render.assert_awaited_once_with(message, "evcat.10", 3)


@pytest.mark.asyncio
async def test_group_page_jump_clamps_to_last_filtered_page(db_session, monkeypatch):
    db_session.add_all([
        Group(telegram_chat_id=-1000 - i, title=f"Left {i}", is_active=False, bot_status="left")
        for i in range(PAGE_SIZE + 1)
    ] + [Group(telegram_chat_id=-9000, title="Active", is_active=True, bot_status="active")])
    await db_session.commit()

    @asynccontextmanager
    async def session_factory():
        yield db_session

    monkeypatch.setattr(groups, "get_session", session_factory)
    render = AsyncMock()
    monkeypatch.setattr(groups, "edit_or_answer", render)
    target = SimpleNamespace(from_user=SimpleNamespace(id=123))
    await groups._show_admin_groups_list(target, "groups", "left", 999)

    markup = render.await_args.kwargs["reply_markup"]
    labels = [button.text for row in markup.inline_keyboard for button in row]
    assert "2/2" in labels
    assert any("Left" in label for label in labels)
    assert not any("Active" in label for label in labels)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("module", "handler", "permission"),
    [(users, users.fsm_admin_users_page_jump, "users"),
     (groups, groups.fsm_admin_groups_page_jump, "groups"),
     (cards, cards.fsm_v2_page_jump, "cards")],
)
async def test_page_jump_rechecks_permission(monkeypatch, module, handler, permission):
    monkeypatch.setattr(module, "has_admin_perm", lambda *_args: False)
    state = SimpleNamespace(get_data=AsyncMock(return_value={"owner_tg_id": 123}), clear=AsyncMock())
    message = SimpleNamespace(from_user=SimpleNamespace(id=123), text="2", answer=AsyncMock())
    await handler(message, state, {permission})
    state.clear.assert_awaited_once()
    message.answer.assert_awaited_once()
