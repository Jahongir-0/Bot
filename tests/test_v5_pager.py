from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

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
