from datetime import date

from services import puzzle_logic as PL
from services import season_points as SP


def test_puzzle_tasks_are_distinct_and_scaled():
    for diff in PL.PRESETS:
        for n in range(PL.MIN_PIECES, PL.MAX_PIECES + 1):
            tasks = PL.build_tasks(n, diff)
            assert len(tasks) == n
            assert len({t["type"] for t in tasks}) == n          # takrorlanmaydi
            assert all(t["type"] in PL.TASK_TYPES and t["target"] >= 1 for t in tasks)
    easy, hard = PL.build_tasks(4, "easy"), PL.build_tasks(4, "hard")
    assert all(h["target"] >= e["target"] for e, h in zip(easy, hard))
    assert len(PL.build_tasks(99, "medium")) == PL.MAX_PIECES    # chegaralanadi


def test_puzzle_progress_uses_baseline():
    assert PL.progress_value("quiz", 12, 10) == 2          # farq
    assert PL.progress_value("daily", 5, 99) == 5          # seriya — baseline'siz
    assert PL.progress_value("quiz", 3, 10) == 0           # manfiy bo'lmaydi
    assert PL.board([0], 4, [1]) == "🟩🟨⬜⬜"


def test_season_points_table_and_caps():
    today = date(2026, 12, 20)
    # kunlik limit: "daily" manbasi kuniga ko'pi bilan 4 ball
    assert SP.apply_daily_cap(1, "daily", 4, today) == 4
    assert SP.apply_daily_cap(1, "daily", 4, today) == 0
    # boshqa foydalanuvchi va boshqa kun mustaqil
    assert SP.apply_daily_cap(2, "daily", 4, today) == 4
    assert SP.apply_daily_cap(1, "daily", 4, date(2026, 12, 21)) == 4
    # o'yinlar: 3 ball × 15 marta = 45 limit
    got = sum(SP.apply_daily_cap(3, "game", 3, today) for _ in range(30))
    assert got == 45


def test_stars_and_vip_bonuses():
    assert SP.stars_points(0) == 0
    assert SP.stars_points(50) == 20 and SP.stars_points(10) == 12
    assert SP.stars_points(10_000) == SP.STARS_MAX
    assert SP.vip_points(10) == 11 and SP.vip_points(3) == 4 and SP.vip_points(0) == 0
    assert "Reytingga faqat" in SP.info_text()
