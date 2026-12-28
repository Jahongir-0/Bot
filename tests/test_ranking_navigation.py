from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from handlers import ranking
from keyboards.market import ranking_kb
from services.stars_ledger_service import StarsLedgerService
from utils.callback_data import RankingCb


def _ranking_buttons(markup):
    return [
        (button.text, RankingCb.unpack(button.callback_data))
        for row in markup.inline_keyboard
        for button in row
        if button.callback_data and button.callback_data.startswith("rnk:")
    ]


@pytest.mark.parametrize("in_group", [False, True])
def test_ranking_navigation_keeps_all_categories(in_group):
    buttons = _ranking_buttons(ranking_kb(123, "global", in_group))
    scopes = {data.scope for _, data in buttons}
    assert scopes == {
        "global", "groups", "stars", "coins", "xp", "quiz", "games",
        "auction", "trades", "rare", "power", "refs", "mythic", "divine",
    } | ({"group"} if in_group else set())


@pytest.mark.parametrize("period", ["all", "monthly", "weekly"])
def test_stars_navigation_supports_every_period(period):
    buttons = _ranking_buttons(ranking_kb(123, "stars", False, period))
    choices = [(text, data.period) for text, data in buttons if data.scope == "stars"]
    assert {value for _, value in choices} == {"all", "monthly", "weekly"}
    assert any(text.startswith("✅ ") and value == period for text, value in choices)


@pytest.mark.asyncio
async def test_stars_ranking_displays_ledger_and_selected_period(monkeypatch):
    session = object()

    @asynccontextmanager
    async def session_factory():
        yield session

    monkeypatch.setattr(ranking, "get_session", session_factory)
    monkeypatch.setattr(ranking.GameplayService, "get_rank_definitions", AsyncMock(return_value=[]))
    monkeypatch.setattr(ranking, "sync_runtime_ranks", lambda ranks: None)
    top = AsyncMock(return_value=[(SimpleNamespace(id=1, display_name="<Ali>"), 50, 2)])
    totals = AsyncMock(return_value=(50, 1))
    monkeypatch.setattr(StarsLedgerService, "top", top)
    monkeypatch.setattr(StarsLedgerService, "totals", totals)
    render = AsyncMock()
    monkeypatch.setattr(ranking, "edit_or_answer", render)

    await ranking._show_ranking(object(), 123, "stars", None, SimpleNamespace(id=1), "weekly")

    top.assert_awaited_once_with(session, period="weekly", limit=10)
    totals.assert_awaited_once_with(session, "weekly")
    text = render.await_args.args[1]
    assert "STARS REYTINGI" in text
    assert "shu hafta" in text
    assert "&lt;Ali&gt;" in text
    assert "50" in text and "2 to‘lov" in text and "Siz" in text
