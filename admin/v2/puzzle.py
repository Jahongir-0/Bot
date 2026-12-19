"""PUZZLE (karta bo'laklari) yaratish va boshqarish: karta tanlash → bo'laklar soni → qiyinlik → muddat."""
from __future__ import annotations

import logging
from datetime import timedelta

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import delete, func, or_, select

from admin.filters import IsAdminFilter
from admin.v2.common import AdminV2States, _deny_if_no_perm
from database.session import get_session
from models.base import utcnow
from models.card import Card
from models.puzzle import CardPuzzle, UserPuzzle
from services import puzzle_logic as PL
from services.community_service import CommunityService
from utils.callback_data import AdminCb, AdmV2Cb
from utils.constants import get_rarity_meta
from utils.formatting import esc
from utils.tg_helpers import NotCommandFilter, edit_or_answer
from utils.timeutils import fmt_tashkent

logger = logging.getLogger(__name__)
router = Router(name="admin_v2_puzzle")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())
SEC, PERM = "puzzle", "events"


def _btn(text: str, owner: int, act: str, tid: int = 0, ext: str = "", p: int = 1) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text[:60], callback_data=AdmV2Cb(owner_id=owner, sec=SEC, act=act, tid=tid, ext=ext, p=p).pack())


def _card_label(c: Card) -> str:
    md = c.metadata_json if isinstance(c.metadata_json, dict) else {}
    return f"{md.get('event_emoji', '🎯')} EVENT" if c.event_category_id else f"{get_rarity_meta(c.rarity).emoji} {get_rarity_meta(c.rarity).name}"


async def _list_view(owner: int):
    async with get_session() as session:
        rows = (await session.execute(select(CardPuzzle).order_by(CardPuzzle.id.desc()).limit(30))).scalars().all()
        cards = {c.id: c for c in (await session.execute(select(Card).where(Card.id.in_([p.card_id for p in rows])))).scalars().all()} if rows else {}
    lines = ["🧩 <b>PUZZLE — KARTA BO‘LAKLARI</b>", "━━━━━━━━━━━━━━━",
             "Karta N ta bo‘lakka bo‘linadi. Foydalanuvchi har bir bo‘lakni topshiriq (kunlik bonus, viktorina, jang va h.k.) "
             "orqali oladi; hammasi yig‘ilsa karta beriladi.\n"]
    b = InlineKeyboardBuilder()
    for p in rows:
        c = cards.get(p.card_id)
        name = c.character_name if c else f"#{p.card_id}"
        state = "🟢" if p.is_active and (p.ends_at is None or p.ends_at > utcnow()) else "⏸"
        lines.append(f"{state} <b>{esc(name)}</b> · {p.pieces} bo‘lak · {PL.DIFFICULTY_LABELS.get(p.difficulty, p.difficulty)} · 🏆 {p.completed_count} yig‘gan")
        b.row(_btn(f"{state} {name[:24]} · {p.pieces} bo‘lak", owner, "d", p.id))
    if not rows:
        lines.append("📭 Hali puzzle yo‘q.")
    b.row(_btn("➕ Yangi puzzle", owner, "add"))
    b.row(InlineKeyboardButton(text="⬅️ Eventlar", callback_data=AdminCb(owner_id=owner, section="evt", action="menu").pack()))
    return "\n".join(lines)[:4000], b.as_markup()


