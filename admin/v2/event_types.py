"""EVENT TURLARI: nom + qiymat. Yaratish, tahrirlash, o'chirish; kartalarini ko'rish; event boshlashga o'tish."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from admin.filters import IsAdminFilter
from admin.v2.common import AdminV2States, _deny_if_no_perm
from database.session import get_session
from models.event_category import EventCategory
from services.community_service import CommunityService
from services.event_type_service import EventTypeService
from utils.callback_data import AdminCb, AdmV2Cb
from utils.formatting import esc
from utils.tg_helpers import NotCommandFilter, edit_or_answer

logger = logging.getLogger(__name__)
router = Router(name="admin_v2_event_types")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())

SEC = "evtype"
PERM = "events"


def _cb(owner: int, act: str, tid: int = 0) -> str:
    return AdmV2Cb(owner_id=owner, sec=SEC, act=act, tid=tid).pack()


def _btn(text: str, owner: int, act: str, tid: int = 0) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text[:60], callback_data=_cb(owner, act, tid))


def _back_events(owner: int) -> InlineKeyboardButton:
    return InlineKeyboardButton(text="⬅️ Eventlar", callback_data=AdminCb(owner_id=owner, section="evt", action="menu").pack())


def _cancel_kb(owner: int, back: str = "v", tid: int = 0) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[_btn("❌ Bekor qilish", owner, back, tid)]])


async def _list_view(owner: int):
    async with get_session() as session:
        cats = await EventTypeService.list_all(session)
        counts = await EventTypeService.counts(session)
    lines = ["🏷 <b>EVENT TURLARI</b>", "━━━━━━━━━━━━━━━",
             "Bu — eventga mansub kartalar guruhi (masalan «New Year»). Karta qo‘shishda rank o‘rniga shu tur tanlanadi.\n"]
    b = InlineKeyboardBuilder()
    for c in cats:
        n = counts.get(c.id, 0)
        flag = "" if c.is_active else " ⏸"
        lines.append(f"{c.emoji} <b>{esc(c.name)}</b>{flag} · 💎 {c.value:,} · 🎴 {n} ta karta")
        b.row(_btn(f"{c.emoji} {c.name} · {n} karta{flag}", owner, "d", c.id))
    if not cats:
        lines.append("📭 Hali event turi yo‘q.")
    b.row(_btn("➕ Yangi event turi", owner, "add"))
    b.row(_back_events(owner))
    return "\n".join(lines), b.as_markup()


async def _detail_view(owner: int, cat_id: int):
    async with get_session() as session:
        cat = await session.get(EventCategory, cat_id)
        counts = await EventTypeService.counts(session)
    if cat is None:
        return None
    n = counts.get(cat.id, 0)
    text = (
        f"{cat.emoji} <b>{esc(cat.name)}</b>\n━━━━━━━━━━━━━━━\n"
        f"💎 Qiymat: <b>{cat.value:,}</b> 🪙\n🎴 Kartalar: <b>{n}</b> ta\n"
        f"📌 Holat: {'🟢 Faol' if cat.is_active else '⏸ Faol emas (karta qo‘shishda chiqmaydi)'}\n\n"
        "<i>Karta qo‘shish: Kartalar → Karta qo‘shish → Rank tanlashda «🎯 EVENT». "
        "Event boshlash: Eventlar → Yangi event → shu tur kartalari.</i>"
    )
    b = InlineKeyboardBuilder()
    b.row(_btn("✏️ Nomi", owner, "rn", cat.id), _btn("💎 Qiymati", owner, "rv", cat.id))
    b.row(InlineKeyboardButton(text=f"🎴 Kartalari ({n})", callback_data=AdmV2Cb(owner_id=owner, sec="cards", act="view_tabs", ext=f"evcat.{cat.id}").pack()))
    b.row(InlineKeyboardButton(text="🎯 Shu tur bilan event boshlash", callback_data=AdminCb(owner_id=owner, section="evt", action="pick", page=1, extra=f"cat{cat.id}").pack()))
    b.row(_btn("⏸ Faolsizlantirish" if cat.is_active else "▶️ Faollashtirish", owner, "tg", cat.id), _btn("🗑 O‘chirish", owner, "dl", cat.id))
    b.row(_btn("⬅️ Event turlari", owner, "v"))
    return text, b.as_markup()


@router.callback_query(AdmV2Cb.filter(F.sec == SEC))
async def cb_evtype(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, PERM):
        return
    await state.clear()
    owner = callback.from_user.id
    act, tid = callback_data.act, callback_data.tid

    if act == "v":
        text, kb = await _list_view(owner)
        await edit_or_answer(callback, text, reply_markup=kb)
        return
    if act == "d":
        view = await _detail_view(owner, tid)
        if view is None:
            await callback.answer("Topilmadi.", show_alert=True)
            return
        await edit_or_answer(callback, view[0], reply_markup=view[1])
        return
    if act == "add":
        await state.set_state(AdminV2States.evtype_name)
        await state.update_data(owner_tg_id=owner)
        await edit_or_answer(callback, "🏷 <b>YANGI EVENT TURI (1/2)</b>\n\nNomini yozing (masalan: <code>New Year</code>):",
                             reply_markup=_cancel_kb(owner))
        return
    if act in ("rn", "rv"):
        await state.set_state(AdminV2States.evtype_rename if act == "rn" else AdminV2States.evtype_revalue)
        await state.update_data(owner_tg_id=owner, evtype_id=tid)
        await edit_or_answer(
            callback, "✏️ Yangi nomni yozing:" if act == "rn" else "💎 Yangi qiymatni yozing (coin, masalan <code>5000</code>):",
            reply_markup=_cancel_kb(owner, "d", tid),
        )
        return
    if act == "tg":
        async with get_session() as session:
            res = await EventTypeService.toggle_active(session, tid)
            await session.commit()
        await callback.answer("🟢 Faollashtirildi" if res else "⏸ Faolsizlantirildi")
        view = await _detail_view(owner, tid)
        if view:
            await edit_or_answer(callback, view[0], reply_markup=view[1], answer=False)
        return
    if act == "dl":
        await edit_or_answer(
            callback, "🗑 <b>Event turini o‘chirasizmi?</b>\nFaqat kartasi yo‘q turni o‘chirish mumkin.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[_btn("✅ Ha, o‘chirish", owner, "dlgo", tid), _btn("❌ Yo‘q", owner, "d", tid)]]),
        )
        return
    if act == "dlgo":
        async with get_session() as session:
            ok, msg = await EventTypeService.delete(session, tid)
            if ok:
                await CommunityService.log_audit(session, owner, "event_type_delete", "event_type", str(tid))
            await session.commit()
        await callback.answer(msg, show_alert=not ok)
        text, kb = await _list_view(owner)
        await edit_or_answer(callback, text, reply_markup=kb, answer=False)
        return
    await callback.answer()


@router.message(AdminV2States.evtype_name, NotCommandFilter())
async def fsm_evtype_name(message: Message, state: FSMContext) -> None:
    name = (message.text or "").strip()
    if len(name) < 2 or len(name) > 64:
        await message.answer("⚠️ Nom 2–64 belgi bo‘lsin.")
        return
    await state.update_data(evtype_new_name=name)
    await state.set_state(AdminV2States.evtype_value)
    await message.answer("🏷 <b>YANGI EVENT TURI (2/2)</b>\n\n💎 Karta qiymatini yozing (coin, masalan <code>5000</code>):",
                         reply_markup=_cancel_kb(message.from_user.id))


@router.message(AdminV2States.evtype_value, NotCommandFilter())
async def fsm_evtype_value(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").replace(" ", "").replace(",", "")
    if not raw.isdigit():
        await message.answer("⚠️ Qiymatni butun son bilan yozing.")
        return
    data = await state.get_data()
    async with get_session() as session:
        ok, msg, cat = await EventTypeService.create(session, data.get("evtype_new_name", ""), int(raw), message.from_user.id)
        if ok:
            await CommunityService.log_audit(session, message.from_user.id, "event_type_create", "event_type", str(cat.id),
                                             details={"name": cat.name, "value": cat.value})
        await session.commit()
    if not ok:
        await message.answer(f"⚠️ {esc(msg)}")
        return
    await state.clear()
    text, kb = await _list_view(message.from_user.id)
    await message.answer(f"✅ <b>{esc(cat.name)}</b> yaratildi!\n\n{text}", reply_markup=kb)


@router.message(AdminV2States.evtype_rename, NotCommandFilter())
async def fsm_evtype_rename(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    async with get_session() as session:
        ok, msg = await EventTypeService.rename(session, int(data.get("evtype_id", 0)), message.text or "")
        await session.commit()
    if not ok:
        await message.answer(f"⚠️ {esc(msg)}")
        return
    await state.clear()
    view = await _detail_view(message.from_user.id, int(data["evtype_id"]))
    await message.answer(f"✅ {esc(msg)}\n\n{view[0]}", reply_markup=view[1])


@router.message(AdminV2States.evtype_revalue, NotCommandFilter())
async def fsm_evtype_revalue(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").replace(" ", "").replace(",", "")
    if not raw.isdigit():
        await message.answer("⚠️ Qiymatni butun son bilan yozing.")
        return
    data = await state.get_data()
    async with get_session() as session:
        ok, msg = await EventTypeService.set_value(session, int(data.get("evtype_id", 0)), int(raw))
        await session.commit()
    await state.clear()
    view = await _detail_view(message.from_user.id, int(data["evtype_id"]))
    await message.answer(f"{'✅' if ok else '⚠️'} {esc(msg)}\n\n{view[0]}", reply_markup=view[1])
