from admin.permissions import required_perm
from services import giveaway_service as giveaway

PEOPLE = [{"id": i, "tg": 1000 + i, "username": f"u{i}", "name": "A"} for i in range(50)]


def test_draw_picks_distinct_winners_or_everyone():
    winners = giveaway.draw(PEOPLE, 5)
    assert len({w["id"] for w in winners}) == 5
    assert len(giveaway.draw(PEOPLE, 0)) == 50


def test_texts_say_who_why_and_out_of_how_many():
    post = giveaway.channel_post("@admin", "Yangi yil <3", 500, 50, PEOPLE[:1], False)
    assert "@admin" in post and "Yangi yil &lt;3" in post and "<b>50</b>" in post and "@u0" in post
    assert "50 kishi ichidan siz yutdingiz" in giveaway.winner_message("@admin", "x", 1, 50, 1, False)
    assert "hammasiga" in giveaway.channel_post("@admin", "x", 1, 50, PEOPLE, True)


def test_channel_gift_needs_balance_permission():
    for act in ("ch", "pick", "mode", "gift_go"):
        assert required_perm(f"av2:1:bulkcoin:{act}:0::1") == "users.balance"
