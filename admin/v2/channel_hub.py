"""Admin: KANAL VA JAMOA MARKAZI — shaxsiy kanal/guruhlar, avtomatik e'lonlar, post, viktorina, so'rovnoma, manba statistikasi."""
from __future__ import annotations

import logging
import re
import html as html_stdlib
from datetime import timedelta
from typing import Any, List, Optional

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from admin.filters import IsAdminFilter
from admin.v2.common import _deny_if_no_perm
from database.session import get_session
from models.base import utcnow
from services.card_level_service import CardLevelService
from services.channel_quiz_service import ChannelQuizService, parse_answers
from services.gameplay_service import GameplayService
from services.hub_service import HubService
from utils.callback_data import AdmV2Cb, NavCb
from utils.formatting import esc, fmt_coins
from utils.tg_helpers import NotCommandFilter, edit_or_answer

logger = logging.getLogger(__name__)
router = Router(name="admin_v2_channel_hub")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())

SEC = "chub"
PERM = "channels"


class HubStates(StatesGroup):
    add_chat = State()
    post_content = State()
    post_buttons = State()
    quiz_reward = State()
    quiz_collect_question = State()
    quiz_collect_answers = State()
    quiz_edit_text = State()
    quiz_edit_answers = State()
    poll_question = State()
    poll_options = State()
    poll_hours = State()
    src_tag = State()


def _cb(o: int, act: str, **kw) -> str:
    return AdmV2Cb(owner_id=o, sec=SEC, act=act, **kw).pack()


def _cancel_kb(o: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Bekor qilish", callback_data=_cb(o, "v"))]])


def _back_row(b: InlineKeyboardBuilder, o: int, to: str = "v") -> None:
    b.row(
        InlineKeyboardButton(text="⬅️ Orqaga", callback_data=_cb(o, to)),
        InlineKeyboardButton(text="🏠 Bosh menu", callback_data=NavCb(owner_id=o, target="home").pack()),
    )


# ====================================================================== bosh menyu
@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act == "v")))
async def cb_hub_home(callback: CallbackQuery, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, PERM):
        return
    await state.clear()
    o = callback.from_user.id
    async with get_session() as session:
        cfg = await HubService.get_config(session)
    b = InlineKeyboardBuilder()
    b.row(
        InlineKeyboardButton(text=f"📢 Kanallar ({len(cfg['channels'])})", callback_data=_cb(o, "list", ext="channels")),
        InlineKeyboardButton(text=f"👥 Guruhlar ({len(cfg['groups'])})", callback_data=_cb(o, "list", ext="groups")),
    )
    b.row(
        InlineKeyboardButton(text="✍️ Post yuborish", callback_data=_cb(o, "post")),
        InlineKeyboardButton(text="🧠 Kanal viktorinasi", callback_data=_cb(o, "quiz")),
    )
    b.row(
        InlineKeyboardButton(text="🗳 So‘rovnoma", callback_data=_cb(o, "poll")),
        InlineKeyboardButton(text="📈 Manba statistikasi", callback_data=_cb(o, "src")),
    )
    b.row(
        InlineKeyboardButton(text="⚙️ E’lon va bonus sozlamalari", callback_data=_cb(o, "set")),
        InlineKeyboardButton(text="🎴 Rasmiy guruh kartalari", callback_data=_cb(o, "rk")),
    )
    b.row(
        InlineKeyboardButton(text="📅 Kunlik topni hozir yuborish", callback_data=_cb(o, "top_now")),
        InlineKeyboardButton(text="🏆 Turnirni hozir hisoblash", callback_data=_cb(o, "tour_now")),
    )
    b.row(
        InlineKeyboardButton(text="⬅️ Orqaga", callback_data=AdmV2Cb(owner_id=o, sec="hub", act="v", ext="community_manager").pack()),
        InlineKeyboardButton(text="🏠 Bosh menu", callback_data=NavCb(owner_id=o, target="home").pack()),
    )
    await edit_or_answer(
        callback,
        "📢 <b>KANAL VA JAMOA MARKAZI</b>\n━━━━━━━━━━━━━━━\n"
        f"Shaxsiy kanallar: <b>{len(cfg['channels'])}</b> · rasmiy guruhlar: <b>{len(cfg['groups'])}</b>\n\n"
        "• Event va auksion — kanalga avtomatik e’lon\n"
        "• Kun oxirida top-10 foydalanuvchi va top-10 guruh\n"
        "• Kanal a’zolariga passiv daromad bonusi (faqat a’zo bo‘lgan vaqt uchun)\n"
        "• Rasmiy guruhda kunlik bonus ustamasi va alohida rank kartalari\n"
        "• Post, viktorina, so‘rovnoma, haftalik jang turniri, manba statistikasi",
        reply_markup=b.as_markup(),
    )


