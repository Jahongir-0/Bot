from types import SimpleNamespace

from services.battle_service import rank_fighters


def test_only_fighters_are_ranked_in_a_stable_order():
    u = [SimpleNamespace(id=i) for i in range(5)]
    rows = [
        (u[0], {"rating": 30, "wins": 2, "losses": 0}),
        (u[1], {"rating": 30, "wins": 3, "losses": 1}),
        (u[2], {"rating": 0, "wins": 0, "losses": 2}),
        (u[3], {"rating": 0, "wins": 0, "losses": 0}),
        (u[4], None),
    ]
    assert [row[3].id for row in rank_fighters(rows)] == [1, 0, 2]
