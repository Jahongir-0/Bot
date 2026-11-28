"""Admin: REFERAL bo'limi — statistika, top taklifchilar, so'nggi referallar va mukofot sozlamalariga o'tish."""
from __future__ import annotations

from datetime import timedelta

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from admin.filters import IsAdminFilter
from admin.v2.common import _deny_if_no_perm
from database.session import get_session
from models.base import utcnow
from models.user import User
from services.settings_service import SettingsService
from utils.callback_data import AdminCb, AdmV2Cb, NavCb
from utils.formatting import esc, fmt_coins
from utils.tg_helpers import edit_or_answer
from utils.timeutils import fmt_tashkent

router = Router(name="admin_v2_referral")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())

SEC = "ref"


@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act.in_({"v", "rec"}))))
async def cb_referral(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "users"):
        return
    await state.clear()
    o = callback.from_user.id
    now = utcnow()
    async with get_session() as session:
        cfg = await SettingsService.get_referral_config(session)
        total = int((await session.execute(select(func.count(User.id)).where(User.referred_by_id.is_not(None)))).scalar_one() or 0)
        d7 = int((await session.execute(select(func.count(User.id)).where(User.referred_by_id.is_not(None), User.created_at >= now - timedelta(days=7)))).scalar_one() or 0)
        d30 = int((await session.execute(select(func.count(User.id)).where(User.referred_by_id.is_not(None), User.created_at >= now - timedelta(days=30)))).scalar_one() or 0)
        top = (
            await session.execute(select(User).where(User.referral_count > 0).order_by(User.referral_count.desc()).limit(10))
        ).scalars().all()
        inviter = aliased(User)
        recent = (
            await session.execute(
                select(User, inviter)
                .join(inviter, inviter.id == User.referred_by_id)
                .where(User.referred_by_id.is_not(None))
                .order_by(User.id.desc())
                .limit(15)
            )
        ).all()

    b = InlineKeyboardBuilder()
    if callback_data.act == "rec":
        lines = ["🆕 <b>SO‘NGGI REFERALLAR</b>\n━━━━━━━━━━━━━━━"]
        for u, inv in recent:
            lines.append(f"<code>{fmt_tashkent(u.created_at, '%d.%m %H:%M')}</code> {esc(u.display_name)} ← {esc(inv.display_name)}")
        if not recent:
            lines.append("📭 Hozircha referal yo‘q.")
        b.row(InlineKeyboardButton(text="⬅️ Referal", callback_data=AdmV2Cb(owner_id=o, sec=SEC, act="v").pack()))
        await edit_or_answer(callback, "\n".join(lines)[:4000], reply_markup=b.as_markup())
        return

    lines = [
        "🤝 <b>REFERAL</b>\n━━━━━━━━━━━━━━━",
        f"👥 Jami taklif orqali kelganlar: <b>{total}</b> (7 kun: <b>{d7}</b> · 30 kun: <b>{d30}</b>)",
        f"🎁 Mukofot: taklif qilgan <b>{fmt_coins(cfg['inviter_coins'])}</b> 🪙 · kelgan <b>{fmt_coins(cfg['invitee_coins'])}</b> 🪙",
        f"💰 Taxminiy jami to‘langan: <b>{fmt_coins(total * (cfg['inviter_coins'] + cfg['invitee_coins']))}</b> 🪙",
    ]
    if top:
        lines.append("\n🏆 <b>Eng ko‘p taklif qilganlar:</b>")
        for i, u in enumerate(top, 1):
            lines.append(f"{i}. {esc(u.display_name)} — <b>{u.referral_count}</b> ta")
            b.row(
                InlineKeyboardButton(
                    text=f"{i}. {u.display_name[:22]} · {u.referral_count} ta"[:60],
                    callback_data=AdminCb(owner_id=o, section="users", action="detail", target_id=u.id).pack(),
                )
            )
    b.row(
        InlineKeyboardButton(text="🆕 So‘nggi referallar", callback_data=AdmV2Cb(owner_id=o, sec=SEC, act="rec").pack()),
        InlineKeyboardButton(text="⚙️ Mukofot sozlamalari", callback_data=AdminCb(owner_id=o, section="settings", action="rewards_menu").pack()),
    )
    b.row(
        InlineKeyboardButton(text="🧾 Referal tranzaksiyalari", callback_data=AdmV2Cb(owner_id=o, sec="hist", act="tx", ext="d30-reward").pack()),
    )
    b.row(
        InlineKeyboardButton(text="⬅️ ORQAGA", callback_data=AdmV2Cb(owner_id=o, sec="hub", act="v", ext="community").pack()),
        InlineKeyboardButton(text="🏠 Bosh menu", callback_data=NavCb(owner_id=o, target="home").pack()),
    )
    await edit_or_answer(callback, "\n".join(lines)[:4000], reply_markup=b.as_markup())