# ====================================================================== kanal / guruh ro'yxati
@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act.in_({"list", "rm"}))))
async def cb_hub_list(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, PERM):
        return
    await state.clear()
    o = callback.from_user.id
    kind = callback_data.ext if callback_data.ext in ("channels", "groups") else "channels"
    async with get_session() as session:
        if callback_data.act == "rm" and callback_data.tid is not None:
            cfg0 = await HubService.get_config(session)
            ids = HubService.chat_ids(cfg0, kind)
            if 0 <= callback_data.tid < len(ids):
                await HubService.remove_chat(session, kind, ids[callback_data.tid])
                await session.commit()
        cfg = await HubService.get_config(session)
    label = "KANALLAR" if kind == "channels" else "RASMIY GURUHLAR"
    lines = [f"{'📢' if kind == 'channels' else '👥'} <b>{label}</b>\n━━━━━━━━━━━━━━━"]
    b = InlineKeyboardBuilder()
    for i, c in enumerate(cfg[kind]):
        uname = f"@{c['username']}" if c.get("username") else f"<code>{c['id']}</code>"
        lines.append(f"{i + 1}. <b>{esc(c['title'])}</b> · {uname}")
        b.row(InlineKeyboardButton(text=f"🗑 {c['title'][:30]}", callback_data=_cb(o, "rm", ext=kind, tid=i)))
    if not cfg[kind]:
        lines.append("📭 Hozircha qo‘shilmagan.")
    lines.append(
        "\n<i>Istagancha qo‘shish mumkin. Kanalda bot <b>admin</b> bo‘lishi shart (xabar yuborish huquqi bilan). "
        "Guruhda bot a’zo bo‘lishi kifoya.</i>"
    )
    b.row(InlineKeyboardButton(text="➕ Qo‘shish", callback_data=_cb(o, "add", ext=kind)))
    _back_row(b, o)
    await edit_or_answer(callback, "\n".join(lines), reply_markup=b.as_markup())


@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act == "add")))
async def cb_hub_add(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, PERM):
        return
    kind = callback_data.ext if callback_data.ext in ("channels", "groups") else "channels"
    await state.set_state(HubStates.add_chat)
    await state.update_data(kind=kind, owner_tg_id=callback.from_user.id)
    await edit_or_answer(
        callback,
        f"➕ <b>{'KANAL' if kind == 'channels' else 'GURUH'} QO‘SHISH</b>\n\n"
        "1️⃣ Botni " + ("kanalga <b>admin</b> qiling (xabar yuborish huquqi bilan)" if kind == "channels" else "guruhga qo‘shing") + "\n"
        "2️⃣ Shu yerga <b>@username</b> yoki <b>chat ID</b> (<code>-100...</code>) yozing.\n<i>Bekor: /cancel</i>",
        reply_markup=_cancel_kb(callback.from_user.id),
    )


@router.message(HubStates.add_chat, NotCommandFilter())
async def fsm_hub_add(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return
    kind = data.get("kind", "channels")
    async with get_session() as session:
        ok, info = await HubService.add_chat(session, message.bot, kind, message.text or "")
        if ok:
            await session.commit()
    if not ok:
        await message.answer(f"❌ {esc(info)}\nQayta yozing yoki /cancel.", reply_markup=_cancel_kb(message.from_user.id))
        return
    await state.clear()
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="📋 Ro‘yxat", callback_data=_cb(message.from_user.id, "list", ext=kind)))
    await message.answer(f"✅ <b>{esc(info)}</b> qo‘shildi!", reply_markup=b.as_markup())


# ====================================================================== sozlamalar
TOGGLES = {
    "announce_events": "🎁 Event e’lonlari kanalga",
    "announce_auctions": "🔨 Auksion e’lonlari kanalga",
    "daily_top": "🏆 Kunlik top (kun oxirida)",
    "sub_bonus_enabled": "📢 Kanal a’zolari bonusi",
    "event_scope_default": "🔒 Yangi eventlar faqat rasmiy guruh a’zolariga",
    "auction_scope_default": "🔒 Yangi auksionlar faqat rasmiy guruh a’zolariga",
    "tournament_enabled": "⚔️ Haftalik jang turniri",
}
CYCLES = {
    "daily_top_time": ("🕘 Kunlik top vaqti", ("21:00", "22:00", "23:00", "23:30", "23:55"), lambda v: f"{v} (Toshkent)"),
    "sub_bonus_pct": ("📈 Kanal a’zosi passiv bonusi", (5, 10, 15, 20), lambda v: f"+{v}%"),
    "group_daily_bonus_pct": ("🎁 Rasmiy guruh kunlik bonus ustamasi", (10, 20, 30, 50), lambda v: f"+{v}%"),
    "quiz_reward": ("🧠 Kanal viktorinasi mukofoti", (100, 300, 500, 1000), lambda v: f"{v} 🪙"),
}
PRIZE_PRESETS = ([500, 250, 100], [1000, 500, 250], [2000, 1000, 500])


