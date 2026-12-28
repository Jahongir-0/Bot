"""Karta bo'laklari (puzzle): foydalanuvchi topshiriqlarni bajarib bo'laklarni yig'adi, hammasi yig'ilsa karta beriladi."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.base import ensure_utc, utcnow
from models.card import Card
from models.puzzle import CardPuzzle, UserPuzzle
from models.user import User
from models.user_card import UserCard
from services import puzzle_logic as PL

logger = logging.getLogger(__name__)


@dataclass
class PieceState:
    idx: int
    text: str
    cur: int
    target: int
    done: bool
    claimed: bool


@dataclass
class ClaimOutcome:
    ok: bool
    message: str
    completed: bool = False
    card: Optional[Card] = None
    level_up: bool = False


class PuzzleService:
    @staticmethod
    async def counters(session: AsyncSession, user: User) -> Dict[str, int]:
        battle = (user.stats or {}).get("battle") if isinstance(user.stats, dict) else {}
        drops = int((await session.execute(select(func.count(UserCard.id)).where(UserCard.user_id == user.id, UserCard.acquired_via == "drop"))).scalar_one() or 0)
        return {
            "daily": int(user.daily_streak or 0), "claim": drops, "quiz": int(user.quiz_wins or 0),
            "battle": int((battle or {}).get("wins", 0)), "game": int(user.game_wins or 0),
            "trade": int(user.trade_count or 0), "invite": int(user.referral_count or 0),
        }

    @staticmethod
    def is_open(p: CardPuzzle) -> bool:
        return bool(p.is_active) and (p.ends_at is None or ensure_utc(p.ends_at) > utcnow())

    @staticmethod
    async def list_open(session: AsyncSession) -> List[CardPuzzle]:
        rows = (await session.execute(select(CardPuzzle).where(CardPuzzle.is_active.is_(True)).order_by(CardPuzzle.id.desc()))).scalars().all()
        return [p for p in rows if PuzzleService.is_open(p)]

    @staticmethod
    async def get_or_start(session: AsyncSession, puzzle: CardPuzzle, user: User) -> UserPuzzle:
        up = (await session.execute(select(UserPuzzle).where(UserPuzzle.puzzle_id == puzzle.id, UserPuzzle.user_id == user.id))).scalar_one_or_none()
        if up is None:
            up = UserPuzzle(puzzle_id=puzzle.id, user_id=user.id, baselines=await PuzzleService.counters(session, user), claimed=[], completed=False)
            session.add(up)
            await session.flush()
        return up

    @staticmethod
    async def states(session: AsyncSession, puzzle: CardPuzzle, up: UserPuzzle, user: User) -> List[PieceState]:
        cur = await PuzzleService.counters(session, user)
        out: List[PieceState] = []
        claimed = {int(x) for x in (up.claimed or [])}
        for i, task in enumerate(puzzle.tasks or []):
            t = task.get("type", "")
            value = PL.progress_value(t, cur.get(t, 0), (up.baselines or {}).get(t, 0))
            target = int(task.get("target", 1))
            out.append(PieceState(i, PL.task_text(task), min(value, target), target, value >= target, i in claimed))
        return out

    @staticmethod
    async def claim_piece(session: AsyncSession, puzzle: CardPuzzle, user: User, idx: int) -> ClaimOutcome:
        if not PuzzleService.is_open(puzzle):
            return ClaimOutcome(False, "Bu puzzle tugagan.")
        from services.user_service import UserService

        user = await UserService.lock_user(session, user.id)  # mukofot ikki marta berilmasin
        up = await PuzzleService.get_or_start(session, puzzle, user)
        await session.refresh(up)
        if up.completed:
            return ClaimOutcome(False, "Siz bu puzzleni allaqachon yakunlagansiz.")
        states = await PuzzleService.states(session, puzzle, up, user)
        if not (0 <= idx < len(states)):
            return ClaimOutcome(False, "Bo‘lak topilmadi.")
        st = states[idx]
        if st.claimed:
            return ClaimOutcome(False, "Bu bo‘lak allaqachon olingan.")
        if not st.done:
            return ClaimOutcome(False, f"Topshiriq hali bajarilmagan: {st.cur}/{st.target}")
        up.claimed = sorted({*(int(x) for x in (up.claimed or [])), idx})
        await session.flush()
        if len(up.claimed) < len(states):
            return ClaimOutcome(True, f"🧩 {idx + 1}-bo‘lak olindi! ({len(up.claimed)}/{len(states)})")
        # Hamma bo'lak yig'ildi — karta beriladi
        card = await session.get(Card, puzzle.card_id)
        if card is None or card.is_deleted:
            return ClaimOutcome(False, "Mukofot kartasi topilmadi. Adminga murojaat qiling.")
        up.completed = True
        puzzle.completed_count = int(puzzle.completed_count or 0) + 1
        level_up = await PuzzleService._grant(session, user, card)
        await session.flush()
        return ClaimOutcome(True, "🎉 Puzzle yakunlandi!", completed=True, card=card, level_up=level_up)

    @staticmethod
    async def _grant(session: AsyncSession, user: User, card: Card) -> bool:
        from services.card_level_service import CardLevelService
        from services.settings_service import SettingsService
        from services.user_service import UserService

        if await UserService.owns_card(session, user.id, card.id):
            await CardLevelService.apply_duplicate(session, user.id, card)
            await UserService.recompute_card_counts(session, user.id, add_xp=40)
            return True
        rcfg = await SettingsService.get_rarity_config(session)
        uc = UserCard(user_id=user.id, card_id=card.id, level=max(1, int(getattr(card, "preset_level", 1) or 1)),
                      acquired_via="puzzle", acquired_price_coins=CardLevelService.rank_value_for_card(card, rcfg))
        session.add(uc)
        await session.flush()
        uc.serial_number = 10000 + uc.id
        await UserService.recompute_card_counts(session, user.id, add_xp=40)
        return False
