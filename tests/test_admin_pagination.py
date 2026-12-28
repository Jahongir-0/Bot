from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from admin.handlers import users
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