@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act.in_({"set", "tog", "cyc", "prize"}))))
async def cb_hub_settings(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, PERM):
        return
    await state.clear()
    o = callback.from_user.id
    act, ext = callback_data.act, callback_data.ext
    async with get_session() as session:
        cfg = await HubService.get_config(session)
        changed = False
        if act == "tog" and ext in TOGGLES:
            cfg[ext] = not bool(cfg[ext])
            changed = True
        elif act == "cyc" and ext in CYCLES:
            opts = CYCLES[ext][1]
            cur = cfg[ext]
            cfg[ext] = opts[((opts.index(cur) if cur in opts else -1) + 1) % len(opts)]
            changed = True
        elif act == "prize":
            cur = list(cfg["tournament_prizes"])
            idx = PRIZE_PRESETS.index(cur) if cur in PRIZE_PRESETS else -1
            cfg["tournament_prizes"] = list(PRIZE_PRESETS[(idx + 1) % len(PRIZE_PRESETS)])
            changed = True
        if changed:
            await HubService.save_config(session, cfg)
            await session.commit()
    b = InlineKeyboardBuilder()
    lines = ["⚙️ <b>E’LON VA BONUS SOZLAMALARI</b>\n━━━━━━━━━━━━━━━"]
    for key, label in TOGGLES.items():
        on = bool(cfg[key])
        lines.append(f"{'🟢' if on else '🔴'} {label}")
        b.row(InlineKeyboardButton(text=f"{'🟢' if on else '🔴'} {label}"[:60], callback_data=_cb(o, "tog", ext=key)))
    lines.append("")
    for key, (label, _opts, fmt) in CYCLES.items():
        lines.append(f"{label}: <b>{fmt(cfg[key])}</b>")
        b.row(InlineKeyboardButton(text=f"{label}: {fmt(cfg[key])}"[:60], callback_data=_cb(o, "cyc", ext=key)))
    prizes = " / ".join(fmt_coins(x) for x in cfg["tournament_prizes"])
    lines.append(f"🏅 Turnir sovrinlari (1/2/3-o‘rin): <b>{prizes}</b> 🪙")
    b.row(InlineKeyboardButton(text=f"🏅 Turnir sovrinlari: {prizes}"[:60], callback_data=_cb(o, "prize")))
    lines.append(
        "\n<i>Obuna bonusi faqat kanalda <b>hozir a’zo</b> bo‘lgan vaqt uchun hisoblanadi: chiqib ketsa to‘xtaydi, "
        "qayta kirsa yangidan boshlanadi.</i>"
    )
    _back_row(b, o)
    await edit_or_answer(callback, "\n".join(lines), reply_markup=b.as_markup())


# ====================================================================== rasmiy guruh: rank kartalari
MULT_OPTS = (None, 0.0, 0.05, 0.15, 0.5, 1.0)


def _mult_label(v: Optional[float]) -> str:
    return "umumiy sozlama" if v is None else ("🚫 tushmaydi" if v == 0 else f"{round(v * 100)}%")


@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act.in_({"rk", "rk_cyc"}))))
async def cb_hub_ranks(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, PERM):
        return
    await state.clear()
    o = callback.from_user.id
    async with get_session() as session:
        cfg = await HubService.get_config(session)
        ranks = await GameplayService.get_rank_definitions(session)
        global_m = await CardLevelService.get_drop_mults(session)
        if callback_data.act == "rk_cyc":
            key = str(callback_data.tid)
            cur = cfg["official_rank_mults"].get(key)
            cur = None if cur is None else float(cur)
            idx = MULT_OPTS.index(cur) if cur in MULT_OPTS else -1
            nxt = MULT_OPTS[(idx + 1) % len(MULT_OPTS)]
            if nxt is None:
                cfg["official_rank_mults"].pop(key, None)
            else:
                cfg["official_rank_mults"][key] = nxt
            await HubService.save_config(session, cfg)
            await session.commit()
    b = InlineKeyboardBuilder()
    lines = [
        "🎴 <b>RASMIY GURUH — QAYSI RANK TUSHADI</b>\n━━━━━━━━━━━━━━━",
        "Faqat <b>rasmiy guruhlar</b> uchun alohida rank ehtimollari. Boshqa guruhlarda umumiy sozlama ishlaydi.",
        "Masalan Mythic/Divine ni umumiy sozlamada o‘chirib, bu yerda yoqing — ular faqat sizning guruhingizda tushadi.\n",
    ]
    for r in ranks:
        order = int(r.get("order", 0))
        own = cfg["official_rank_mults"].get(str(order))
        g = CardLevelService.mult_for(global_m, order)
        lines.append(f"{r.get('emoji', '⭐')} {esc(r['name'])}: rasmiy <b>{_mult_label(None if own is None else float(own))}</b> · umumiy {round(g * 100)}%")
        b.row(
            InlineKeyboardButton(
                text=f"{r.get('emoji', '⭐')} {r['name']}: {_mult_label(None if own is None else float(own))}"[:60],
                callback_data=_cb(o, "rk_cyc", tid=order),
            )
        )
    _back_row(b, o)
    await edit_or_answer(callback, "\n".join(lines)[:4000], reply_markup=b.as_markup())


# ====================================================================== zudlik bilan yuborish
@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act.in_({"top_now", "tour_now"}))))
async def cb_hub_force(callback: CallbackQuery, callback_data: AdmV2Cb, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, PERM):
        return
    if callback_data.act == "top_now":
        ok = await HubService.run_daily_top(force=True)
        await callback.answer("📅 Kunlik top kanalga yuborildi." if ok else "Kanal qo‘shilmagan yoki yuborilmadi.", show_alert=True)
    else:
        ok = await HubService.run_tournament(force=True)
        await callback.answer(
            "🏆 Turnir natijasi yuborildi (sovrinlar berildi)."
            if ok
            else "Yuborilmadi: bu haftaning sovrinlari allaqachon berilgan yoki tizim tayyor emas.",
            show_alert=True,
        )


