from admin.permissions import required_perm
from admin.v2.bulk_coins import parse_targets
from utils.card_text import clean_description, same_character


def test_leaked_json_is_cut_from_description():
    raw = 'Aktyorlik bilan shug‘ullanadi.",\n  "age": "16 (MyWaifuList'
    assert clean_description(raw) == "Aktyorlik bilan shug‘ullanadi."
    assert clean_description('U "Oshi no Ko" qahramoni.') == 'U "Oshi no Ko" qahramoni.'


def test_typed_name_is_not_replaced_by_another_character():
    assert same_character("Gojo", "Gojo Satoru")
    assert not same_character("Mem Cho", "Aqua Hoshino")


def test_bulk_coin_list_and_permission():
    assert parse_targets("@ali, t.me/vali\n123456 @ALI") == ["ali", "vali", "123456"]
    assert required_perm("av2:1:bulkcoin:go:0::1") == "users.balance"
