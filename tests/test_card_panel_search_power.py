import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import web

from admin.v2.cards import _build_v2_card_detail_text
from handlers import collection
from keyboards.v2 import admin_v2_card_detail_kb, admin_v2_view_cards_kb, set_event_types
from models.card import Card
from models.user_card import UserCard
from services.card_level_service import CardLevelService
from services.user_service import UserService
from webapp import admin_api, server


def _session_factory(session):
    @asynccontextmanager
    async def get_session():
        yield session

    return get_session


def _async_value(value):
    async def result(*_args, **_kwargs):
        return value

    return result


class Request:
    def __init__(self, *, query=None, card_id=None, body=None):
        self.query = query or {}
        self.match_info = {"card_id": str(card_id)} if card_id else {}
        self.headers = {}
        self.app = {server.TOKEN: "test-token", server.BOT: object(), admin_api.TOKEN_KEY: "test-token"}
        self.body = body or {}

    async def json(self):
        return self.body


@pytest.mark.asyncio
async def test_mine_search_and_rank_filter_include_cards_beyond_first_page(db_session, monkeypatch):
    user = await UserService.upsert_user(db_session, 70001, "owner", "Owner")
    other = await UserService.upsert_user(db_session, 70002, "other", "Other")
    cards = [
        Card(card_code=f"SRCH-{i}", character_name=f"Hero {i}", anime_name="Series",
             image="", rarity="Basic", base_value=1000 - i)
        for i in range(35)
    ]
    cards[-1].character_name = "Hidden Hero"
    cards[-1].rarity = "Epic"
    outsider = Card(card_code="SRCH-OTHER", character_name="Hidden Outsider", anime_name="Series",
                    image="", rarity="Epic", base_value=100)
    db_session.add_all([*cards, outsider])
    await db_session.flush()
    db_session.add_all([UserCard(user_id=user.id, card_id=c.id) for c in cards])
    db_session.add(UserCard(user_id=other.id, card_id=outsider.id))
    await db_session.commit()

    monkeypatch.setattr(server, "get_session", _session_factory(db_session))
    monkeypatch.setattr(server, "_current_user", _async_value(user))
    monkeypatch.setattr(server, "_is_webapp_admin", _async_value(False))
    monkeypatch.setattr(server.PackService, "get_daily_pack_status", _async_value((False, 0, 0)))
    monkeypatch.setattr(server.ExtraGamesService, "status", _async_value((False, 0, 0)))
    monkeypatch.setattr(server.GameplayService, "get_game_config", _async_value({}))
    monkeypatch.setattr(server.BattleService, "get_config", _async_value({}))
    monkeypatch.setattr(server.PuzzleService, "list_open", _async_value([]))
    monkeypatch.setattr(server.GameplayService, "get_active_season", _async_value(None))
    monkeypatch.setattr(server.BonusSubService, "available", _async_value([]))
    monkeypatch.setattr(server.RankingService, "get_user_ranks", _async_value((0,)))
    monkeypatch.setattr(server, "_can_sell_to_bot", _async_value(False))
    monkeypatch.setattr(server, "_tier", _async_value(None))

    first = json.loads((await server.me(Request())).text)
    assert len(first["cards"]) == server.PAGE and first["more"]
    assert cards[-1].id not in [c["id"] for c in first["cards"]]
    found = json.loads((await server.me(Request(query={"q": "hidden", "rank": "epic"}))).text)
    assert [c["id"] for c in found["cards"]] == [cards[-1].id]
    assert not found["more"]
    wrong_rank = json.loads((await server.me(Request(query={"q": "hidden", "rank": "basic"}))).text)
    assert wrong_rank["cards"] == []


