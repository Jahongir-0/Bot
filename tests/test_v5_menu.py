from keyboards.v2 import admin_v2_add_choice_kb


def test_add_menu_offers_only_manual_and_json():
    data = [b.callback_data for row in admin_v2_add_choice_kb(1).inline_keyboard for b in row]
    joined = " ".join(data)
    assert "add_start" in joined and "jsonq" in joined
    assert not any(":zip" in d or ":batch" in d for d in data)
