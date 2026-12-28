"""Admin: ADMIN HARAKATLARI JURNALI — qaysi admin, qachon, nima qilgani (filtr, sahifalash, batafsil)."""
from __future__ import annotations

import json
import math

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import func, select

from admin.filters import IsAdminFilter
from admin.v2.common import _deny_if_no_perm
from database.session import get_session
from models.admin import AdminAction
from models.user import User
from services.history_service import PERIODS, period_label, period_since
from utils.callback_data import AdmV2Cb, NavCb
from utils.formatting import esc
from utils.tg_helpers import edit_or_answer
from utils.timeutils import fmt_tashkent

router = Router(name="admin_v2_admin_log")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())

SEC = "logs"
PER_PAGE = 10

ACTION_LABELS = {
    "card_create": "🎴 Karta qo‘shdi", "card_edit": "✏️ Karta tahrirladi", "card_delete": "🗑 Karta o‘chirdi",
    "give_card": "🎁 Foydalanuvchiga karta berdi", "set_card_element": "🧬 Karta turini o‘zgartirdi",
    "json_import_cards": "📄 JSON orqali karta qo‘shdi", "quick_add": "⚡ Tezkor qo‘shdi",
    "ban_user": "🚫 Foydalanuvchini blokladi", "unban_user": "🔓 Blokdan chiqardi",
    "adjust_coins": "🪙 Coin o‘zgartirdi", "give_coins": "🪙 Coin berdi",
    "support_reply": "💬 Murojaatga javob berdi", "broadcast": "📢 Xabar yubordi",
    "set_setting": "⚙️ Sozlamani o‘zgartirdi",
}


def _label(action: str) -> str:
    from services.admin_staff_logic import ACTIONS

    info = ACTIONS.get(action)
    return info[0] if info else ACTION_LABELS.get(action, f"▫️ {action}")


def _cb(owner: int, act: str, **kw) -> str:
    return AdmV2Cb(owner_id=owner, sec=SEC, act=act, **kw).pack()