@pytest.mark.asyncio
async def test_card_power_edit_permission_and_display(db_session, monkeypatch):
    card = Card(card_code="POWER-TEST", character_name="Power Hero", anime_name="Series",
                image="", rarity="Basic", base_value=1000)
    db_session.add(card)
    await db_session.commit()
    card_id = card.id
    monkeypatch.setattr(admin_api, "get_session", _session_factory(db_session))
    async def skip_image_persistence(*_args):
        return 0

    monkeypatch.setattr(admin_api, "_persist_images_now", skip_image_persistence)
    from services import card_i18n_service
    monkeypatch.setattr(card_i18n_service, "refresh_card_names", _async_value(None))
    monkeypatch.setattr(admin_api, "_require_admin", _async_value(({"id": 70001}, False, {"cards.edit"})))

    with pytest.raises(web.HTTPForbidden):
        await admin_api.admin_card_update(Request(card_id=card.id, body={"power_override": 700}))
    assert str(card.id) not in await CardLevelService.get_power_overrides(db_session)

    monkeypatch.setattr(admin_api, "_require_admin", _async_value(
        ({"id": 70001}, False, {"cards.power"})
    ))
    with pytest.raises(web.HTTPForbidden):
        await admin_api.admin_card_update(Request(card_id=card_id, body={"power_override": 700, "name": "Other"}))
    response = await admin_api.admin_card_update(Request(card_id=card.id, body={"power_override": 700}))
    data = json.loads(response.text)
    assert data["card"]["power_base"] == 700
    assert data["card"]["power_override"] == 700
    cfg = await CardLevelService.get_config(db_session)
    assert server._details(card, 1, cfg)["power"] == 700
    assert "700 (qo‘lda)" in await _build_v2_card_detail_text(db_session, card)

    async def fail_commit():
        raise RuntimeError("commit failed")

    with monkeypatch.context() as patch:
        patch.setattr(db_session, "commit", fail_commit)
        with pytest.raises(RuntimeError, match="commit failed"):
            await admin_api.admin_card_update(Request(card_id=card_id, body={"power_override": 800}))
    assert (await CardLevelService.get_power_overrides(db_session))[str(card_id)] == 700

    invalid = await admin_api.admin_card_update(Request(card_id=card_id, body={"power_override": -1}))
    assert invalid.status == 400
    assert (await CardLevelService.get_power_overrides(db_session))[str(card_id)] == 700
    response = await admin_api.admin_card_update(Request(card_id=card_id, body={"power_override": 0}))
    assert json.loads(response.text)["card"]["power_override"] is None
    assert str(card_id) not in await CardLevelService.get_power_overrides(db_session)


@pytest.mark.asyncio
async def test_web_card_create_waits_for_durable_image_persistence(db_session, monkeypatch):
    async def require_admin(*_args, **_kwargs):
        return {"id": 70001}, True, None

    async def create_card(session, *_args, **_kwargs):
        card = Card(
            card_code="WEB-IMAGE",
            character_name="Web Hero",
            anime_name="Series",
            image="local:hero.jpg",
            rarity="Basic",
            base_value=100,
        )
        session.add(card)
        await session.flush()
        return card

    monkeypatch.setattr(admin_api, "get_session", _session_factory(db_session))
    monkeypatch.setattr(admin_api, "_require_admin", require_admin)
    monkeypatch.setattr(admin_api.GameplayService, "get_rank_definitions", _async_value([]))
    monkeypatch.setattr(admin_api, "sync_runtime_ranks", lambda _ranks: None)
    monkeypatch.setattr(admin_api, "_create_one_card", create_card)
    monkeypatch.setattr(admin_api.AdminService, "log_action", _async_value(None))
    monkeypatch.setattr(admin_api.CardLevelService, "get_config", _async_value({}))
    monkeypatch.setattr(admin_api, "_pack_card_admin", lambda *_args: {"id": 1})
    persist = AsyncMock()
    monkeypatch.setattr(admin_api, "_persist_images_now", persist)

    response = await admin_api.admin_card_create(
        Request(body={"name": "Web Hero", "anime": "Series", "image": "local:hero.jpg"})
    )

    assert json.loads(response.text)["ok"] is True
    persist.assert_awaited_once()