# ====================================================================== manba statistikasi
@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act == "src")))
async def cb_hub_sources(callback: CallbackQuery, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, PERM):
        return
    await state.clear()
    o = callback.from_user.id
    async with get_session() as session:
        rows = await HubService.source_stats(session)
    total = sum(n for _t, n, _w in rows)
    lines = ["📈 <b>MANBA STATISTIKASI</b>\n━━━━━━━━━━━━━━━", f"Havola orqali kelgan foydalanuvchilar: <b>{total}</b>\n"]
    for tag, n, week in rows[:20]:
        lines.append(f"• <code>{esc(tag)}</code> — <b>{n}</b> (7 kun: {week}) {HubService._bar(n, max(1, rows[0][1]), 8)}")
    if not rows:
        lines.append("📭 Hali ma’lumot yo‘q. Havola yarating va kanal/reklamada ishlating.")
    lines.append("\n<i>Kanal postlaridagi tugmalar avtomatik <code>ch_event</code>, <code>ch_auction</code>, <code>ch_daily_top</code> manbalari bilan hisoblanadi.</i>")
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="🔗 Yangi havola yaratish", callback_data=_cb(o, "src_new")))
    _back_row(b, o)
    await edit_or_answer(callback, "\n".join(lines)[:4000], reply_markup=b.as_markup())


@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act == "src_new")))
async def cb_hub_src_new(callback: CallbackQuery, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, PERM):
        return
    await state.set_state(HubStates.src_tag)
    await state.update_data(owner_tg_id=callback.from_user.id)
    await edit_or_answer(
        callback,
        "🔗 <b>MANBA HAVOLASI</b>\n\nManba nomini yozing (lotin harf, raqam, _): masalan <code>reklama1</code>, <code>kanal_post</code>.\n<i>Bekor: /cancel</i>",
        reply_markup=_cancel_kb(callback.from_user.id),
    )


@router.message(HubStates.src_tag, NotCommandFilter())
async def fsm_hub_src(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return
    tag = re.sub(r"[^a-zA-Z0-9_]", "", (message.text or ""))[:30]
    if not tag:
        await message.answer("⚠️ Faqat lotin harf, raqam va _ ishlating.")
        return
    await state.clear()
    link = await HubService.link(f"src_{tag}")
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="📈 Statistika", callback_data=_cb(message.from_user.id, "src")))
    await message.answer(f"✅ Havola tayyor:\n<code>{link}</code>\n\nUni kanal, guruh yoki reklamada ishlating — kelganlar «<code>{tag}</code>» manbasida hisoblanadi.", reply_markup=b.as_markup())


# ====================================================================== post yuborish (maviy xabar kabi)
def _parse_buttons(text: str) -> Optional[List[List[InlineKeyboardButton]]]:
    rows: List[List[InlineKeyboardButton]] = []
    for line in (text or "").splitlines():
        row = []
        for part in line.split(";"):
            m = re.match(r"^\s*(.+?)\s*[-|]\s*(https?://\S+|t\.me/\S+)\s*$", part)
            if m:
                url = m.group(2) if m.group(2).startswith("http") else f"https://{m.group(2)}"
                row.append(InlineKeyboardButton(text=m.group(1)[:40], url=url))
        if row:
            rows.append(row)
    return rows or None


def _post_confirm_kb(o: int, channels: list) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text=f"✅ Hamma kanalga yuborish ({len(channels)})", callback_data=_cb(o, "post_send", tid=-1)))
    for i, c in enumerate(channels[:10]):
        b.row(InlineKeyboardButton(text=f"📢 Faqat: {c['title'][:28]}", callback_data=_cb(o, "post_send", tid=i)))
    b.row(InlineKeyboardButton(text="❌ Bekor qilish", callback_data=_cb(o, "v")))
    return b.as_markup()


@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act == "post")))
async def cb_hub_post(callback: CallbackQuery, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, PERM):
        return
    async with get_session() as session:
        cfg = await HubService.get_config(session)
    if not cfg["channels"]:
        await callback.answer("Avval kanal qo‘shing.", show_alert=True)
        return
    await state.set_state(HubStates.post_content)
    await state.update_data(owner_tg_id=callback.from_user.id)
    await edit_or_answer(
        callback,
        "✍️ <b>KANALGA POST</b>\n\nPostni shu yerga yuboring: <b>matn</b> yoki <b>rasm + izoh</b>. "
        "Formatlash (qalin, kursiv, havola) saqlanadi.\nKeyingi qadamda tugmalar qo‘shasiz.\n<i>Bekor: /cancel</i>",
        reply_markup=_cancel_kb(callback.from_user.id),
    )


