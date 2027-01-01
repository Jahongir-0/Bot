"""🧩 PUZZLE — karta bo'laklari: topshiriqlarni bajaring, bo'laklarni yig'ing, to'liq kartani oling."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database.session import get_session
from models.card import Card
from models.puzzle import CardPuzzle
from models.user import User
from services import puzzle_logic as PL
from services.puzzle_service import PuzzleService
from utils.callback_data import NavCb, PuzCb
from utils.constants import get_rarity_meta
from utils.formatting import dot, esc
from utils.tg_helpers import card_image_ref, edit_or_answer
from utils.timeutils import fmt_tashkent

logger = logging.getLogger(__name__)
router = Router(name="puzzle")


def _rank_label(card: Card) -> str:
    md = card.metadata_json if isinstance(card.metadata_json, dict) else {}
    if card.event_category_id:
        return f"🎯 {md.get('event_emoji', '🎯')} {md.get('event_name', 'Event')}"
    meta = get_rarity_meta(card.rarity)
    return f"{meta.emoji} {meta.name}"


async def _render(callback: CallbackQuery, text: str, kb: InlineKeyboardMarkup, photo=None) -> None:
    """Matnli yoki rasmli xabarni to'g'ri yangilaydi (rasmli ↔ matnli almashishda eskisini o'chirib yangisini yuboradi)."""
    msg = callback.message
    if msg is None:
        return
    try:
        if photo:
            if msg.photo:
                await msg.edit_caption(caption=text[:1020], reply_markup=kb)
            else:
                await msg.answer_photo(photo, caption=text[:1020], reply_markup=kb)
                await msg.delete()
            await callback.answer()
            return
        if msg.photo:
            await msg.answer(text, reply_markup=kb)
            await msg.delete()
            await callback.answer()
            return
    except Exception as exc:
        logger.debug("puzzle render: %s", exc)
    await edit_or_answer(callback, text, reply_markup=kb)


async def _list_view(owner: int, db_user: User):
    async with get_session() as session:
        user = await session.get(User, db_user.id)
        puzzles = await PuzzleService.list_open(session)
        lines = ["🧩 <b>PUZZLE — KARTA BO‘LAKLARI</b>", "━━━━━━━━━━━━━━━",
                 "Topshiriqlarni bajaring, har biri uchun <b>karta bo‘lagi</b> oling. Hamma bo‘lak yig‘ilsa — <b>to‘liq karta sizniki!</b>\n"]
        b = InlineKeyboardBuilder()
        for p in puzzles:
            card = await session.get(Card, p.card_id)
            if card is None or card.is_deleted:
                continue
            up = await PuzzleService.get_or_start(session, p, user)
            st = await PuzzleService.states(session, p, up, user)
            claimed = [s.idx for s in st if s.claimed]
            ready = [s.idx for s in st if s.done and not s.claimed]
            left = f" · ⏳ {fmt_tashkent(p.ends_at, '%d.%m')}" if p.ends_at else ""
            mark = "✅ " if up.completed else ""
            lines.append(f"{mark}🎴 <b>{esc(card.character_name)}</b> · {_rank_label(card)}\n   {PL.board(claimed, len(st), ready)} {len(claimed)}/{len(st)}{left}"
                         + (f"\n   🟨 Olishga tayyor: <b>{len(ready)}</b> ta!" if ready and not up.completed else ""))
            b.row(InlineKeyboardButton(text=f"{'✅' if up.completed else '🧩'} {card.character_name[:26]} · {len(claimed)}/{len(st)}"[:60],
                                       callback_data=PuzCb(owner_id=owner, act="d", pid=p.id).pack()))
        await session.commit()
    if not puzzles:
        lines.append("📭 Hozircha faol puzzle yo‘q. Tez orada yangi karta bo‘laklari paydo bo‘ladi!")
    b.row(InlineKeyboardButton(text="🎮 O‘yinlar", callback_data=NavCb(owner_id=owner, target="grp_play").pack()),
          InlineKeyboardButton(text="🏠 Bosh menu", callback_data=NavCb(owner_id=owner, target="home").pack()))
    return "\n".join(lines)[:4000], b.as_markup()


async def _detail_view(owner: int, db_user: User, pid: int, note: str = ""):
    async with get_session() as session:
        user = await session.get(User, db_user.id)
        p = await session.get(CardPuzzle, pid)
        card = await session.get(Card, p.card_id) if p else None
        if p is None or card is None or card.is_deleted or not PuzzleService.is_open(p):
            return None
        up = await PuzzleService.get_or_start(session, p, user)
        st = await PuzzleService.states(session, p, up, user)
        await session.commit()
        photo = card_image_ref(card) if up.completed else None
    claimed = [s.idx for s in st if s.claimed]
    ready = [s.idx for s in st if s.done and not s.claimed]
    lines = []
    if note:
        lines += [note, ""]
    lines += [dot(f"🧩 <b>{esc(card.character_name)}</b>", esc(card.anime_name)), f"⭐ {_rank_label(card)}",
              f"{PL.board(claimed, len(st), ready)}  <b>{len(claimed)}/{len(st)}</b> bo‘lak", "━━━━━━━━━━━━━━━"]
    b = InlineKeyboardBuilder()
    for s in st:
        icon = "🟩" if s.claimed else ("🟨" if s.done else "⬜")
        lines.append(f"{icon} <b>{s.idx + 1}-bo‘lak</b>: {s.text}\n      {PL.bar(s.cur, s.target)} {s.cur}/{s.target}")
        if s.done and not s.claimed:
            b.row(InlineKeyboardButton(text=f"🧩 {s.idx + 1}-bo‘lakni olish", callback_data=PuzCb(owner_id=owner, act="claim", pid=pid, x=s.idx).pack()))
    if up.completed:
        lines.append("\n🏆 <b>Puzzle yakunlangan — karta sizda!</b>")
    lines.append("\n💡 <i>Topshiriqlar puzzle boshlanganidan keyingi faoliyatingiz bo‘yicha hisoblanadi.</i>")
    b.row(InlineKeyboardButton(text="🔄 Yangilash", callback_data=PuzCb(owner_id=owner, act="d", pid=pid).pack()),
          InlineKeyboardButton(text="⬅️ Puzzlelar", callback_data=PuzCb(owner_id=owner, act="l").pack()))
    return "\n".join(lines)[:1020], b.as_markup(), photo


@router.message(Command("puzzle"))
async def cmd_puzzle(message: Message, db_user: User) -> None:
    text, kb = await _list_view(message.from_user.id, db_user)
    await message.answer(text, reply_markup=kb)


@router.callback_query(NavCb.filter(F.target == "puzzle"))
async def cb_nav_puzzle(callback: CallbackQuery, db_user: User) -> None:
    text, kb = await _list_view(callback.from_user.id, db_user)
    await _render(callback, text, kb)


@router.callback_query(PuzCb.filter())
async def cb_puzzle(callback: CallbackQuery, callback_data: PuzCb, db_user: User) -> None:
    owner = callback.from_user.id
    if callback_data.act == "l":
        text, kb = await _list_view(owner, db_user)
        await _render(callback, text, kb)
        return
    if callback_data.act == "d":
        view = await _detail_view(owner, db_user, callback_data.pid)
        if view is None:
            await callback.answer("Bu puzzle tugagan.", show_alert=True)
            return
        await _render(callback, view[0], view[1], view[2])
        return
    if callback_data.act == "claim":
        async with get_session() as session:
            user = await session.get(User, db_user.id)
            puzzle = await session.get(CardPuzzle, callback_data.pid)
            if puzzle is None:
                await callback.answer("Puzzle topilmadi.", show_alert=True)
                return
            out = await PuzzleService.claim_piece(session, puzzle, user, callback_data.x)
            await session.commit()
            card_name = esc(out.card.character_name) if out.card else ""
        if not out.ok:
            await callback.answer(out.message[:190], show_alert=True)
            return
        note = out.message
        if out.completed:
            note = f"🎉 <b>TABRIKLAYMIZ!</b> Puzzle yakunlandi!\n🎴 <b>{card_name}</b> kartasi sizniki!"
            if out.level_up:
                note += "\n⬆️ Kartangiz bor edi — darajasi ko‘tarildi!"
        view = await _detail_view(owner, db_user, callback_data.pid, note=note)
        if view is not None:
            await _render(callback, view[0], view[1], view[2])
        else:
            await callback.answer(out.message[:190], show_alert=True)
        return
    await callback.answer()
