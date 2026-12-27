"""Fon vazifalari: havola saqlanadi (Python vazifani yarim yo'lda o'chirib yubormaydi), xato logga yoziladi."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Coroutine, Set

logger = logging.getLogger(__name__)

_TASKS: Set[asyncio.Task] = set()


def _done(task: asyncio.Task) -> None:
    _TASKS.discard(task)
    if not task.cancelled() and task.exception() is not None:
        logger.error("Fon vazifasi xatosi", exc_info=task.exception())


def spawn(coro: Coroutine[Any, Any, Any]) -> asyncio.Task:
    """Korutinani fonda ishga tushiradi."""
    task = asyncio.get_running_loop().create_task(coro)
    _TASKS.add(task)
    task.add_done_callback(_done)
    return task
