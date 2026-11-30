"""Admin: adminlarning oddiy foydalanuvchi sifatida KO'RINISHI (reyting, qidiruv, karta egalari).

Standart: hamma adminlar ko'rinadi. Bosh admin hammanikini, boshqa adminlar faqat o'zinikini o'zgartira oladi.
"""
from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import select

from admin.filters import IsAdminFilter
from admin.v2.common import _deny_if_no_perm
from config.settings import get_settings
from database.session import get_session
from models.user import User
from models.v2_features import AdminRole
from services.admin_service import AdminService
from services.settings_service import SettingsService
from utils.callback_data import AdmV2Cb, NavCb
from utils.formatting import esc
from utils.tg_helpers import edit_or_answer, is_super_admin

router = Router(name="admin_v2_visibility")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())

SEC = "vis"


@router.callback_query(AdmV2Cb.filter(F.sec == SEC))
async def cb_visibility(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "admins"):
        return
    await state.clear()
    o = callback.from_user.id
    me_super = is_super_admin(callback.from_user)
    settings = get_settings()
    async with get_session() as session:
        hidden = set(await AdminService.get_hidden_admin_tg_ids(session))
        if callback_data.act == "tog" and callback_data.tid:
            target = int(callback_data.tid)
            if me_super or target == o:  # bosh admin hammani, boshqalar faqat o'zini o'zgartiradi
                hidden.symmetric_difference_update({target})
                await SettingsService.set_value(session, "admin_hidden_ids", sorted(hidden))
                await session.commit()
            else:
                await callback.answer("⛔ Faqat o‘zingizning ko‘rinishingizni o‘zgartira olasiz.", show_alert=True)
        tg_ids = {int(x) for x in settings.admin_ids}
        roles = (await session.execute(select(AdminRole.telegram_id).where(AdminRole.is_active.is_(True)))).scalars().all()
        tg_ids.update(int(x) for x in roles if x)
        tg_ids.add(o)
        users = {u.telegram_id: u for u in (await session.execute(select(User).where(User.telegram_id.in_(list(tg_ids))))).scalars().all()}
    b = InlineKeyboardBuilder()
    lines = [
        "👁 <b>ADMINLAR KO‘RINISHI</b>\n━━━━━━━━━━━━━━━",
        "Admin oddiy foydalanuvchi sifatida <b>reytingda, qidiruvda va karta egalari ro‘yxatida</b> ko‘rinadimi?\n",
    ]
    for tg in sorted(tg_ids):
        u = users.get(tg)
        name = u.display_name if u else str(tg)
        is_hidden = tg in hidden
        lines.append(f"{'🙈 yashirin' if is_hidden else '👁 ko‘rinadi'} — {esc(name)}{' (siz)' if tg == o else ''}")
        if me_super or tg == o:
            b.row(
                InlineKeyboardButton(
                    text=f"{'👁 Ko‘rsatish' if is_hidden else '🙈 Yashirish'}: {name[:24]}"[:60],
                    callback_data=AdmV2Cb(owner_id=o, sec=SEC, act="tog", tid=tg).pack(),
                )
            )
    lines.append("\n<i>Standart: hamma adminlar ko‘rinadi. Yashirilgan admin reyting va qidiruvda chiqmaydi.</i>")
    b.row(
        InlineKeyboardButton(text="⬅️ ORQAGA", callback_data=AdmV2Cb(owner_id=o, sec="hub", act="v", ext="community").pack()),
        InlineKeyboardButton(text="🏠 Bosh menu", callback_data=NavCb(owner_id=o, target="home").pack()),
    )
    await edit_or_answer(callback, "\n".join(lines), reply_markup=b.as_markup())