@router.callback_query(AdmV2Cb.filter(F.sec == SEC))
async def cb_admin_log(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "logs"):
        return
    await state.clear()
    o = callback.from_user.id
    act = callback_data.act
    parts = (callback_data.ext or "d7-all").split("-")
    period = parts[0] if parts and parts[0] in dict(PERIODS) else "d7"
    who = parts[1] if len(parts) > 1 else "all"
    since = period_since(period)

    # ------------------------------------------------------------ batafsil
    if act == "det":
        async with get_session() as session:
            row = await session.get(AdminAction, callback_data.tid)
            if row is None:
                await callback.answer("Yozuv topilmadi.", show_alert=True)
                return
            adm = (await session.execute(select(User).where(User.telegram_id == row.admin_telegram_id))).scalar_one_or_none()

        def js(v) -> str:
            return esc(json.dumps(v, ensure_ascii=False, default=str)[:600]) if v else "—"

        txt = (
            f"📋 <b>HARAKAT #{row.id}</b>\n━━━━━━━━━━━━━━━\n"
            f"🕒 {fmt_tashkent(row.created_at, '%d.%m.%Y %H:%M:%S')}\n"
            f"👤 Admin: <b>{esc(adm.display_name if adm else str(row.admin_telegram_id))}</b> (<code>{row.admin_telegram_id}</code>)\n"
            f"⚡ Harakat: <b>{esc(_label(row.action_type))}</b>\n"
            f"🎯 Obyekt: {esc(row.target_type)} <code>{esc(str(row.target_id or '-'))}</code>\n\n"
            f"⬅️ Oldin: <code>{js(row.old_value)}</code>\n➡️ Keyin: <code>{js(row.new_value)}</code>\n"
            f"ℹ️ Tafsilot: <code>{js(row.details)}</code>"
        )
        b = InlineKeyboardBuilder()
        b.row(InlineKeyboardButton(text="⬅️ Ro‘yxatga", callback_data=_cb(o, "list", ext=f"{period}-{who}", p=max(1, callback_data.p))))
        await edit_or_answer(callback, txt[:4000], reply_markup=b.as_markup())
        return

    # ------------------------------------------------------------ ro'yxat
    if act == "list":
        page = max(1, callback_data.p)
        conds = []
        if since is not None:
            conds.append(AdminAction.created_at >= since)
        if who != "all" and who.lstrip("-").isdigit():
            conds.append(AdminAction.admin_telegram_id == int(who))
        async with get_session() as session:
            total = int((await session.execute(select(func.count(AdminAction.id)).where(*conds))).scalar_one() or 0)
            rows = (
                await session.execute(
                    select(AdminAction).where(*conds).order_by(AdminAction.id.desc()).offset((page - 1) * PER_PAGE).limit(PER_PAGE)
                )
            ).scalars().all()
            names = {
                u.telegram_id: u.display_name
                for u in (
                    await session.execute(select(User).where(User.telegram_id.in_({r.admin_telegram_id for r in rows} or {0})))
                ).scalars().all()
            }
        lines = [f"📋 <b>ADMIN HARAKATLARI</b> — {esc(period_label(period))}\nJami: <b>{total}</b> | sahifa {page}\n━━━━━━━━━━━━━━━"]
        b = InlineKeyboardBuilder()
        for r in rows:
            nm = names.get(r.admin_telegram_id, str(r.admin_telegram_id))
            lines.append(f"<code>{fmt_tashkent(r.created_at, '%d.%m %H:%M')}</code> {esc(nm)} — {esc(_label(r.action_type))} → {esc(r.target_type)} {esc(str(r.target_id or ''))}")
            b.row(
                InlineKeyboardButton(
                    text=f"🔎 #{r.id} {_label(r.action_type)}"[:60],
                    callback_data=_cb(o, "det", tid=r.id, ext=f"{period}-{who}", p=page),
                )
            )
        if not rows:
            lines.append("📭 Harakat yo‘q.")
        pages = max(1, math.ceil(total / PER_PAGE))
        nav = []
        if page > 1:
            nav.append(InlineKeyboardButton(text="⬅️", callback_data=_cb(o, "list", ext=f"{period}-{who}", p=page - 1)))
        nav.append(InlineKeyboardButton(text=f"{page}/{pages}", callback_data=_cb(o, "list", ext=f"{period}-{who}", p=page)))
        if page < pages:
            nav.append(InlineKeyboardButton(text="➡️", callback_data=_cb(o, "list", ext=f"{period}-{who}", p=page + 1)))
        b.row(*nav)
        b.row(*[InlineKeyboardButton(text=("✅ " if k == period else "") + lbl, callback_data=_cb(o, "list", ext=f"{k}-{who}")) for k, lbl in PERIODS])
        b.row(InlineKeyboardButton(text="⬅️ Adminlar bo‘yicha", callback_data=_cb(o, "v", ext=period)))
        await edit_or_answer(callback, "\n".join(lines)[:4000], reply_markup=b.as_markup())
        return

    # ------------------------------------------------------------ bosh: adminlar bo'yicha
    conds = [AdminAction.created_at >= since] if since is not None else []
    async with get_session() as session:
        rows = (
            await session.execute(
                select(AdminAction.admin_telegram_id, func.count(AdminAction.id), func.max(AdminAction.created_at))
                .where(*conds)
                .group_by(AdminAction.admin_telegram_id)
                .order_by(func.count(AdminAction.id).desc())
            )
        ).all()
        names = {
            u.telegram_id: u.display_name
            for u in (await session.execute(select(User).where(User.telegram_id.in_({r[0] for r in rows} or {0})))).scalars().all()
        }
        total = sum(int(r[1]) for r in rows)
    lines = [f"📋 <b>ADMIN HARAKATLARI JURNALI</b> — {esc(period_label(period))}\nJami harakat: <b>{total}</b>\n━━━━━━━━━━━━━━━"]
    b = InlineKeyboardBuilder()
    b.row(*[InlineKeyboardButton(text=("✅ " if k == period else "") + lbl, callback_data=_cb(o, "v", ext=k)) for k, lbl in PERIODS])
    for tg, cnt, last in rows:
        nm = names.get(tg, str(tg))
        lines.append(f"👤 <b>{esc(nm)}</b> — {cnt} ta harakat · oxirgisi {fmt_tashkent(last, '%d.%m %H:%M')}")
        b.row(InlineKeyboardButton(text=f"👤 {nm[:24]} — {cnt} ta"[:60], callback_data=_cb(o, "list", ext=f"{period}-{tg}")))
    if not rows:
        lines.append("📭 Bu davrda harakat yo‘q.")
    b.row(InlineKeyboardButton(text="📋 Hamma adminlar (umumiy ro‘yxat)", callback_data=_cb(o, "list", ext=f"{period}-all")))
    b.row(
        InlineKeyboardButton(text="⬅️ ORQAGA", callback_data=AdmV2Cb(owner_id=o, sec="hub", act="v", ext="history").pack()),
        InlineKeyboardButton(text="🏠 Bosh menu", callback_data=NavCb(owner_id=o, target="home").pack()),
    )
    await edit_or_answer(callback, "\n".join(lines)[:4000], reply_markup=b.as_markup())