@pytest.mark.asyncio
async def test_event_card_power_uses_card_value_in_collection(db_session, monkeypatch):
    user = await UserService.upsert_user(db_session, 70005, "event_power", "Event Power")
    card = Card(
        card_code="EVENT-POWER",
        character_name="Event Hero",
        anime_name="Series",
        image="",
        rarity="Event",
        base_value=25000,
        event_category_id=1,
        is_event_card=True,
    )
    db_session.add(card)
    await db_session.flush()
    user_card = UserCard(user_id=user.id, card_id=card.id)
    db_session.add(user_card)
    await db_session.commit()

    shown_texts = []

    async def capture_text(_target, text, **_kwargs):
        shown_texts.append(text)

    monkeypatch.setattr(collection, "get_session", _session_factory(db_session))
    monkeypatch.setattr(collection, "edit_or_answer", capture_text)
    callback = SimpleNamespace(from_user=SimpleNamespace(id=70005), message=None)
    callback_data = SimpleNamespace(item_id=user_card.id)

    cfg = await CardLevelService.get_config(db_session)
    expected_power = CardLevelService.power(card, 1, cfg)
    await collection.cb_card_detail(callback, callback_data, user)
    assert f"💪 <b>Kuch:</b> {expected_power:,}" in shown_texts[-1]

    await collection.cb_level_ask(callback, callback_data, user)
    expected_next_power = CardLevelService.power(card, 2, cfg)
    assert f"💪 Kuch: {expected_power:,} → <b>{expected_next_power:,}</b>" in shown_texts[-1]


@pytest.mark.asyncio
async def test_web_admin_ownership_filters(db_session, monkeypatch):
    user = await UserService.upsert_user(db_session, 70004, "owner2", "Owner")
    owned = Card(card_code="FILTER-OWNED", character_name="Filter Owned", anime_name="Series",
                 image="", rarity="Basic", base_value=100)
    unowned = Card(card_code="FILTER-FREE", character_name="Filter Free", anime_name="Series",
                   image="", rarity="Basic", base_value=100)
    db_session.add_all([owned, unowned])
    await db_session.flush()
    db_session.add(UserCard(user_id=user.id, card_id=owned.id))
    await db_session.commit()
    monkeypatch.setattr(admin_api, "get_session", _session_factory(db_session))
    monkeypatch.setattr(admin_api, "_require_admin", _async_value(({"id": 70001}, True, None)))

    owned_response = await admin_api.admin_cards_list(Request(query={"q": "Filter", "status": "owned"}))
    free_response = await admin_api.admin_cards_list(Request(query={"q": "Filter", "status": "unowned"}))
    assert [card["id"] for card in json.loads(owned_response.text)["cards"]] == [owned.id]
    assert [card["id"] for card in json.loads(free_response.text)["cards"]] == [unowned.id]


def test_admin_telegram_filters_and_power_action():
    set_event_types([(123, "Yangi yil", "🎄")])
    buttons = lambda kb: [button for row in kb.inline_keyboard for button in row]
    event_buttons = buttons(admin_v2_view_cards_kb(1, [], "pe.all", 1, 0))
    assert any("evcat.123" in (button.callback_data or "") for button in event_buttons)
    rank_buttons = buttons(admin_v2_view_cards_kb(1, [], "pr.all", 1, 0))
    assert any("ri.0" in (button.callback_data or "") for button in rank_buttons)

    card = SimpleNamespace(id=1, is_deleted=False, dropped_count=0, is_event_card=False)
    allowed = buttons(admin_v2_card_detail_kb(1, card, perms={"cards.edit", "cards.power"}))
    denied = buttons(admin_v2_card_detail_kb(1, card, perms={"cards.edit"}))
    assert any("Kuchni o‘zgartirish" in button.text for button in allowed)
    assert not any("Kuchni o‘zgartirish" in button.text for button in denied)
    set_event_types([])