async def _detail_view(owner: int, pid: int):
    async with get_session() as session:
        p = await session.get(CardPuzzle, pid)
        if p is None:
            return None
        card = await session.get(Card, p.card_id)
        started = int((await session.execute(select(func.count(UserPuzzle.id)).where(UserPuzzle.puzzle_id == pid))).scalar_one() or 0)
    lines = [f"🧩 <b>PUZZLE #{p.id}</b>", "━━━━━━━━━━━━━━━",
             f"🎴 Karta: <b>{esc(card.character_name) if card else p.card_id}</b>" + (f" · {_card_label(card)}" if card else ""),
             f"🧩 Bo‘laklar: <b>{p.pieces}</b> · {PL.DIFFICULTY_LABELS.get(p.difficulty, p.difficulty)}",
             f"⏳ Muddat: <b>{fmt_tashkent(p.ends_at) if p.ends_at else 'cheksiz'}</b>",
             f"📌 Holat: {'🟢 faol' if p.is_active else '⏸ to‘xtatilgan'}",
             f"👥 Boshlaganlar: <b>{started}</b> · 🏆 Yig‘ganlar: <b>{p.completed_count}</b>", "", "<b>Topshiriqlar:</b>"]
    lines += [f"{i + 1}. {PL.task_text(t)}" for i, t in enumerate(p.tasks or [])]
    b = InlineKeyboardBuilder()
    b.row(_btn("⏸ To‘xtatish" if p.is_active else "▶️ Yoqish", owner, "tg", pid), _btn("🗑 O‘chirish", owner, "dl", pid))
    b.row(_btn("⬅️ Puzzlelar", owner, "v"))
    return "\n".join(lines), b.as_markup()