@router.message(HubStates.post_content, NotCommandFilter())
async def fsm_hub_post_content(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return
    photo = message.photo[-1].file_id if message.photo else None
    text = message.html_text if (message.text or message.caption) else ""
    if not text and not photo:
        await message.answer("⚠️ Matn yoki rasm yuboring.")
        return
    await state.update_data(post_text=text, post_photo=photo)
    await state.set_state(HubStates.post_buttons)
    await message.answer(
        "🔘 <b>Tugmalar</b> (ixtiyoriy). Har qator — bitta tugma qatori:\n"
        "<code>Botga o‘tish - https://t.me/bot_username</code>\n"
        "Bir qatorda ikkita tugma: <code>Birinchi - url ; Ikkinchi - url</code>\n\n"
        "Tugma kerak bo‘lmasa <b>-</b> yozing.",
        reply_markup=_cancel_kb(message.from_user.id),
    )


@router.message(HubStates.post_buttons, NotCommandFilter())
async def fsm_hub_post_buttons(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return
    raw = (message.text or "").strip()
    rows = None if raw == "-" else _parse_buttons(raw)
    if raw != "-" and rows is None:
        await message.answer("⚠️ Tugma formati noto‘g‘ri. Masalan: <code>Botga o‘tish - https://t.me/bot</code> yoki <b>-</b>.")
        return
    kb_rows = [[b.model_dump() for b in row] for row in rows] if rows else []
    await state.update_data(post_rows=kb_rows)
    markup = InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
    async with get_session() as session:
        cfg = await HubService.get_config(session)
    await message.answer("👁 <b>Ko‘rinishi (preview):</b>")
    await HubService.send_to_chat(message.bot, message.chat.id, data["post_text"], data.get("post_photo"), markup)
    await message.answer("Qayerga yuboramiz?", reply_markup=_post_confirm_kb(message.from_user.id, cfg["channels"]))


@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act == "post_send")))
async def cb_hub_post_send(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, PERM):
        return
    data = await state.get_data()
    if "post_text" not in data and not data.get("post_photo"):
        await callback.answer("Sessiya tugagan. Qaytadan boshlang.", show_alert=True)
        return
    rows = [[InlineKeyboardButton(**btn) for btn in row] for row in data.get("post_rows", [])]
    markup = InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
    async with get_session() as session:
        cfg = await HubService.get_config(session)
    only = None
    if callback_data.tid is not None and callback_data.tid >= 0 and callback_data.tid < len(cfg["channels"]):
        only = int(cfg["channels"][callback_data.tid]["id"])
    sent = await HubService.post_to_channels(data.get("post_text", ""), data.get("post_photo"), markup, only_chat=only)
    await state.clear()
    await callback.answer(f"✅ Yuborildi: {len(sent)} ta kanalga" if sent else "❌ Yuborilmadi (bot kanalda admin ekanini tekshiring).", show_alert=True)
    b = InlineKeyboardBuilder()
    _back_row(b, callback.from_user.id)
    await edit_or_answer(callback, f"✅ Post yuborildi: <b>{len(sent)}</b> ta kanal.", reply_markup=b.as_markup())


# ====================================================================== kanal viktorinasi
def _quiz_review_text(questions: list) -> str:
    lines = ["🧠 <b>KANAL VIKTORINASI — TASDIQLASH</b>", "━━━━━━━━━━━━━━━"]
    for idx, question in enumerate(questions, 1):
        raw = str(question.get("text") or "")
        plain = html_stdlib.unescape(re.sub(r"<[^>]+>", "", raw)).replace("\n", " ").strip()
        lines.append(f"\n<b>{idx}. {esc(plain[:160])}</b>")
        lines.append(f"   Javoblar: <code>{esc(', '.join(question.get('answers', []))[:250])}</code>")
    return "\n".join(lines)


async def _show_quiz_review(target, state: FSMContext, owner_id: int) -> None:
    data = await state.get_data()
    questions = list(data.get("quiz_questions") or [])
    if not questions:
        await edit_or_answer(target, "⚠️ Kamida bitta savol kerak.", reply_markup=_cancel_kb(owner_id))
        return
    b = InlineKeyboardBuilder()
    for idx in range(len(questions)):
        b.add(
            InlineKeyboardButton(
                text=f"✏️ {idx + 1}",
                callback_data=_cb(owner_id, "quiz_edit", tid=idx),
            )
        )
    b.adjust(5)
    b.row(
        InlineKeyboardButton(text="➕ Savol qo‘shish", callback_data=_cb(owner_id, "quiz_add")),
        InlineKeyboardButton(text="✅ Tasdiqlash va boshlash", callback_data=_cb(owner_id, "quiz_confirm")),
    )
    b.row(InlineKeyboardButton(text="❌ Bekor qilish", callback_data=_cb(owner_id, "v")))
    await edit_or_answer(target, _quiz_review_text(questions), reply_markup=b.as_markup())


async def _show_quiz_question_actions(target, state: FSMContext, owner_id: int) -> None:
    data = await state.get_data()
    questions = list(data.get("quiz_questions") or [])
    b = InlineKeyboardBuilder()
    if len(questions) < 20:
        b.row(InlineKeyboardButton(text="➕ Savol qo‘shish", callback_data=_cb(owner_id, "quiz_add")))
    b.row(InlineKeyboardButton(text="✅ Tugatish", callback_data=_cb(owner_id, "quiz_finish")))
    b.row(InlineKeyboardButton(text="❌ Bekor qilish", callback_data=_cb(owner_id, "v")))
    await edit_or_answer(
        target,
        f"✅ Savol #{len(questions)} saqlandi!\n"
        f"{'Maksimum 20 savol.' if len(questions) >= 20 else 'Yana savol qo‘shasizmi?'}",
        reply_markup=b.as_markup(),
    )


