from utils import nav_stack as n

C, U = 1, 2


def cb(*p):
    return ":".join(map(str, p))


def test_back_returns_exact_previous_screen():
    n.reset(C, U)
    lst3 = cb("col", U, "view", "all", "newest", 3, 0)
    det = cb("col", U, "card_detail", "d", "newest", 1, 2101)
    for d in (cb("nav", U, "home"), cb("nav", U, "cards"), cb("col", U, "view", "all", "newest", 1, 0), lst3, det):
        n.note_callback(C, U, d)
    assert n.resolve_back(C, U) == lst3
    assert n.resolve_back(C, U) == cb("nav", U, "cards")


def test_message_screen_falls_back_to_hardcoded():
    n.reset(C, U)
    n.note_callback(C, U, cb("nav", U, "search"))
    n.note_message(C, U)
    n.note_callback(C, U, cb("col", U, "card_detail", "srch", "newest", 1, 5))
    assert n.resolve_back(C, U) is None


def test_actions_are_never_replayed():
    n.reset(C, U)
    det = cb("col", U, "card_detail", "d", "newest", 1, 7)
    n.note_callback(C, U, cb("nav", U, "home"))
    n.note_callback(C, U, det)
    n.note_callback(C, U, cb("col", U, "lvl_do", "d", "newest", 1, 7))
    assert n.resolve_back(C, U) == det


def test_daily_back_goes_home():
    n.reset(C, U)
    n.note_callback(C, U, cb("nav", U, "home"))
    n.note_callback(C, U, cb("nav", U, "daily"))
    assert n.resolve_back(C, U) == cb("nav", U, "home")


def test_back_text_detection():
    assert n.is_back_text("⬅️ Orqaga")
    assert not n.is_back_text("⬅️")
    assert not n.is_back_text("➡️")


def test_function_level_permissions():
    from admin.permissions import normalize_toggle, perm_ok, required_perm

    assert required_perm("av2:1:cards:del_one:5::1") == "cards.delete"
    assert required_perm("av2:1:cards:unknown_act:0::1") == "cards"
    only_add = {"cards.add"}
    assert perm_ok(only_add, "cards") and perm_ok(only_add, "cards.add") and not perm_ok(only_add, "cards.delete")
    assert perm_ok({"cards"}, "cards.delete")
    assert sorted(normalize_toggle({"cards"}, "cards.delete"))[0] == "cards.add"


def test_search_text_normalize():
    from utils.search_text import normalize, tokenize

    assert normalize("Ōtsutsuki  Kaguya") == "otsutsuki kaguya"
    assert tokenize("Monkey D. Luffy") == ["monkey", "luffy"]
    assert tokenize("Eren O‘Brien") == ["eren", "obrien"]