@router.callback_query(AdmV2Cb.filter(F.sec == SEC))
async def cb_puzzle(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, PERM):
        return
    await state.clear()
    owner, act, tid, ext, pcount = callback.from_user.id, callback_data.act, callback_data.tid, callback_data.ext, callback_data.p

    if act == "v":
        text, kb = await _list_view(owner)
        await edit_or_answer(callback, text, reply_markup=kb)
    elif act == "add":
        await state.set_state(AdminV2States.puzzle_search)
        await state.update_data(owner_tg_id=owner)
        await edit_or_answer(callback, "🧩 <b>YANGI PUZZLE (1/4)</b>\n\nMukofot kartasining <b>ismini</b> yoki anime nomini yozing:",
                             reply_markup=InlineKeyboardMarkup(inline_keyboard=[[_btn("❌ Bekor qilish", owner, "v")]]))
    elif act == "pp":   # karta tanlandi → bo'laklar soni
        b = InlineKeyboardBuilder()
        b.row(*[_btn(f"{n} bo‘lak", owner, "pdiff", tid, p=n) for n in range(PL.MIN_PIECES, PL.MAX_PIECES + 1)][:3])
        b.row(*[_btn(f"{n} bo‘lak", owner, "pdiff", tid, p=n) for n in range(PL.MIN_PIECES, PL.MAX_PIECES + 1)][3:])
        b.row(_btn("❌ Bekor", owner, "v"))
        await edit_or_answer(callback, "🧩 <b>YANGI PUZZLE (2/4)</b>\n\nKarta nechta bo‘lakka bo‘linsin?", reply_markup=b.as_markup())
    elif act == "pdiff":
        b = InlineKeyboardBuilder()
        for key, label in PL.DIFFICULTY_LABELS.items():
            b.row(_btn(label, owner, "pdur", tid, key, pcount))
        b.row(_btn("❌ Bekor", owner, "v"))
        await edit_or_answer(callback, f"🧩 <b>YANGI PUZZLE (3/4)</b>\n\n{pcount} bo‘lak. Topshiriqlar qiyinligi:\n"
                             "🟢 Oson — tez yig‘iladi · 🟡 O‘rtacha · 🔴 Qiyin — haftalar talab qiladi", reply_markup=b.as_markup())
    elif act == "pdur":
        b = InlineKeyboardBuilder()
        b.row(*[_btn(f"{d} kun", owner, "pmk", tid, f"{ext}.{d}", pcount) for d in (7, 14, 30)])
        b.row(_btn("♾ Cheksiz", owner, "pmk", tid, f"{ext}.0", pcount))
        b.row(_btn("❌ Bekor", owner, "v"))
        await edit_or_answer(callback, "🧩 <b>YANGI PUZZLE (4/4)</b>\n\nPuzzle necha kun davom etsin?", reply_markup=b.as_markup())
    elif act == "pmk":
        diff, _, days = ext.partition(".")
        tasks = PL.build_tasks(pcount, diff)
        async with get_session() as session:
            card = await session.get(Card, tid)
            if card is None or card.is_deleted:
                await callback.answer("Karta topilmadi.", show_alert=True)
                return
            ends = utcnow() + timedelta(days=int(days)) if days.isdigit() and int(days) > 0 else None
            pz = CardPuzzle(card_id=tid, pieces=len(tasks), tasks=tasks, difficulty=diff if diff in PL.PRESETS else "medium",
                            is_active=True, ends_at=ends, created_by=owner)
            session.add(pz)
            await session.flush()
            await CommunityService.log_audit(session, owner, "puzzle_create", "puzzle", str(pz.id),
                                             details={"character": card.character_name, "card_id": card.id, "pieces": len(tasks)})
            pid = pz.id
            await session.commit()
        await callback.answer("✅ Puzzle yaratildi!")
        view = await _detail_view(owner, pid)
        await edit_or_answer(callback, "✅ <b>Puzzle ishga tushdi!</b> Foydalanuvchilar: O‘yinlar → 🧩 Puzzle\n\n" + view[0], reply_markup=view[1], answer=False)
    elif act == "d":
        view = await _detail_view(owner, tid)
        if view is None:
            await callback.answer("Topilmadi.", show_alert=True)
            return
        await edit_or_answer(callback, view[0], reply_markup=view[1])
    elif act == "tg":
        async with get_session() as session:
            p = await session.get(CardPuzzle, tid)
            if p is not None:
                p.is_active = not p.is_active
            await session.commit()
        view = await _detail_view(owner, tid)
        await callback.answer("Yangilandi.")
        await edit_or_answer(callback, view[0], reply_markup=view[1], answer=False)
    elif act == "dl":
        await edit_or_answer(callback, "🗑 <b>Puzzleni o‘chirasizmi?</b>\nFoydalanuvchilarning yig‘gan bo‘laklari ham o‘chadi (berilgan kartalar qoladi).",
                             reply_markup=InlineKeyboardMarkup(inline_keyboard=[[_btn("✅ Ha", owner, "dlgo", tid), _btn("❌ Yo‘q", owner, "d", tid)]]))
    elif act == "dlgo":
        async with get_session() as session:
            await session.execute(delete(UserPuzzle).where(UserPuzzle.puzzle_id == tid))
            await session.execute(delete(CardPuzzle).where(CardPuzzle.id == tid))
            await CommunityService.log_audit(session, owner, "puzzle_delete", "puzzle", str(tid))
            await session.commit()
        await callback.answer("🗑 O‘chirildi.")
        text, kb = await _list_view(owner)
        await edit_or_answer(callback, text, reply_markup=kb, answer=False)
    else:
        await callback.answer()


@router.message(AdminV2States.puzzle_search, NotCommandFilter())
async def fsm_puzzle_search(message: Message, state: FSMContext) -> None:
    q = (message.text or "").strip()
    if len(q) < 2:
        await message.answer("⚠️ Kamida 2 ta harf yozing.")
        return
    owner = message.from_user.id
    async with get_session() as session:
        cards = (await session.execute(
            select(Card).where(Card.is_deleted.is_(False), or_(Card.character_name.ilike(f"%{q}%"), Card.anime_name.ilike(f"%{q}%"), Card.card_code.ilike(q)))
            .order_by(Card.id.desc()).limit(10))).scalars().all()
    if not cards:
        await message.answer("📭 Karta topilmadi. Boshqacha yozib ko‘ring:")
        return
    b = InlineKeyboardBuilder()
    for c in cards:
        b.row(_btn(f"{c.character_name[:22]} · {_card_label(c)}", owner, "pp", c.id))
    b.row(_btn("❌ Bekor", owner, "v"))
    await state.clear()
    await message.answer(f"🔎 «{esc(q)}» — {len(cards)} ta karta:\n👇 Mukofot kartasini tanlang:", reply_markup=b.as_markup())
