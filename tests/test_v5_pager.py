from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from handlers import transfer
from keyboards.v2 import seq_bet_kb
from utils.callback_data import GameCb
from utils.page_picker import attach_picker, picker_grid


def _kb(page):
    def cb(p):
        return f"col:7:list:all:{p}:0"

    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="⬅️", callback_data=cb(page - 1)),
        InlineKeyboardButton(text=f"{page}/50", callback_data=cb(page)),
        InlineKeyboardButton(text="➡️", callback_data=cb(page + 1)),
    ]])


def test_page_number_opens_grid_and_keeps_filters():
    attached = attach_picker(_kb(3))
    assert attached.inline_keyboard[0][1].callback_data == "pg:7:3:50:4"
    grid = picker_grid(attached, 7, 3, 50, 4)
    buttons = {b.text: b.callback_data for row in grid.inline_keyboard for b in row}
    assert buttons["17"] == "col:7:list:all:17:0"
    assert "31–50 ⏩" in buttons


def test_sequence_game_never_offers_more_than_the_limit():
    callbacks = [GameCb.unpack(b.callback_data) for row in seq_bet_kb(1).inline_keyboard for b in row]
    bets = [callback.val for callback in callbacks if callback.act == "seq_go"]
    assert bets and max(bets) == 500


@pytest.mark.asyncio
async def test_failed_sale_notification_cancels_pending_transfer(monkeypatch):
    session = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())

    @asynccontextmanager
    async def get_session():
        yield session

    result = SimpleNamespace(success=True, transfer=SimpleNamespace(id=42), to_user=SimpleNamespace(telegram_id=2))
    monkeypatch.setattr(transfer, "get_session", get_session)
    monkeypatch.setattr(transfer, "_create_transfer_and_text", AsyncMock(return_value=(result, "offer", None)))
    cancel = AsyncMock(return_value=SimpleNamespace(success=True))
    monkeypatch.setattr(transfer.TransferService, "cancel_transfer", cancel)
    state = SimpleNamespace(get_data=AsyncMock(return_value={"from_tg": 1, "to_user_id": 2, "uc_id": 3}), clear=AsyncMock())
    message = SimpleNamespace(from_user=SimpleNamespace(id=1), text=str(transfer.MIN_CARD_PRICE),
                              bot=SimpleNamespace(send_message=AsyncMock(side_effect=RuntimeError())), answer=AsyncMock())

    await transfer.fsm_give_price(message, state, SimpleNamespace(id=5))

    cancel.assert_awaited_once_with(session, 42, 5)
    session.commit.assert_awaited_once()
