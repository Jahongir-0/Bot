"""Web ilova xavfsizlik funksiyalari (aiogram/bazasiz ishlaydi)."""
import hashlib
import hmac
import time
from urllib.parse import urlencode

import pytest

from webapp.auth import sign, too_fast, verify_init_data

TOKEN = "123:TEST"


def _init_data(user_id: int = 5, age: int = 0, token: str = TOKEN) -> str:
    data = {"auth_date": str(int(time.time()) - age), "user": f'{{"id":{user_id}}}'}
    check = "\n".join(f"{k}={data[k]}" for k in sorted(data))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    data["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(data)


def test_valid_init_data_returns_user():
    assert verify_init_data(_init_data(), TOKEN) == {"id": 5}


def test_wrong_token_is_rejected():
    assert verify_init_data(_init_data(token="999:OTHER"), TOKEN) is None


def test_tampered_payload_is_rejected():
    assert verify_init_data(_init_data().replace("%22id%22%3A5", "%22id%22%3A6"), TOKEN) is None


def test_expired_init_data_is_rejected():
    assert verify_init_data(_init_data(age=2 * 86400), TOKEN) is None


def test_garbage_is_rejected():
    assert verify_init_data("", TOKEN) is None
    assert verify_init_data("hash=abc", TOKEN) is None


def test_signed_links_are_unique_per_id_and_token():
    assert sign(1, TOKEN) != sign(2, TOKEN)
    assert sign(1, TOKEN) != sign(1, "other")
    assert sign(-1, TOKEN) != sign(1, TOKEN)  # avatar va karta nomlar maydoni aralashmaydi


def test_flood_limit():
    assert not too_fast("u1", 100.0)
    assert too_fast("u1", 100.3)
    assert not too_fast("u2", 100.3)
    assert not too_fast("u1", 101.0)


@pytest.mark.asyncio
async def test_webapp_admin_check_uses_admin_role_boolean(monkeypatch):
    from types import SimpleNamespace
    from webapp import server

    monkeypatch.setattr(
        server,
        "get_settings",
        lambda: SimpleNamespace(is_admin=lambda _uid, _uname: False),
    )

    async def ordinary_admin(_session, _uid, _uname=None):
        return False, set()

    async def role_admin(_session, _uid, _uname=None):
        return True, {"cards"}

    monkeypatch.setattr(server.CommunityService, "get_admin_permissions", ordinary_admin)
    assert await server._is_webapp_admin(object(), {"id": 5, "username": "user"}) is False

    monkeypatch.setattr(server.CommunityService, "get_admin_permissions", role_admin)
    assert await server._is_webapp_admin(object(), {"id": 5, "username": "admin"}) is True


def test_user_webapp_api_sends_json_content_type():
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / "webapp" / "index.html").read_text(encoding="utf-8")
    assert 'headers["Content-Type"] = "application/json"' in source
    assert "Content-Type" in source


def test_admin_dashboard_scopes_global_and_personal_statistics():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    api = (root / "webapp" / "admin_api.py").read_text(encoding="utf-8")
    js = (root / "webapp" / "static" / "admin.js").read_text(encoding="utf-8")

    assert '"scope": "full" if is_super else "personal"' in api
    assert '"permissions": [] if is_super else sorted(perms or [])' in api
    assert "if is_super:" in api
    assert 'studio: "cards.add"' in js
    assert "quickDefs.filter(([id]) => navAllowed(id))" in js


def test_webapp_card_gift_reuses_resolved_user_id():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    server_source = (root / "webapp" / "server.py").read_text(encoding="utf-8")
    html_source = (root / "webapp" / "index.html").read_text(encoding="utf-8")

    assert '"uid": other.id' in server_source
    assert '{uid: who.uid, confirm: true}' in html_source
    assert 'await loadMe()' in html_source
