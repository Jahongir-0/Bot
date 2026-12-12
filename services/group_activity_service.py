"""Guruh faolligini hisoblash (xotirada yig'ib, har ~30 soniyada bazaga yozadi).

Har bir xabar uchun bazaga yozmaymiz: (guruh, foydalanuvchi, kun) bo'yicha hisoblagich xotirada
to'planadi va scheduler tomonidan `flush()` bilan upsert qilinadi.
"""
from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta
from typing import Dict, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import get_settings
from models.group import GroupDayActivity

logger = logging.getLogger(__name__)

_BUF: Dict[Tuple[int, int, date], list] = {}
_LOCK = threading.Lock()
RETENTION_DAYS = 45


def _today() -> date:
    return datetime.now(ZoneInfo(get_settings().timezone)).date()


class GroupActivityService:
    @staticmethod
    def record(group_id: int, user_id: int, is_bot_action: bool = False) -> None:
        """Guruhda foydalanuvchi xabar yozdi (yoki bot buyrug'i/tugmasini ishlatdi)."""
        if not group_id or not user_id:
            return
        key = (int(group_id), int(user_id), _today())
        with _LOCK:
            row = _BUF.get(key)
            if row is None:
                if len(_BUF) > 200_000:  # xotirani himoyalash
                    _BUF.clear()
                row = _BUF[key] = [0, 0]
            if is_bot_action:
                row[1] += 1
            else:
                row[0] += 1

    @staticmethod
    async def flush(session: AsyncSession) -> int:
        """Yig'ilgan hisoblagichlarni bazaga qo'shadi. Yozilgan yozuvlar sonini qaytaradi."""
        with _LOCK:
            items = list(_BUF.items())
            _BUF.clear()
        if not items:
            return 0
        days = {k[2] for k, _ in items}
        gids = {k[0] for k, _ in items}
        uids = {k[1] for k, _ in items}
        wanted = {k for k, _ in items}
        existing = {}
        rows = (
            await session.execute(
                select(GroupDayActivity).where(
                    GroupDayActivity.day.in_(days),
                    GroupDayActivity.group_id.in_(gids),
                    GroupDayActivity.user_id.in_(uids),
                )
            )
        ).scalars().all()
        for r in rows:
            key = (r.group_id, r.user_id, r.day)
            if key in wanted:
                existing[key] = r
        written = 0
        for (gid, uid, day), (msgs, acts) in items:
            row = existing.get((gid, uid, day))
            if row is None:
                session.add(GroupDayActivity(group_id=gid, user_id=uid, day=day, msgs=msgs, bot_actions=acts))
            else:
                row.msgs = int(row.msgs or 0) + msgs
                row.bot_actions = int(row.bot_actions or 0) + acts
            written += 1
        try:
            await session.flush()
        except Exception as exc:  # parallel yozuv to'qnashuvi: keyingi flush'ga qaytaramiz
            logger.warning("Group activity flush xatosi: %s", exc)
            await session.rollback()
            with _LOCK:
                for k, (m, a) in items:
                    cur = _BUF.setdefault(k, [0, 0])
                    cur[0] += m
                    cur[1] += a
            return 0
        return written

    @staticmethod
    async def cleanup(session: AsyncSession) -> int:
        cutoff = _today() - timedelta(days=RETENTION_DAYS)
        res = await session.execute(delete(GroupDayActivity).where(GroupDayActivity.day < cutoff))
        return int(res.rowcount or 0)
