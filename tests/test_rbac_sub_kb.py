from keyboards.v2 import admin_rbac_sub_kb


def test_rbac_function_picker_builds_for_all_sections():
    from admin.permissions import SUB_PERMISSIONS

    kb = admin_rbac_sub_kb(1, 2, "", {"cards.add"})
    assert len(kb.inline_keyboard) == len(SUB_PERMISSIONS) + 1
    for sec in SUB_PERMISSIONS:
        assert admin_rbac_sub_kb(1, 2, sec, {sec}).inline_keyboard
