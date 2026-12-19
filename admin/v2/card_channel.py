"""KARTA KANALI (faqat bosh admin): kanal qo'shish/olib tashlash, hamma kartalarni yuborish, yangilarini avto yuborish."""
from __future__ import annotations

import logging
import re

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import delete

from admin.filters import IsAdminFilter
from admin.v2.common import AdminV2States
from database.session import get_session
from models.card_channel import CardChannelPost
from services import card_channel_service as S
from services.community_service import CommunityService
from utils.callback_data import AdminCb, AdmV2Cb
from utils.formatting import esc
from utils.tg_helpers import NotCommandFilter, edit_or_answer, is_super_admin
from utils.timeutils import fmt_tashkent
from models.base import utcnow

logger = logging.getLogger(__name__)
router = Router(name="admin_v2_card_channel")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())
SEC = "cardch"


def _cb(owner: int, act: str, tid: int = 0) -> str:
    return AdmV2Cb(owner_id=owner, sec=SEC, act=act, tid=tid).pack()


def _btn(text: str, owner: int, act: str, tid: int = 0) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text[:60], callback_data=_cb(owner, act, tid))


def _home_btn(owner: int) -> InlineKeyboardButton:
    return InlineKeyboardButton(text="⬅️ Admin Panel", callback_data=AdminCb(owner_id=owner, section="home").pack())


async def _home_view(owner: int):
    channels = await S.get_channels()
    total = await S.total_cards()
    lines = ["📣 <b>KARTA KANALI</b>", "━━━━━━━━━━━━━━━",
             "Botdagi kartalar chiroyli post bo‘lib kanalga tashlanadi: rasm, ma’lumot va kim qo‘shgani.\n"
             "🗑 Karta o‘chirilsa — kanaldan ham o‘chadi · ✏️ tahrirlansa — post ham yangilanadi.\n"]
    b = InlineKeyboardBuilder()
    if not channels:
        lines.append("📭 Hali kanal qo‘shilmagan.")
    for i, ch in enumerate(channels):
        cid = int(ch["id"])
        posted = await S.posted_count(cid)
        running = S.is_backfilling(cid)
        prog = S.progress_of(cid)
        state = f"⏳ yuborilmoqda {prog.get('done', 0)}/{prog.get('total', 0)}" if running else ("✅ hammasi yuborilgan" if posted >= total else f"📤 {posted}/{total} yuborilgan")
        lines.append(f"📢 <b>{esc(ch.get('title') or cid)}</b>\n   {state}\n   🔔 Yangi kartalar: <b>{'YOQILGAN' if ch.get('auto', True) else 'o‘chiq'}</b>")
        b.row(_btn(f"📢 {ch.get('title') or cid}"[:50], owner, "d", i))
    b.row(_btn("➕ Kanal qo‘shish", owner, "add"))
    b.row(_home_btn(owner))
    return "\n".join(lines)[:4000], b.as_markup()


async def _detail_view(owner: int, idx: int):
    channels = await S.get_channels()
    if not (0 <= idx < len(channels)):
        return None
    ch = channels[idx]
    cid = int(ch["id"])
    total, posted = await S.total_cards(), await S.posted_count(cid)
    running = S.is_backfilling(cid)
    prog = S.progress_of(cid)
    lines = [f"📢 <b>{esc(ch.get('title') or cid)}</b>", "━━━━━━━━━━━━━━━",
             f"🆔 <code>{cid}</code>", f"🎴 Botdagi kartalar: <b>{total}</b>", f"📤 Kanalga yuborilgan: <b>{posted}</b>",
             f"🔔 Yangi kartalarni avto yuborish: <b>{'YOQILGAN ✅' if ch.get('auto', True) else 'O‘CHIQ ⏸'}</b>"]
    if running:
        lines.append(f"\n⏳ Yuborilmoqda: <b>{prog.get('done', 0)}</b>/{prog.get('total', 0)} (xato: {prog.get('failed', 0)})\n"
                     f"<i>Telegram chegarasi tufayli ~3 soniyada 1 ta karta.</i>")
    b = InlineKeyboardBuilder()
    if running:
        b.row(_btn("⏹ To‘xtatish", owner, "stop", idx), _btn("🔄 Yangilash", owner, "d", idx))
    else:
        if posted < total:
            b.row(_btn(f"📤 Qolgan {total - posted} ta kartani yuborish", owner, "all", idx))
        b.row(_btn("🔄 Yangilash", owner, "d", idx))
    b.row(_btn("🔔 Avto yuborishni " + ("O‘CHIRISH" if ch.get("auto", True) else "YOQISH"), owner, "auto", idx))
    b.row(_btn("🗑 Kanalni olib tashlash", owner, "rm", idx))
    b.row(_btn("⬅️ Orqaga", owner, "v"))
    return "\n".join(lines), b.as_markup()


