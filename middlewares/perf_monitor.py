"""Har bir yangilanish (xabar/tugma) ishlov vaqtini o'lchaydi. Sekinlari (>1.5s) logga yoziladi, /tezlik da ko'rinadi."""
from __future__ import annotations

import logging
import time
from collections import deque
from typing import Any, Awaitable, Callable, Deque, Dict, List, Tuple

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, Update

logger = logging.getLogger(__name__)

SLOW_UPDATE_SECONDS = 1.5
_SAMPLES: Deque[Tuple[float, str, float]] = deque(maxlen=4000)  # (vaqt, belgi, davomiylik)


def _label(update: Update) -> str:
    if update.callback_query is not None and update.callback_query.data:
        parts = update.callback_query.data.split(":")
        return "btn:" + ":".join(p for p in (parts[0], parts[2] if len(parts) > 2 else "", parts[3] if len(parts) > 3 and parts[0] in ("av2", "adm") else "") if p)
    if update.message is not None:
        txt = (update.message.text or "").split()
        if txt and txt[0].startswith("/"):
            return "cmd:" + txt[0].split("@")[0]
        return "msg"
    if update.inline_query is not None:
        return "inline"
    return "other"


class PerfMonitorMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        t0 = time.perf_counter()
        try:
            return await handler(event, data)
        finally:
            dt = time.perf_counter() - t0
            try:
                label = _label(event) if isinstance(event, Update) else type(event).__name__
                _SAMPLES.append((time.time(), label, dt))
                if dt >= SLOW_UPDATE_SECONDS:
                    logger.warning("SEKIN YANGILANISH %.2fs: %s", dt, label)
            except Exception:
                pass


def summary(window_sec: int = 900) -> Dict[str, Any]:
    now = time.time()
    rows = [(lbl, dt) for ts, lbl, dt in _SAMPLES if now - ts <= window_sec]
    if not rows:
        return {"count": 0}
    durs = sorted(dt for _l, dt in rows)
    per: Dict[str, List[float]] = {}
    for lbl, dt in rows:
        per.setdefault(lbl, []).append(dt)
    worst = sorted(((lbl, len(v), sum(v) / len(v), max(v)) for lbl, v in per.items()), key=lambda x: -x[3])[:8]
    return {
        "count": len(rows),
        "avg": sum(durs) / len(durs),
        "p95": durs[min(len(durs) - 1, int(len(durs) * 0.95))],
        "max": durs[-1],
        "worst": worst,
    }
