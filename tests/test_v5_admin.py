from admin.permissions import required_perm
from keyboards import admin as admin_keyboards


def test_system_toggles_have_their_own_permissions():
    assert required_perm("av2:1:sys:maint:0::1") == "settings.maintenance"
    assert required_perm("av2:1:sys:rank:0:weighted:1") == "settings.ranking"


def test_old_duplicate_settings_menu_is_gone():
    assert not hasattr(admin_keyboards, "admin_settings_kb")