def _parse_chat(message: Message):
    fo = getattr(message, "forward_origin", None)
    chat = getattr(fo, "chat", None) if fo is not None else None
    if chat is not None:
        return chat.id
    raw = (message.text or "").strip()
    m = re.search(r"(?:t\.me/|@)([A-Za-z][A-Za-z0-9_]{3,})", raw)
    if m and not raw.lstrip("-").isdigit():
        return "@" + m.group(1)
    if re.fullmatch(r"-?\d{5,}", raw):
        return int(raw)
    return None


@router.callback_query(AdmV2Cb.filter(F.sec == SEC))
async def cb_cardch(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext) -> None:
    if not is_super_admin(callback.from_user):
        await callback.answer("⛔ Bu bo‘lim faqat bosh admin uchun.", show_alert=True)
        return
    await state.clear()
    owner, act, idx = callback.from_user.id, callback_data.act, callback_data.tid

    if act == "v":
        text, kb = await _home_view(owner)
        await edit_or_answer(callback, text, reply_markup=kb)
        return
    if act == "d":
        view = await _detail_view(owner, idx)
        if view is None:
            await callback.answer("Kanal topilmadi.", show_alert=True)
            return
        await edit_or_answer(callback, view[0], reply_markup=view[1])
        return
    if act == "add":
        await state.set_state(AdminV2States.cardch_add)
        await state.update_data(owner_tg_id=owner)
        await edit_or_answer(
            callback,
            "➕ <b>KANAL QO‘SHISH</b>\n\n1️⃣ Botni kanalga <b>admin</b> qiling (xabar yuborish, tahrirlash va o‘chirish huquqi bilan)\n"
            "2️⃣ Kanal <code>@username</code> ni yozing yoki kanaldan biror xabarni shu yerga <b>forward</b> qiling.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[_btn("❌ Bekor qilish", owner, "v")]]),
        )
        return
    channels = await S.get_channels()
    if not (0 <= idx < len(channels)):
        await callback.answer("Kanal topilmadi.", show_alert=True)
        return
    ch = channels[idx]
    cid = int(ch["id"])

    if act in ("all", "yes"):
        started = S.start_backfill(callback.bot, cid)
        ch["backfill"] = "running"
        await S.save_channels(channels)
        await callback.answer("📤 Yuborish boshlandi!" if started else "Allaqachon yuborilmoqda.")
        async with get_session() as session:
            await CommunityService.log_audit(session, owner, "card_channel_backfill", "channel", str(cid))
            await session.commit()
        view = await _detail_view(owner, idx)
        await edit_or_answer(callback, view[0], reply_markup=view[1], answer=False)
        return
    if act == "no":
        await callback.answer("Yaxshi, eski kartalar yuborilmaydi. Yangilari avto yuboriladi.")
        view = await _detail_view(owner, idx)
        await edit_or_answer(callback, view[0], reply_markup=view[1], answer=False)
        return
    if act == "stop":
        S.stop_backfill(cid)
        await callback.answer("⏹ To‘xtatilmoqda…")
        return
    if act == "auto":
        ch["auto"] = not ch.get("auto", True)
        await S.save_channels(channels)
        await callback.answer("🔔 Avto yuborish yoqildi" if ch["auto"] else "⏸ Avto yuborish o‘chirildi")
        view = await _detail_view(owner, idx)
        await edit_or_answer(callback, view[0], reply_markup=view[1], answer=False)
        return
    if act == "rm":
        await edit_or_answer(
            callback,
            f"🗑 <b>{esc(ch.get('title') or cid)}</b> kanalini olib tashlaysizmi?\nKanaldagi eski postlar o‘chmaydi, lekin endi yangilanmaydi.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[_btn("✅ Ha", owner, "rmgo", idx), _btn("❌ Yo‘q", owner, "d", idx)]]),
        )
        return
    if act == "rmgo":
        S.stop_backfill(cid)
        channels.pop(idx)
        await S.save_channels(channels)
        async with get_session() as session:
            await session.execute(delete(CardChannelPost).where(CardChannelPost.chat_id == cid))
            await CommunityService.log_audit(session, owner, "card_channel_remove", "channel", str(cid))
            await session.commit()
        await callback.answer("🗑 Kanal olib tashlandi.")
        text, kb = await _home_view(owner)
        await edit_or_answer(callback, text, reply_markup=kb, answer=False)
        return
    await callback.answer()