@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act.in_({"quiz", "quiz_manual", "quiz_auto"}))))
async def cb_hub_quiz(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, PERM):
        return
    async with get_session() as session:
        cfg = await HubService.get_config(session)
    if not cfg["channels"]:
        await callback.answer("Avval kanal qo‘shing.", show_alert=True)
        return
    running = await ChannelQuizService.get_running()
    if running is not None:
        b = InlineKeyboardBuilder()
        b.row(InlineKeyboardButton(text="⛔ To‘xtatish", callback_data=_cb(callback.from_user.id, "quiz_stop")))
        b.row(InlineKeyboardButton(text="⬅️ Orqaga", callback_data=_cb(callback.from_user.id, "v")))
        await edit_or_answer(
            callback,
            "⛔ <b>Boshqa viktorina hali running holatida.</b>\nYangi viktorina boshlash uchun avval uni to‘xtating.",
            reply_markup=b.as_markup(),
        )
        return
    comments_ready, reason = await HubService.quiz_comments_ready(callback.bot, cfg["channels"])
    if not comments_ready:
        await callback.answer(f"💬 {reason}"[:190], show_alert=True)
        return
    if callback_data.act == "quiz":
        o = callback.from_user.id
        b = InlineKeyboardBuilder()
        b.row(InlineKeyboardButton(text="🎴 Avto: «Rasmdagi personaj kim?»", callback_data=_cb(o, "quiz_auto")))
        b.row(InlineKeyboardButton(text="✍️ Qo‘lda savollar yozish", callback_data=_cb(o, "quiz_manual")))
        b.row(InlineKeyboardButton(text="⬅️ Orqaga", callback_data=_cb(o, "v")))
        await edit_or_answer(
            callback,
            "🧠 <b>KANAL VIKTORINASI</b>\n━━━━━━━━━━━━━━━\n"
            "🎴 <b>Avto rejim</b> — bot katalogdan tasodifiy kartalarni tanlab, rasm bilan savol yaratadi. "
            "Hech narsa yozish shart emas, savollar har safar yangi.\n\n"
            "✍️ <b>Qo‘lda</b> — savol va javoblarni o‘zingiz yozasiz.\n\n"
            "✨ Ikkalasida ham: <b>eng birinchi</b> yozgan yutadi (adolatli tartib), yarim vaqtda <b>maslahat</b>, "
            "ketma-ket yutganga <b>🔥 bonus</b>, oxirida reyting.",
            reply_markup=b.as_markup(),
        )
        return
    auto = callback_data.act == "quiz_auto"
    await state.set_state(HubStates.quiz_reward)
    await state.update_data(owner_tg_id=callback.from_user.id, quiz_questions=[], quiz_reward=0, quiz_auto=auto)
    await edit_or_answer(
        callback,
        "🧠 <b>KANAL VIKTORINASI</b>\n\n"
        "Har bir to‘g‘ri javob uchun necha coin berilsin?\n"
        "<i>Musbat butun son, 1..10_000_000.</i>\n<i>Bekor: /cancel</i>",
        reply_markup=_cancel_kb(callback.from_user.id),
    )


@router.message(HubStates.quiz_reward, NotCommandFilter())
async def fsm_hub_quiz_reward(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return
    raw = (message.text or "").strip().replace(",", "").replace(" ", "")
    if not raw.isdigit() or not (1 <= int(raw) <= 10_000_000):
        await message.answer("⚠️ Musbat butun son kiriting: 1..10_000_000.")
        return
    await state.update_data(quiz_reward=int(raw))
    if data.get("quiz_auto"):
        await state.set_state(None)
        o = message.from_user.id
        b = InlineKeyboardBuilder()
        b.row(*[InlineKeyboardButton(text=f"{n} ta", callback_data=_cb(o, "quiz_acnt", tid=n)) for n in (3, 5, 10, 15)])
        b.row(InlineKeyboardButton(text="❌ Bekor qilish", callback_data=_cb(o, "v")))
        await message.answer("🎴 <b>Nechta savol bo‘lsin?</b>", reply_markup=b.as_markup())
        return
    await state.set_state(HubStates.quiz_collect_question)
    await message.answer(
        "❓ <b>Savolni yozing</b> (matn yoki rasm + caption):",
        reply_markup=_cancel_kb(message.from_user.id),
    )


@router.message(HubStates.quiz_collect_question, NotCommandFilter())
async def fsm_hub_quiz_question(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return
    photo = message.photo[-1].file_id if message.photo else None
    text = message.html_text if (message.text or message.caption) else ""
    if not text:
        await message.answer("⚠️ Savol matnini yozing.")
        return
    await state.update_data(quiz_current_text=text, quiz_current_photo=photo)
    await state.set_state(HubStates.quiz_collect_answers)
    await message.answer(
        "🔤 <b>To‘g‘ri javob(lar)ni yozing.</b>\n"
        "Vergul, nuqta-vergul yoki yangi qator bilan ajrating:\n"
        "<code>Naruto, Naruto Uzumaki</code>",
        reply_markup=_cancel_kb(message.from_user.id),
    )


@router.message(HubStates.quiz_collect_answers, NotCommandFilter())
async def fsm_hub_quiz_answers(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return
    answers = parse_answers(message.text or "")
    if not answers:
        await message.answer("⚠️ Kamida bitta javob yozing.")
        return
    questions = list(data.get("quiz_questions") or [])
    questions.append(
        {
            "text": data.get("quiz_current_text", ""),
            "photo": data.get("quiz_current_photo"),
            "answers": answers,
        }
    )
    await state.update_data(quiz_questions=questions)
    await state.set_state(None)
    await _show_quiz_question_actions(message, state, message.from_user.id)


@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act == "quiz_acnt")))
async def cb_hub_quiz_auto_count(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, PERM):
        return
    owner_id = callback.from_user.id
    data = await state.get_data()
    if data.get("owner_tg_id") != owner_id or not data.get("quiz_reward"):
        await callback.answer("Sessiya tugagan. Qaytadan boshlang.", show_alert=True)
        return
    count = max(1, min(int(callback_data.tid or 5), 20))
    questions = await ChannelQuizService.build_card_questions(count)
    if len(questions) < 1:
        await callback.answer("Rasmli kartalar topilmadi. Avval katalogga rasmli kartalar qo‘shing.", show_alert=True)
        return
    await state.update_data(quiz_questions=questions)
    await callback.answer(f"✅ {len(questions)} ta savol tayyor!")
    await _show_quiz_review(callback, state, owner_id)


