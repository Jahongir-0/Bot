"""Admin: FIRIBGARLIKKA QARSHI HIMOYA — shubhali (nakrutka) guruhlar va referal chegarasi."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

from admin.filters import IsAdminFilter
from admin.v2.common import _deny_if_no_perm
from database.session import get_session
from models.base import utcnow
from models.group import Group
from models.user import User
from services.external_lookup import cas_line, check_cas
from services.fraud_guard_service import FraudGuardService
from services.group_policy_service import GroupPolicyService
from services.security_backup_service import SecurityBackupService
from services.user_service import UserService
from utils.callback_data import AdmV2Cb, NavCb
from utils.formatting import esc, fmt_coins
from utils.tg_helpers import edit_or_answer
from utils.timeutils import fmt_tashkent

logger = logging.getLogger(__name__)
router = Router(name="admin_v2_fraud")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())

SEC = "fraud"
OPTIONS = {
    "suspicious_score": (2, 3, 4, 5),
    "referral_daily_cap": (5, 10, 15, 30, 0),
    "multi_group_24h": (2, 3, 5),
    "bot_share_pct": (15, 25, 40),
}
LABELS = {
    "suspicious_score": "🚩 Shubhali ball chegarasi",
    "referral_daily_cap": "🤝 Kunlik referal limiti (0=cheksiz)",
    "multi_group_24h": "🏘 24 soatda guruh qo‘shish limiti",
    "bot_share_pct": "🤖 Botlar ulushi (%)",
}
STATUS_LBL = {"pending": "⏳ kutmoqda", "approved": "✅ tasdiqlangan", "rejected": "🚫 rad etilgan"}


def _cb(o: int, act: str, **kw) -> str:
    return AdmV2Cb(owner_id=o, sec=SEC, act=act, **kw).pack()


@router.callback_query(AdmV2Cb.filter(F.sec == SEC))
async def cb_fraud(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "security"):
        return
    await state.clear()
    o = callback.from_user.id
    act, tid, ext = callback_data.act, callback_data.tid, callback_data.ext

    # ------------------------------------------------------------ qaror: tasdiqlash / rad etish / ban
    if act in ("appr", "rej", "ban"):
        async with get_session() as session:
            group = await session.get(Group, tid)
            if group is None:
                await callback.answer("Guruh topilmadi.", show_alert=True)
                return
            adder = await session.get(User, group.added_by_user_id) if group.added_by_user_id else None
            msg = ""
            if act == "rej":
                await FraudGuardService.set_flag(session, tid, status="rejected", by=o, decided_at=utcnow().isoformat())
                msg = "🚫 Rad etildi, mukofot berilmaydi."
            elif act == "ban":
                if adder is None:
                    await callback.answer("Qo‘shgan foydalanuvchi topilmadi.", show_alert=True)
                    return
                await SecurityBackupService.ban_user(session, o, adder, "Soxta/nakrutka guruh qo‘shish")
                await FraudGuardService.set_flag(session, tid, status="rejected", by=o, decided_at=utcnow().isoformat(), banned=True)
                msg = f"🚫 {adder.display_name} bloklandi."
            else:  # appr
                if adder is None or group.add_reward_claimed:
                    await callback.answer("Mukofot allaqachon berilgan yoki qo‘shgan foydalanuvchi yo‘q.", show_alert=True)
                    return
                stats = await GroupPolicyService.fetch_member_stats(callback.bot, group.telegram_chat_id)
                decision = await GroupPolicyService.decide_reward(session, stats.real if stats else None)
                if not decision.eligible:
                    await callback.answer(f"Shartlarga mos emas: {decision.reason}", show_alert=True)
                    return
                res = await UserService.reward_group_adder(session, group, adder, coins=decision.coins, give_epic_card=decision.give_epic_card)
                await FraudGuardService.set_flag(session, tid, status="approved", by=o, decided_at=utcnow().isoformat())
                coins = res[0] if res else decision.coins
                msg = f"✅ Mukofot berildi: +{fmt_coins(coins)} 🪙 → {adder.display_name}"
                try:
                    await callback.bot.send_message(
                        adder.telegram_id,
                        f"🎉 <b>{esc(group.title)}</b> guruhi tekshiruvdan o‘tdi! Mukofot: <b>+{fmt_coins(coins)}</b> 🪙",
                    )
                except Exception:
                    pass
            await session.commit()
        await callback.answer(msg, show_alert=True)
        act, ext = "det", ""

    # ------------------------------------------------------------ batafsil
    if act == "det":
        async with get_session() as session:
            group = await session.get(Group, tid)
            flags = await FraudGuardService.get_flags(session)
            adder = await session.get(User, group.added_by_user_id) if group and group.added_by_user_id else None
        if group is None:
            await callback.answer("Guruh topilmadi.", show_alert=True)
            return
        cas = await check_cas(adder.telegram_id) if adder else None
        fl = flags.get(str(tid), {})
        lines = [
            f"🚩 <b>{esc(group.title)}</b>\n━━━━━━━━━━━━━━━",
            f"🆔 <code>{group.telegram_chat_id}</code> · 👥 {group.member_count if group.member_count is not None else '—'} a’zo",
            f"👤 Qo‘shgan: {esc(adder.display_name) if adder else '—'}" + (f" · <code>{adder.telegram_id}</code>" if adder else ""),
            f"📌 Holat: <b>{STATUS_LBL.get(fl.get('status'), 'belgilanmagan')}</b> · ball: {fl.get('score', '—')}",
            f"🎁 Mukofot berilganmi: {'ha' if group.add_reward_claimed else 'yo‘q'}",
        ]
        if adder:
            lines.append(cas_line(cas))
        for r in fl.get("reasons", []):
            lines.append(f"• {esc(r)}")
        b = InlineKeyboardBuilder()
        if not group.add_reward_claimed:
            b.row(
                InlineKeyboardButton(text="✅ Mukofot berish", callback_data=_cb(o, "appr", tid=tid)),
                InlineKeyboardButton(text="🚫 Rad etish", callback_data=_cb(o, "rej", tid=tid)),
            )
        if adder:
            b.row(InlineKeyboardButton(text="⛔ Qo‘shganni bloklash", callback_data=_cb(o, "ban", tid=tid)))
        b.row(InlineKeyboardButton(text="⬅️ Himoya", callback_data=_cb(o, "v")))
        await edit_or_answer(callback, "\n".join(lines), reply_markup=b.as_markup())
        return

    # ------------------------------------------------------------ bosh ekran
    async with get_session() as session:
        cfg = await FraudGuardService.get_config(session)
        changed = False
        if act == "tog":
            cfg["enabled"] = not cfg["enabled"]
            changed = True
        elif act == "cyc" and ext in OPTIONS:
            opts = OPTIONS[ext]
            cur = cfg[ext]
            cfg[ext] = opts[((opts.index(cur) if cur in opts else -1) + 1) % len(opts)]
            changed = True
        if changed:
            await FraudGuardService.set_config(session, **cfg)
            await session.commit()
        flags = await FraudGuardService.get_flags(session)
    pending = [(gid, f) for gid, f in flags.items() if f.get("status") == "pending"]
    b = InlineKeyboardBuilder()
    b.row(
        InlineKeyboardButton(
            text=("🟢 Himoya YOQILGAN — o‘chirish" if cfg["enabled"] else "🔴 Himoya O‘CHIQ — yoqish"),
            callback_data=_cb(o, "tog"),
        )
    )
    lines = [
        "🛡 <b>FIRIBGARLIKKA QARSHI HIMOYA</b>\n━━━━━━━━━━━━━━━",
        f"Holat: <b>{'🟢 yoqilgan' if cfg['enabled'] else '🔴 o‘chiq'}</b>\n",
        "Botni qo‘shganda guruh <b>nakrutka</b> (soxta) bo‘lishi mumkinligi tekshiriladi: a’zolar kamligi, botlar ko‘pligi, "
        "bir kishi ko‘p guruh qo‘shishi, yangi akkaunt, guruh nomi. Shubhali guruhga mukofot <b>avtomatik berilmaydi</b>, adminga tugmalar bilan xabar boradi. "
        "Referal fermasiga qarshi — kunlik limit.\n",
    ]
    for key, label in LABELS.items():
        lines.append(f"{label}: <b>{cfg[key]}</b>")
        b.row(InlineKeyboardButton(text=f"{label}: {cfg[key]}"[:60], callback_data=_cb(o, "cyc", ext=key)))
    lines.append(f"\n🚩 <b>Tekshiruv kutayotgan guruhlar:</b> {len(pending)} ta")
    for gid, f in sorted(pending, key=lambda x: x[1].get("at", ""), reverse=True)[:10]:
        lines.append(f"• {esc(str(f.get('title', gid)))} — ball {f.get('score')} ({fmt_tashkent(None) if not f.get('at') else f.get('at', '')[:16].replace('T', ' ')})")
        b.row(InlineKeyboardButton(text=f"🚩 {str(f.get('title', gid))[:30]} · ball {f.get('score')}"[:60], callback_data=_cb(o, "det", tid=int(gid))))
    b.row(InlineKeyboardButton(text="🔎 Qattiq tekshiruv (guruh + ko‘p akkaunt)", callback_data=AdmV2Cb(owner_id=o, sec="audit", act="v").pack()))
    b.row(
        InlineKeyboardButton(text="⬅️ Orqaga", callback_data=AdmV2Cb(owner_id=o, sec="hub", act="v", ext="user_warden").pack()),
        InlineKeyboardButton(text="🏠 Bosh menu", callback_data=NavCb(owner_id=o, target="home").pack()),
    )
    await edit_or_answer(callback, "\n".join(lines)[:4000], reply_markup=b.as_markup())
