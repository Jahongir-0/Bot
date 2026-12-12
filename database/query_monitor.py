"""Sekin SQL so'rovlarni aniqlash: har bir so'rov vaqti o'lchanadi, sekinlari logga yoziladi va /tezlik da ko'rsatiladi."""
from __future__ import annotations

import logging
import time
from typing import Dict, List, Tuple

from sqlalchemy import event

logger = logging.getLogger(__name__)

SLOW_SECONDS = 0.35
_STATS: Dict[str, List[float]] = {}  # so'rov boshi -> [soni, jami vaqt, eng uzun]
_INSTALLED = False


def install(engine) -> None:
    global _INSTALLED
    if _INSTALLED:
        return
    _INSTALLED = True
    sync = engine.sync_engine

    @event.listens_for(sync, "before_cursor_execute")
    def _before(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        conn.info.setdefault("_qt", []).append(time.perf_counter())

    @event.listens_for(sync, "after_cursor_execute")
    def _after(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        stack = conn.info.get("_qt")
        if not stack:
            return
        dt = time.perf_counter() - stack.pop()
        key = " ".join(statement.split())[:120]
        row = _STATS.get(key)
        if row is None:
            if len(_STATS) > 400:
                for k in sorted(_STATS, key=lambda x: _STATS[x][1])[:100]:
                    _STATS.pop(k, None)
            row = _STATS[key] = [0.0, 0.0, 0.0]
        row[0] += 1
        row[1] += dt
        row[2] = max(row[2], dt)
        if dt >= SLOW_SECONDS:
            logger.warning("SEKIN SQL %.2fs: %s", dt, key)


def top(n: int = 8) -> List[Tuple[str, int, float, float]]:
    """[(so'rov, soni, jami soniya, eng uzun soniya)] — jami vaqt bo'yicha."""
    rows = sorted(_STATS.items(), key=lambda kv: -kv[1][1])[:n]
    return [(k, int(v[0]), round(v[1], 2), round(v[2], 2)) for k, v in rows]


def reset() -> None:
    _STATS.clear()
