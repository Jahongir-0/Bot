"""Aloqa so‘rovlari, xavfsizlik (ban) va jurnallar."""

import logging
import re
import uuid
from datetime import datetime, timezone

from aiogram import F, Router
from aiogram.filters import BaseFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import func, select

from admin.filters import IsAdminFilter, has_admin_perm
from admin.v2.common import AdminV2States, _back_home_btn, _cancel_kb, _deny_if_no_perm
from config.settings import get_settings
from database.session import get_session
from models.admin import AdminAction
from models.group import Group
from models.user import User
from models.v2_features import SecurityIncident, SupportTicket
from services.admin_service import AdminService
from services.community_service import CommunityService
from services.security_backup_service import SecurityBackupService
from services.settings_service import SettingsService
from services.user_service import UserService
from utils.callback_data import AdmV2Cb
from utils.formatting import esc
from utils.tg_helpers import NotCommandFilter, edit_or_answer
from utils.timeutils import fmt_tashkent

logger = logging.getLogger(__name__)
router = Router(name="admin_v2_support")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())


# ===========================================================================
# 14. SUPPORT, SECURITY (zero-pipe ban) & LOGS (paginated)
# ===========================================================================
def _extract_admin_support_payload(message: Message) -> tuple[str, str | None, str | None]:
    caption = (message.caption or "").strip()
    text = (message.text or "").strip()
    if message.photo:
        return caption or "[🖼 Rasm]", "photo", message.photo[-1].file_id
    if message.video:
        return caption or "[🎬 Video]", "video", message.video.file_id
    if message.document:
        return caption or f"[📎 Fayl: {message.document.file_name or 'hujjat'}]", "document", message.document.file_id
    return text, None, None


@router.callback_query(AdmV2Cb.filter(F.sec == "support"))
async def cb_v2_support(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "support"):
        return
    owner_id = callback.from_user.id
    if callback_data.act == "reply":
        await state.set_state(AdminV2States.waiting_support_reply)
        await state.update_data(owner_tg_id=owner_id, ticket_id=callback_data.tid)
        await edit_or_answer(
            callback,
            f"✍️ Murojaat <b>#{callback_data.tid}</b> uchun javob yozing (matn, rasm, video yoki fayl):",
            reply_markup=_cancel_kb(owner_id, "support", "v"),
        )
        return
    async with get_session() as session:
        if callback_data.act == "close":
            t = await session.get(SupportTicket, callback_data.tid)
            if t:
                t.status = "closed"
                await session.commit()
        if callback_data.act == "det":
            res = await CommunityService.get_ticket_with_messages(session, callback_data.tid)
            if res is None:
                await callback.answer("Topilmadi.", show_alert=True)
                return
            t, msgs, u = res
            lines = [f"💬 <b>Murojaat #{t.id}</b> ({t.status}) — 👤 {esc(u.display_name if u else t.user_id)}\n<b>{esc(t.subject)}</b>\n"]
            media_items = []
            for m in msgs[-10:]:
                tag = f" [📎 {m.media_type}]" if getattr(m, "media_type", None) else ""
                lines.append(f"<b>{m.sender_type}{tag}:</b> {esc(m.body)}")
                if getattr(m, "media_type", None) and getattr(m, "media_file_id", None):
                    media_items.append((m.sender_type, m.media_type, m.media_file_id, m.body))
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(text="✍️ Javob berish", callback_data=AdmV2Cb(owner_id=owner_id, sec="support", act="reply", tid=t.id).pack()),
                        InlineKeyboardButton(text="🔒 Yopish", callback_data=AdmV2Cb(owner_id=owner_id, sec="support", act="close", tid=t.id).pack()),
                    ],
                    [InlineKeyboardButton(text="⬅️ Ro‘yxat", callback_data=AdmV2Cb(owner_id=owner_id, sec="support", act="v").pack())],
                ]
            )
            await edit_or_answer(callback, "\n".join(lines), reply_markup=kb)
            if callback.message and media_items:
                for who, mtype, fid, cap in media_items[-3:]:
                    try:
                        c_txt = f"<b>{esc(who)}:</b> {esc(cap[:200])}"
                        if mtype == "photo":
                            await callback.message.answer_photo(fid, caption=c_txt)
                        elif mtype == "video":
                            await callback.message.answer_video(fid, caption=c_txt)
                        elif mtype == "document":
                            await callback.message.answer_document(fid, caption=c_txt)
                    except Exception:
                        pass
            return
        tickets = await CommunityService.list_tickets(session, limit=20)
    b = InlineKeyboardBuilder()
    lines = ["💬 <b>SUPPORT VA MUROJAATLAR</b>\n"]
    for t in tickets:
        ico = "🟡" if t.status == "open" else ("🟢" if t.status == "answered" else "🔴")
        lines.append(f"{ico} <b>#{t.id}</b> {esc(t.subject)}")
        b.row(InlineKeyboardButton(text=f"{ico} #{t.id} {t.subject[:28]}", callback_data=AdmV2Cb(owner_id=owner_id, sec="support", act="det", tid=t.id).pack()))
    if not tickets:
        lines.append("📭 Hozircha murojaatlar yo‘q.")
    b.row(_back_home_btn(owner_id, "support"))
    await edit_or_answer(callback, "\n".join(lines), reply_markup=b.as_markup())


