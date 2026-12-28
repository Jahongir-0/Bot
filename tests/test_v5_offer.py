from keyboards.market import offer_type_kb


def test_bot_offer_has_coin_and_card_choice():
    data = " ".join(b.callback_data for row in offer_type_kb(1, 5).inline_keyboard for b in row)
    assert ":coin:" in data and ":cards:" in data
