from keyboards.panel import PANEL, ROOT_CATEGORIES, button_allowed, visible_items
from services.admin_staff_logic import PROFESSIONS
from utils.constants import ADMIN_PERMISSION_SECTIONS


def test_every_function_lives_in_exactly_one_profession():
    targets = [fn(1) for menu in PANEL.values() for _text, fn, _perms in menu["items"]]
    assert len(targets) == len(set(targets))
    assert all(key in PROFESSIONS or key == "boss" for key in PANEL)
    assert [key for key, _title in ROOT_CATEGORIES] == list(PANEL)


def test_super_admin_sees_everything():
    everything = {key for key, _label in ADMIN_PERMISSION_SECTIONS}
    for key, menu in PANEL.items():
        assert len(visible_items(key, everything)) == len(menu["items"]), key


def test_one_granted_function_shows_only_that_button():
    perms = {"settings.daily"}
    shown = [text for key in PANEL for text, _fn, _p in visible_items(key, perms)]
    assert shown == ["🎁 Kunlik bonus"]
    assert not button_allowed("av2:1:econ:comm:0::1", perms)
    assert button_allowed("adm:1:settings:daily_menu:0::1", perms)