@router.message(AdminV2States.waiting_support_reply, NotCommandFilter())
async def fsm_v2_support_reply(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return
    tid = int(data["ticket_id"])
    body, media_type, media_file_id = _extract_admin_support_payload(message)
    if not body and not media_file_id:
        await message.answer("⚠️ Matn yoki rasm/video/fayl yuboring.")
        return
    await state.clear()
    async with get_session() as session:
        t = await CommunityService.reply_ticket(
            session,
            tid,
            "admin",
            message.from_user.id,
            body,
            media_type=media_type,
            media_file_id=media_file_id,
        )
        user = await session.get(User, t.user_id) if t else None
        if user:
            await CommunityService.notify_user(session, user.id, "support", f"💬 Murojaat #{tid} ga javob", body)
        await session.commit()
    if user:
        cap = f"💬 <b>Admin javobi (#{tid}):</b>\n\n{esc(body)}"
        try:
            if media_type == "photo" and media_file_id:
                await message.bot.send_photo(user.telegram_id, media_file_id, caption=cap[:1020])
            elif media_type == "video" and media_file_id:
                await message.bot.send_video(user.telegram_id, media_file_id, caption=cap[:1020])
            elif media_type == "document" and media_file_id:
                await message.bot.send_document(user.telegram_id, media_file_id, caption=cap[:1020])
            else:
                await message.bot.send_message(user.telegram_id, cap)
        except Exception:
            pass
    await message.answer(f"✅ Javob yuborildi (Murojaat #{tid})!")


class TicketReplyFilter(BaseFilter):
    """Admin murojaat xabarining o‘ziga REPLY qilsa — murojaat raqamini (#ID) aniqlaydi."""

    async def __call__(self, message: Message) -> bool | dict:
        r = message.reply_to_message
        if message.chat.type != "private" or r is None or r.from_user is None or not r.from_user.is_bot:
            return False
        txt = (r.text or r.caption or "")
        if "MUROJAAT" not in txt.upper():
            return False
        m = re.search(r"#(\d+)", txt)
        if not m:
            return False
        return {"reply_ticket_id": int(m.group(1))}


@router.message(TicketReplyFilter(), F.text | F.photo | F.video | F.document)
async def msg_v2_support_quick_reply(message: Message, reply_ticket_id: int, admin_perms: set | None = None) -> None:
    """Murojaatlar bo‘limiga kirmasdan: kelgan murojaat xabariga REPLY qilib yozilgan javob foydalanuvchiga yuboriladi."""
    if not has_admin_perm(message.from_user, admin_perms, "support"):
        await message.answer("⛔ Murojaatlarga javob berish huquqingiz yo‘q.")
        return
    body, media_type, media_file_id = _extract_admin_support_payload(message)
    if not body and not media_file_id:
        await message.answer("⚠️ Matn yoki rasm/video/fayl bilan javob bering.")
        return
    tid = reply_ticket_id
    async with get_session() as session:
        t = await CommunityService.reply_ticket(
            session, tid, "admin", message.from_user.id, body, media_type=media_type, media_file_id=media_file_id
        )
        if t is None:
            await message.answer(f"❌ Murojaat #{tid} topilmadi.")
            return
        user = await session.get(User, t.user_id)
        if user:
            await CommunityService.notify_user(session, user.id, "support", f"💬 Murojaat #{tid} ga javob", body)
        await CommunityService.log_audit(
            session, message.from_user.id, "support_reply", "ticket", str(tid), details={"via": "reply"}
        )
        await session.commit()
    if user:
        cap = f"💬 <b>Admin javobi (#{tid}):</b>\n\n{esc(body)}"
        try:
            if media_type == "photo" and media_file_id:
                await message.bot.send_photo(user.telegram_id, media_file_id, caption=cap[:1020])
            elif media_type == "video" and media_file_id:
                await message.bot.send_video(user.telegram_id, media_file_id, caption=cap[:1020])
            elif media_type == "document" and media_file_id:
                await message.bot.send_document(user.telegram_id, media_file_id, caption=cap[:1020])
            else:
                await message.bot.send_message(user.telegram_id, cap)
        except Exception:
            await message.answer("⚠️ Javob saqlandi, lekin foydalanuvchiga yetkazib bo‘lmadi (bot bloklangan bo‘lishi mumkin).")
            return
    await message.answer(f"✅ Javob yuborildi (Murojaat #{tid}).")


async def _show_security_home(target, owner_id: int) -> None:
    async with get_session() as session:
        maint = await SettingsService.get_value(session, "maintenance", {"enabled": False})
        incidents = await SecurityBackupService.list_incidents(session, unresolved_only=True, limit=10)
        proposals = await SettingsService.get_value(session, "admin_ban_proposals", [])
    proposals = [p for p in (proposals or []) if isinstance(p, dict) and p.get("status") == "pending"]
    m_txt = "🔴 YOQILGAN" if maint.get("enabled") else "🟢 O‘chirilgan"
    lines = [
        "🔐 <b>XAVFSIZLIK VA ANTI-CHEAT</b>\n",
        f"<blockquote>🛠 Texnik rejim: <b>{m_txt}</b>\n"
        f"🚨 Ochiq hodisa: <b>{len(incidents)}</b>\n"
        f"📩 Ko‘rilmagan ban taklifi: <b>{len(proposals)}</b></blockquote>",
        "<b>Hodisalar:</b>" if incidents else "✅ Ochiq hodisa yo‘q.",
    ]
    b = InlineKeyboardBuilder()
    b.row(
        InlineKeyboardButton(text="🛠 Texnik rejim (+/-)", callback_data=AdmV2Cb(owner_id=owner_id, sec="security", act="maint").pack()),
        InlineKeyboardButton(text="🚫 Vaqtli / Umrbod ban", callback_data=AdmV2Cb(owner_id=owner_id, sec="security", act="ban_start").pack()),
    )
    if proposals:
        b.row(InlineKeyboardButton(text=f"📩 Ban takliflari ({len(proposals)})", callback_data=AdmV2Cb(owner_id=owner_id, sec="security", act="prop").pack()))
    for inc in incidents:
        lines.append(f"• #{inc.id} [{inc.severity}] {esc(inc.description[:70])}")
        b.row(InlineKeyboardButton(text=f"✅ Yopish #{inc.id}", callback_data=AdmV2Cb(owner_id=owner_id, sec="security", act="res", tid=inc.id).pack()))
    b.row(_back_home_btn(owner_id, "security"))
    await edit_or_answer(target, "\n".join(lines), reply_markup=b.as_markup())


@router.callback_query(AdmV2Cb.filter(F.sec == "security"))
async def cb_v2_security(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "security"):
        return
    act = callback_data.act
    owner_id = callback.from_user.id

    if act == "ban_start":
        b = InlineKeyboardBuilder()
        b.row(
            InlineKeyboardButton(text="👤 Foydalanuvchi", callback_data=AdmV2Cb(owner_id=owner_id, sec="security", act="ban_type", ext="user").pack()),
            InlineKeyboardButton(text="👥 Guruh", callback_data=AdmV2Cb(owner_id=owner_id, sec="security", act="ban_type", ext="group").pack()),
        )
        b.row(InlineKeyboardButton(text="⬅️ Orqaga", callback_data=AdmV2Cb(owner_id=owner_id, sec="security", act="v").pack()))
        await edit_or_answer(callback, "🚫 <b>KIMNI BLOKLAYMIZ?</b>", reply_markup=b.as_markup())
        return

    if act == "ban_type":
        await state.set_state(AdminV2States.waiting_sec_target)
        await state.update_data(owner_tg_id=owner_id, sec_kind=callback_data.ext or "user")
        hint = "Telegram ID yoki @username yozing:" if callback_data.ext == "user" else "Guruh Chat ID (-100...) yozing:"
        await edit_or_answer(callback, f"🚫 <b>BAN (1/3)</b>\n\n{hint}", reply_markup=_cancel_kb(owner_id, "security", "v"))
        return

    if act == "ban_dur":
        await state.update_data(sec_hrs=callback_data.tid)
        await state.set_state(AdminV2States.waiting_sec_reason)
        await edit_or_answer(callback, "3/3: Bloklash <b>sababini</b> yozing:", reply_markup=_cancel_kb(owner_id, "security", "v"))
        return

    if act == "prop":
        async with get_session() as session:
            proposals = await SettingsService.get_value(session, "admin_ban_proposals", [])
        pending = [p for p in (proposals or []) if isinstance(p, dict) and p.get("status") == "pending"]
        if not pending:
            await callback.answer("Kutilayotgan ban taklifi yo‘q.", show_alert=True)
            await _show_security_home(callback, owner_id)
            return
        b = InlineKeyboardBuilder()
        lines = ["📩 <b>BAN TAKLIFLARI</b>\n"]
        for p in pending[:12]:
            lines.append(
                f"• <code>{esc(str(p.get('id')))}</code> — {esc(str(p.get('kind')))} "
                f"{esc(str(p.get('ref')))} · admin <code>{esc(str(p.get('requested_by')))}</code>\n"
                f"  Sabab: {esc(str(p.get('reason')))[:180]}"
            )
            pid = str(p["id"])
            b.row(
                InlineKeyboardButton(text=f"✅ Tasdiqlash {pid[:6]}", callback_data=AdmV2Cb(owner_id=owner_id, sec="security", act="propapp", ext=pid).pack()),
                InlineKeyboardButton(text="❌ Rad", callback_data=AdmV2Cb(owner_id=owner_id, sec="security", act="proprej", ext=pid).pack()),
            )
        b.row(InlineKeyboardButton(text="⬅️ Orqaga", callback_data=AdmV2Cb(owner_id=owner_id, sec="security", act="v").pack()))
        await edit_or_answer(callback, "\n".join(lines), reply_markup=b.as_markup())
        return

    if act in ("propapp", "proprej"):
        from services.admin_staff_service import is_owner_id

        if not is_owner_id(owner_id):
            await callback.answer("Faqat bosh admin taklifni tasdiqlay yoki rad eta oladi.", show_alert=True)
            return
        pid = callback_data.ext
        async with get_session() as session:
            proposals = list(await SettingsService.get_value(session, "admin_ban_proposals", []) or [])
            proposal = next((p for p in proposals if p.get("id") == pid), None)
            if proposal is None or proposal.get("status") != "pending":
                await callback.answer("Taklif topilmadi yoki allaqachon ko‘rilgan.", show_alert=True)
                return
            if act == "propapp":
                kind = proposal.get("kind")
                ref = str(proposal.get("ref") or "")
                hours = proposal.get("hours")
                reason = str(proposal.get("reason") or "Admin taklifi")
                if kind == "group":
                    grp = (
                        await session.execute(select(Group).where(Group.telegram_chat_id == int(ref)))
                    ).scalar_one_or_none() if ref.lstrip("-").isdigit() else None
                    if grp is not None:
                        await SecurityBackupService.ban_group(session, owner_id, grp, reason, hours=hours)
                else:
                    u = await UserService.find_user(session, ref)
                    if u is not None:
                        await SecurityBackupService.ban_user(session, owner_id, u, reason, hours=hours)
            proposal["status"] = "approved" if act == "propapp" else "rejected"
            proposal["reviewed_by"] = owner_id
            proposal["reviewed_at"] = datetime.now(timezone.utc).isoformat()
            await SettingsService.set_value(session, "admin_ban_proposals", proposals)
            await CommunityService.log_audit(
                session,
                owner_id,
                "ban_proposal_" + ("approved" if act == "propapp" else "rejected"),
                "security",
                pid,
                new_value=proposal,
            )
            await session.commit()
        await callback.answer("✅ Tasdiqlandi" if act == "propapp" else "❌ Rad etildi", show_alert=True)
        await _show_security_home(callback, owner_id)
        return

    async with get_session() as session:
        if act == "maint":
            maint = await SettingsService.get_value(session, "maintenance", {"enabled": False})
            maint["enabled"] = not bool(maint.get("enabled", False))
            await SettingsService.set_value(session, "maintenance", maint)
            await CommunityService.log_audit(session, owner_id, "toggle_maintenance", "settings", new_value=maint)
            await session.commit()
        elif act == "res":
            inc = await session.get(SecurityIncident, callback_data.tid)
            if inc:
                inc.is_resolved = True
                await session.commit()
    await state.clear()
    await _show_security_home(callback, owner_id)


@router.message(AdminV2States.waiting_sec_target, NotCommandFilter())
async def fsm_v2_sec_target(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return
    raw = (message.text or "").strip()
    if not raw:
        await message.answer("⚠️ ID yoki @username yozing.")
        return
    if data.get("sec_kind", "user") != "group":
        async with get_session() as session:
            u = await UserService.find_user(session, raw)
            if u is not None and await AdminService.is_protected_admin_user(session, u):
                await state.clear()
                await message.answer("⛔ Bu admin! Uni ban qilib bo‘lmaydi.")
                await _show_security_home(message, message.from_user.id)
                return
    await state.update_data(sec_target=raw)
    await state.set_state(None)
    b = InlineKeyboardBuilder()
    for lbl, hrs in [("⏱ 1 soat", 1), ("⏱ 24 soat", 24), ("📅 7 kun", 168), ("🚫 Umrbod", 0)]:
        b.row(InlineKeyboardButton(text=lbl, callback_data=AdmV2Cb(owner_id=message.from_user.id, sec="security", act="ban_dur", tid=hrs).pack()))
    await message.answer("2/3: Bloklash muddatini tanlang:", reply_markup=b.as_markup())


@router.message(AdminV2States.waiting_sec_reason, NotCommandFilter())
async def fsm_v2_sec_reason(message: Message, state: FSMContext) -> None:
    from services.admin_staff_service import is_owner_id

    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return
    kind = data.get("sec_kind", "user")
    ref = data.get("sec_target", "")
    hrs = int(data.get("sec_hrs", 0))
    hours = hrs if hrs > 0 else None
    reason = (message.text or "Admin qarori").strip()
    await state.clear()

    if not is_owner_id(message.from_user.id):
        async with get_session() as session:
            proposals = list(await SettingsService.get_value(session, "admin_ban_proposals", []) or [])
            proposal = {
                "id": uuid.uuid4().hex,
                "kind": kind,
                "ref": ref,
                "hours": hours,
                "reason": reason,
                "requested_by": message.from_user.id,
                "status": "pending",
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            proposals.append(proposal)
            await SettingsService.set_value(session, "admin_ban_proposals", proposals)
            await CommunityService.log_audit(
                session,
                message.from_user.id,
                "ban_proposal_created",
                "security",
                proposal["id"],
                new_value=proposal,
            )
            await session.commit()
        for owner_tg in get_settings().admin_ids:
            try:
                await message.bot.send_message(
                    owner_tg,
                    "📩 <b>YANGI BAN TAKLIFI</b>\n"
                    f"Admin: <code>{message.from_user.id}</code>\n"
                    f"Maqsad: {esc(kind)} <code>{esc(ref)}</code>\n"
                    f"Muddati: {('umrbod' if hours is None else f'{hours} soat')}\n"
                    f"Sabab: {esc(reason)}",
                )
            except Exception:
                pass
        await message.answer("📩 Ban taklifi bosh adminga yuborildi. Tasdiqlashini kuting.")
        await _show_security_home(message, message.from_user.id)
        return

    async with get_session() as session:
        if kind == "group":
            grp = (
                await session.execute(select(Group).where(Group.telegram_chat_id == int(ref)))
            ).scalar_one_or_none() if ref.lstrip("-").isdigit() else None
            if grp is None:
                await message.answer("❌ Guruh topilmadi.")
                return
            await SecurityBackupService.ban_group(session, message.from_user.id, grp, reason, hours=hours)
        else:
            u = await UserService.find_user(session, ref)
            if u is None:
                await message.answer("❌ Foydalanuvchi topilmadi.")
                return
            try:
                await SecurityBackupService.ban_user(session, message.from_user.id, u, reason, hours=hours)
            except ValueError as exc:
                await session.rollback()
                await message.answer(f"⛔ {exc}")
                await _show_security_home(message, message.from_user.id)
                return
            try:
                dur = f"{hours} soatga" if hours else "umrbod"
                await message.bot.send_message(u.telegram_id, f"🚫 <b>Siz botdan {dur} bloklandingiz!</b>\n📌 Sabab: {esc(reason)}")
            except Exception:
                pass
        await session.commit()
    await message.answer("✅ Ban qo‘llandi!")
    await _show_security_home(message, message.from_user.id)


@router.callback_query(AdmV2Cb.filter(F.sec == "logs"))
async def cb_v2_logs(callback: CallbackQuery, callback_data: AdmV2Cb, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "logs"):
        return
    page = max(1, callback_data.p)
    per_page = 15
    async with get_session() as session:
        total = int((await session.execute(select(func.count(AdminAction.id)))).scalar_one() or 0)
        logs = list(
            (await session.execute(select(AdminAction).order_by(AdminAction.id.desc()).offset((page - 1) * per_page).limit(per_page)))
            .scalars()
            .all()
        )
    lines = [f"📋 <b>ADMIN HARAKATLARI JURNALI</b> (Jami: {total} ta | Sahifa {page})\n━━━━━━━━━━━━━━━"]
    for lg in logs:
        dt = fmt_tashkent(lg.created_at, "%d.%m %H:%M")
        lines.append(f"• <code>{dt}</code> | <code>{lg.admin_telegram_id}</code> | <b>{esc(lg.action_type)}</b> → {esc(lg.target_type)}:{esc(lg.target_id or '')}")
    if not logs:
        lines.append("📭 Loglar bo‘sh.")
    b = InlineKeyboardBuilder()
    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton(text="⬅️", callback_data=AdmV2Cb(owner_id=callback.from_user.id, sec="logs", act="v", p=page - 1).pack()))
    if page * per_page < total:
        nav.append(InlineKeyboardButton(text="➡️", callback_data=AdmV2Cb(owner_id=callback.from_user.id, sec="logs", act="v", p=page + 1).pack()))
    if nav:
        b.row(*nav)
    b.row(_back_home_btn(callback.from_user.id, "logs"))
    await edit_or_answer(callback, "\n".join(lines), reply_markup=b.as_markup())
