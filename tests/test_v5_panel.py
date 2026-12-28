from keyboards.panel import PANEL, ROOT_CATEGORIES


def test_every_admin_button_lives_in_exactly_one_menu():
    targets = [fn(1) for menu in PANEL.values() for _text, fn, _perm in menu["items"]]
    assert len(targets) == len(set(targets))


def test_root_menu_lists_every_section():
    assert [key for key, _title, _perms in ROOT_CATEGORIES] == list(PANEL)