@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act.in_({"quiz_add", "quiz_finish", "quiz_confirm"}))))
async def cb_hub_quiz_flow(
    callback: CallbackQuery,
    callback_data: AdmV2Cb,
    state: FSMContext,
    admin_perms: set | None = None,
) -> None:
    if await _deny_if_no_perm(callback, admin_perms, PERM):
        return
    owner_id = callback.from_user.id
    data = await state.get_data()
    if data.get("owner_tg_id") != owner_id:
        return
    if callback_data.act == "quiz_add":
        questions = list(data.get("quiz_questions") or [])
        if len(questions) >= 20:
            await callback.answer("Maksimum 20 savol.", show_alert=True)
            return
        await state.set_state(HubStates.quiz_collect_question)
        await edit_or_answer(callback, "❓ <b>Yangi savolni yozing</b> (matn yoki rasm + caption):", reply_markup=_cancel_kb(owner_id))
        return
    if callback_data.act == "quiz_finish":
        await _show_quiz_review(callback, state, owner_id)
        return
    questions = list(data.get("quiz_questions") or [])
    if not questions:
        await callback.answer("Kamida bitta savol kerak.", show_alert=True)
        return
    session = await ChannelQuizService.start(owner_id, int(data.get("quiz_reward", 0)), questions)
    await state.clear()
    if session is not None:
        try:
            from services.community_service import CommunityService

            async with get_session() as _s:
                await CommunityService.log_audit(_s, owner_id, "channel_quiz_start", "quiz", str(session["id"]),
                                                 details={"questions": len(questions), "reward": int(session["reward"])})
                await _s.commit()
        except Exception:
            logger.exception("channel_quiz_start audit yozilmadi")
    if session is None:
        await callback.answer("Boshqa viktorina running holatida.", show_alert=True)
        return
    await callback.answer("✅ Viktorina boshlandi!", show_alert=True)
    await edit_or_answer(callback, "✅ <b>Viktorina boshlandi!</b>", reply_markup=_cancel_kb(owner_id))


@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act == "quiz_stop")))
async def cb_hub_quiz_stop(
    callback: CallbackQuery,
    state: FSMContext,
    admin_perms: set | None = None,
) -> None:
    if await _deny_if_no_perm(callback, admin_perms, PERM):
        return
    stopped = await ChannelQuizService.stop()
    await state.clear()
    await callback.answer("Viktorina to‘xtatildi." if stopped else "Running viktorina topilmadi.", show_alert=True)


@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act == "quiz_edit")))
async def cb_hub_quiz_edit(
    callback: CallbackQuery,
    callback_data: AdmV2Cb,
    state: FSMContext,
    admin_perms: set | None = None,
) -> None:
    if await _deny_if_no_perm(callback, admin_perms, PERM):
        return
    owner_id = callback.from_user.id
    data = await state.get_data()
    idx = int(callback_data.tid)
    questions = list(data.get("quiz_questions") or [])
    if not (0 <= idx < len(questions)):
        await callback.answer("Savol topilmadi.", show_alert=True)
        return
    await state.update_data(quiz_edit_idx=idx)
    b = InlineKeyboardBuilder()
    b.row(
        InlineKeyboardButton(text="✏️ Savol matni", callback_data=_cb(owner_id, "quiz_edit_text")),
        InlineKeyboardButton(text="🔤 Javoblar", callback_data=_cb(owner_id, "quiz_edit_answers")),
    )
    b.row(
        InlineKeyboardButton(text="🗑 O‘chirish", callback_data=_cb(owner_id, "quiz_edit_delete")),
        InlineKeyboardButton(text="⬅️ Orqaga", callback_data=_cb(owner_id, "quiz_edit_back")),
    )
    await edit_or_answer(callback, f"✏️ <b>{idx + 1}-savolni tahrirlash</b>", reply_markup=b.as_markup())


@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act.in_({"quiz_edit_text", "quiz_edit_answers"}))))
async def cb_hub_quiz_edit_field(
    callback: CallbackQuery,
    callback_data: AdmV2Cb,
    state: FSMContext,
    admin_perms: set | None = None,
) -> None:
    if await _deny_if_no_perm(callback, admin_perms, PERM):
        return
    owner_id = callback.from_user.id
    data = await state.get_data()
    if data.get("owner_tg_id") != owner_id:
        return
    if callback_data.act == "quiz_edit_text":
        await state.set_state(HubStates.quiz_edit_text)
        await edit_or_answer(callback, "✏️ <b>Yangi savol matnini</b> yozing:", reply_markup=_cancel_kb(owner_id))
    else:
        await state.set_state(HubStates.quiz_edit_answers)
        await edit_or_answer(callback, "🔤 <b>Yangi javoblarni</b> yozing:", reply_markup=_cancel_kb(owner_id))


