import pytest

from utils.admin_cmd_parser import parse_admin_text as p


@pytest.mark.parametrize("text,amount", [
    ("+500", 500), ("+500 coin", 500), ("+ 1000", 1000), ("500 coin", 500), ("1000 coin ber", 1000),
    ("-200", -200), ("500 coin ol", -500), ("+2k", 2000), ("+1.5k", 1500), ("+1m", 1_000_000),
    ("+1 000", 1000), ("coin 300", 300), ("coin -300", -300), ("+500 🪙", 500), ("+500 coin qo'sh", 500),
    ("+500 coin qo‘sh", 500), ("+500!", 500),
])
def test_coins(text, amount):
    c = p(text)
    assert c is not None and c.kind == "coins" and c.amount == amount


@pytest.mark.parametrize("text", [
    "salom", "+ salom", "500 ta", "+0", "ban qilaman senga", "coin yo'q", "+1.5", "ko'p coin", "", "/menu",
    "0 kun ban", "yaxshi karta ekan", "+99999999999999999",
])
def test_not_commands(text):
    assert p(text) is None


@pytest.mark.parametrize("text,hours,reason", [
    ("30 kun ban", 720, ""), ("ban 30 kun", 720, ""), ("ban 30 kunga", 720, ""), ("30 kunlik ban", 720, ""),
    ("ban", None, ""), ("ban ber", None, ""), ("umrbod ban", None, ""), ("ban umrbod", None, ""),
    ("2 soat ban", 2, ""), ("1 hafta ban", 168, ""), ("ban 2 oy", 1440, ""), ("7 kun ban: spam", 168, "spam"),
    ("ban sabab reklama", None, "reklama"), ("30 kun ban ber", 720, ""),
])
def test_ban(text, hours, reason):
    c = p(text)
    assert c is not None and c.kind == "ban" and c.hours == hours and c.reason == reason


@pytest.mark.parametrize("text", ["unban", "bandan ol", "bandan chiqar", "banni ol", "ban ol", "bandan olinsin"])
def test_unban(text):
    assert p(text).kind == "unban"


def test_cards_info_vip():
    assert p("karta berish").kind == "give_card" and p("karta berish").query == ""
    assert p("karta gojo").query == "gojo"
    assert p("karta ber epic").query == "epic"
    assert p("info").kind == "info" and p("vip").kind == "vip"
