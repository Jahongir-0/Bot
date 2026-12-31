from admin.permissions import required_perm
from middlewares.callback_guard import debounce_seconds


def test_unmapped_admin_actions_still_need_section_permission():
    assert required_perm("adm:1:settings:cg_ed:0::1") == "settings.coin_gift"
    assert required_perm("adm:1:stars:menu:0::1") == "stars"
    assert required_perm("adm:1:schedule:overview:0::1") == "groups.schedule"
    assert required_perm("adm:1:groups:block_prompt:5:0:1") == "groups.block"


def test_paging_is_fast_and_money_buttons_are_protected():
    assert debounce_seconds("col:1:page:all:newest:2:0") < 1
    assert debounce_seconds("mkt:1:buy:5:1") >= 3
    assert debounce_seconds("av2:1:cards:give_go:3:7:1") >= 3