@router.message(AdminV2States.cardch_add, NotCommandFilter())
async def fsm_cardch_add(message: Message, state: FSMContext) -> None:
    if not is_super_admin(message.from_user):
        return
    ref = _parse_chat(message)
    if ref is None:
        await message.answer("⚠️ Kanal @username yoki forward qilingan xabar kerak.")
        return
    try:
        chat = await message.bot.get_chat(ref)
        me = await message.bot.get_me()
        member = await message.bot.get_chat_member(chat.id, me.id)
    except Exception as exc:
        await message.answer(f"❌ Kanal topilmadi yoki bot unga qo‘shilmagan.\n<code>{esc(str(exc))[:150]}</code>")
        return
    if chat.type != "channel" and chat.type not in ("supergroup", "group"):
        await message.answer("⚠️ Bu kanal emas.")
        return
    if getattr(member, "status", "") not in ("administrator", "creator"):
        await message.answer("❌ Bot bu kanalda <b>admin emas</b>. Avval botni admin qiling.")
        return
    if chat.type == "channel" and getattr(member, "can_post_messages", True) is False:
        await message.answer("❌ Botda <b>xabar yuborish</b> huquqi yo‘q. Huquqni yoqing.")
        return
    channels = await S.get_channels()
    if any(int(c["id"]) == chat.id for c in channels):
        await message.answer("ℹ️ Bu kanal allaqachon qo‘shilgan.")
        await state.clear()
        return
    channels.append({"id": chat.id, "title": chat.title or str(chat.id), "auto": True, "backfill": "idle",
                     "added_by": message.from_user.id, "added_at": utcnow().isoformat()})
    await S.save_channels(channels)
    async with get_session() as session:
        await CommunityService.log_audit(session, message.from_user.id, "card_channel_add", "channel", str(chat.id), details={"title": chat.title})
        await session.commit()
    await state.clear()
    idx, total, owner = len(channels) - 1, await S.total_cards(), message.from_user.id
    await message.answer(
        f"✅ <b>{esc(chat.title or chat.id)}</b> qo‘shildi!\n🔔 Bundan keyin qo‘shiladigan kartalar avtomatik tashlanadi.\n\n"
        f"📦 Hozirgacha botda <b>{total}</b> ta karta bor.\n<b>Shularning hammasini chiroyli qilib kanalga tashlaymi?</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            _btn(f"✅ Ha, {total} tasini tashla", owner, "yes", idx), _btn("❌ Yo‘q", owner, "no", idx)]]),
    )
