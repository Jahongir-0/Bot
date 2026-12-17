import asyncio

import pytest

from utils.fair_claim import FairClaimWindow


async def _guess(win, key, order, delay):
    """Ishlov tezligidagi farqni (delay) taqlid qiladi: kechroq yozgan odam oldinroq yetib kelishi mumkin."""
    await asyncio.sleep(delay)
    return await win.join(key, order, f"user{order}")


@pytest.mark.asyncio
async def test_earlier_message_wins_even_if_handler_arrives_later():
    win = FairClaimWindow(window=0.2)
    # 101-xabar (oldinroq yozgan) ishlovchisi 50 ms kechikib keladi, 102-xabar esa birinchi yetib keladi
    r_late, r_early = await asyncio.gather(_guess(win, "k", 101, 0.05), _guess(win, "k", 102, 0.0))
    assert r_early is not None and r_late is None  # lider — birinchi yetib kelgan
    assert [o for o, _ in r_early] == [101, 102]   # lekin g'olib — eng kichik xabar ID


@pytest.mark.asyncio
async def test_single_guess_and_separate_drops_do_not_mix():
    win = FairClaimWindow(window=0.05)
    a, b = await asyncio.gather(_guess(win, "drop1", 5, 0), _guess(win, "drop2", 6, 0))
    assert [o for o, _ in a] == [5] and [o for o, _ in b] == [6]


@pytest.mark.asyncio
async def test_new_window_after_previous_closed():
    win = FairClaimWindow(window=0.05)
    first = await win.join("k", 1, "a")
    second = await win.join("k", 2, "b")
    assert [o for o, _ in first] == [1] and [o for o, _ in second] == [2]
