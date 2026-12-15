from types import SimpleNamespace

import pytest

from middlewares.group_cleanup import GroupCleanupMiddleware


@pytest.mark.asyncio
async def test_group_command_handler_runs_without_deleting_command(monkeypatch):
    called = False

    async def handler(event, data):
        nonlocal called
        called = True
        return "handled"

    delete_calls = []

    def schedule_delete(*args, **kwargs):
        delete_calls.append((args, kwargs))

    monkeypatch.setattr("middlewares.group_cleanup.schedule_delete", schedule_delete)
    monkeypatch.setattr("middlewares.group_cleanup.Message", SimpleNamespace)

    event = SimpleNamespace(
        chat=SimpleNamespace(type="supergroup", id=-100123),
        text="/menu",
        message_id=42,
        bot=SimpleNamespace(),
    )

    result = await GroupCleanupMiddleware()(handler, event, {})

    assert result == "handled"
    assert called
    assert delete_calls == []
