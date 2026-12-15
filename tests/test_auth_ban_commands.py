from types import SimpleNamespace

import pytest

from middlewares import auth_ban


class FakeMessage:
    pass


class FakeSession:
    async def commit(self):
        return None


class FakeSessionContext:
    async def __aenter__(self):
        return FakeSession()

    async def __aexit__(self, exc_type, exc, tb):
        return False


class FakeLimiter:
    def __init__(self):
        self.calls = 0

    async def check_and_set_cooldown(self, *args, **kwargs):
        self.calls += 1
        return False


@pytest.mark.asyncio
async def test_command_bypasses_spam_limiter(monkeypatch):
    limiter = FakeLimiter()
    user = SimpleNamespace(
        id=10,
        language="uz",
        is_banned=False,
        ban_until=None,
        ban_reason=None,
        is_frozen=False,
    )

    async def upsert_user(**kwargs):
        return user

    async def get_value(*args, **kwargs):
        return {"enabled": False}

    async def get_admin_permissions(*args, **kwargs):
        return False, {}

    async def check_user_subscriptions(*args, **kwargs):
        return True, []

    monkeypatch.setattr(auth_ban, "Message", FakeMessage)
    monkeypatch.setattr(auth_ban, "get_lock_manager", lambda: limiter)
    monkeypatch.setattr(auth_ban, "get_session", lambda: FakeSessionContext())
    monkeypatch.setattr(auth_ban.UserService, "upsert_user", upsert_user)
    monkeypatch.setattr(auth_ban.SettingsService, "get_value", get_value)
    monkeypatch.setattr(auth_ban.CommunityService, "get_admin_permissions", get_admin_permissions)
    monkeypatch.setattr(auth_ban.CommunityService, "check_user_subscriptions", check_user_subscriptions)
    monkeypatch.setattr(auth_ban, "is_super_admin", lambda *_: False)
    monkeypatch.setattr(auth_ban, "sync_runtime_ranks", lambda *_: None)
    monkeypatch.setattr(auth_ban, "set_current_lang", lambda *_: None)

    event = FakeMessage()
    event.from_user = SimpleNamespace(id=123, username="u", first_name="User", is_bot=False)
    event.chat = SimpleNamespace(id=456, type="private", title="Private", username=None)
    event.text = "/menu"
    event.successful_payment = None
    event.media_group_id = None

    handled = False

    async def handler(event, data):
        nonlocal handled
        handled = True
        return "handled"

    result = await auth_ban.GlobalAuthAndBanMiddleware()(handler, event, {"bot": object()})

    assert result == "handled"
    assert handled
    assert limiter.calls == 0