@router.message(HubStates.quiz_edit_text, NotCommandFilter())
async def fsm_hub_quiz_edit_text(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return
    text = message.html_text if (message.text or message.caption) else ""
    if not text:
        await message.answer("⚠️ Savol matnini yozing.")
        return
    idx = int(data.get("quiz_edit_idx", 0))
    questions = list(data.get("quiz_questions") or [])
    if 0 <= idx < len(questions):
        questions[idx]["text"] = text
        questions[idx]["photo"] = message.photo[-1].file_id if message.photo else None
        await state.update_data(quiz_questions=questions)
    await state.set_state(None)
    await _show_quiz_review(message, state, message.from_user.id)


@router.message(HubStates.quiz_edit_answers, NotCommandFilter())
async def fsm_hub_quiz_edit_answers(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return
    answers = parse_answers(message.text or "")
    if not answers:
        await message.answer("⚠️ Kamida bitta javob yozing.")
        return
    idx = int(data.get("quiz_edit_idx", 0))
    questions = list(data.get("quiz_questions") or [])
    if 0 <= idx < len(questions):
        questions[idx]["answers"] = answers
        await state.update_data(quiz_questions=questions)
    await state.set_state(None)
    await _show_quiz_review(message, state, message.from_user.id)


@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act.in_({"quiz_edit_delete", "quiz_edit_back"}))))
async def cb_hub_quiz_edit_action(
    callback: CallbackQuery,
    callback_data: AdmV2Cb,
    state: FSMContext,
    admin_perms: set | None = None,
) -> None:
    if await _deny_if_no_perm(callback, admin_perms, PERM):
        return
    owner_id = callback.from_user.id
    data = await state.get_data()
    if callback_data.act == "quiz_edit_back":
        await _show_quiz_review(callback, state, owner_id)
        return
    idx = int(data.get("quiz_edit_idx", -1))
    questions = list(data.get("quiz_questions") or [])
    if len(questions) <= 1:
        await callback.answer("Kamida bitta savol bo‘lishi kerak.", show_alert=True)
        return
    if 0 <= idx < len(questions):
        questions.pop(idx)
        await state.update_data(quiz_questions=questions)
    await _show_quiz_review(callback, state, owner_id)


# ====================================================================== so'rovnoma
@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act == "poll")))
async def cb_hub_poll(callback: CallbackQuery, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, PERM):
        return
    async with get_session() as session:
        cfg = await HubService.get_config(session)
    if not cfg["channels"]:
        await callback.answer("Avval kanal qo‘shing.", show_alert=True)
        return
    await state.set_state(HubStates.poll_question)
    await state.update_data(owner_tg_id=callback.from_user.id)
    await edit_or_answer(
        callback,
        "🗳 <b>SO‘ROVNOMA</b>\n\nSavolni yozing. Masalan: «Keyingi qaysi animeni qo‘shamiz?»\n<i>Bekor: /cancel</i>",
        reply_markup=_cancel_kb(callback.from_user.id),
    )


@router.message(HubStates.poll_question, NotCommandFilter())
async def fsm_hub_poll_q(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return
    await state.update_data(poll_q=(message.text or "").strip()[:250])
    await state.set_state(HubStates.poll_options)
    await message.answer("📝 Variantlarni har qatorga bittadan yozing (2–10 ta):", reply_markup=_cancel_kb(message.from_user.id))


@router.message(HubStates.poll_options, NotCommandFilter())
async def fsm_hub_poll_opts(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return
    opts = [o.strip()[:100] for o in (message.text or "").splitlines() if o.strip()][:10]
    if len(opts) < 2:
        await message.answer("⚠️ Kamida 2 ta variant yozing (har biri alohida qatorda).")
        return
    await state.update_data(poll_opts=opts)
    await state.set_state(HubStates.poll_hours)
    await message.answer("⏳ Necha soatdan keyin yopilib, natija e’lon qilinsin? (masalan: <code>24</code>)", reply_markup=_cancel_kb(message.from_user.id))


@router.message(HubStates.poll_hours, NotCommandFilter())
async def fsm_hub_poll_hours(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return
    raw = (message.text or "").strip()
    if not raw.isdigit() or not (1 <= int(raw) <= 168):
        await message.answer("⚠️ 1 dan 168 gacha soat kiriting.")
        return
    hours = int(raw)
    await state.clear()
    sent = 0
    async with get_session() as session:
        cfg = await HubService.get_config(session)
        for ch in cfg["channels"]:
            try:
                m = await message.bot.send_poll(int(ch["id"]), question=data["poll_q"], options=data["poll_opts"], is_anonymous=True)
            except Exception as exc:
                logger.warning("Poll yuborilmadi %s: %s", ch["id"], exc)
                continue
            cfg["polls"][f"{ch['id']}:{m.message_id}"] = {
                "closes": (utcnow() + timedelta(hours=hours)).isoformat(), "chat": int(ch["id"]), "msg": m.message_id, "question": data["poll_q"],
            }
            sent += 1
        await HubService.save_config(session, cfg)
        await session.commit()
    b = InlineKeyboardBuilder()
    _back_row(b, message.from_user.id)
    await message.answer(f"✅ So‘rovnoma {sent} ta kanalga yuborildi. {hours} soatdan keyin natija e’lon qilinadi.", reply_markup=b.as_markup())
