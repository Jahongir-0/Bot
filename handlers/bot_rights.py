"""Bot huquqlarini tekshirish.

/huquq   — guruhda: botning shu guruhdagi huquqlari (yozish, xabar o'chirish, pin) va nima qilish kerakligi.
/muammo  — faqat super admin (shaxsiy chatda): huquq/kick muammosi bor guruhlar ro'yxati.
"""
import logging

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message
from sqlalchemy import select

from database.session import get_session
from models.group import Group
from utils.chat_guard import muted_chat_ids, tell_user_privately, unmute_chat
from utils.formatting import esc
from utils.tg_helpers import is_super_admin

logger = logging.getLogger(__name__)
router = Router(name="bot_rights")


def _mark(ok: bool) -> str:
    return "✅" if ok else "❌"


@router.message(Command("huquq", "rights"))
async def cmd_rights(message: Message) -> None:
    if message.chat.type not in ("group", "supergroup"):
        await message.answer("ℹ️ Bu buyruq guruhda ishlaydi: botni guruhga qo‘shib, /huquq yozing.")
        return

    try:
        me = await message.bot.me()
        member = await message.bot.get_chat_member(message.chat.id, me.id)
    except Exception as exc:
        logger.warning("/huquq: huquqni olib bo'lmadi (%s): %s", message.chat.id, exc)
        await tell_user_privately(message.bot, message.from_user.id if message.from_user else None,
                                  "⚠️ Guruhdagi bot huquqlarini aniqlab bo‘lmadi.")
        return

    status = member.status
    can_send = True
    can_delete = False
    can_pin = False
    if status == "administrator":
        can_delete = bool(getattr(member, "can_delete_messages", False))
        can_pin = bool(getattr(member, "can_pin_messages", False))
    elif status == "restricted":
        can_send = bool(getattr(member, "can_send_messages", False))
    elif status in ("left", "kicked"):
        can_send = False

    lines = [
        "🔎 <b>Bot huquqlari</b>",
        f"👥 Guruh: <b>{esc(message.chat.title or '—')}</b>",
        f"🤖 Holat: <b>{esc(status)}</b>",
        "",
        f"{_mark(can_send)} Xabar yuborish",
        f"{_mark(status == 'administrator')} Administrator bo‘lish (tavsiya etiladi)",
        f"{_mark(can_delete)} Xabarlarni o‘chirish (guruh tozaligi uchun)",
        f"{_mark(can_pin)} Xabarni qadash",
    ]
    if status != "administrator":
        lines += ["", "👉 Botni <b>administrator</b> qiling: Guruh sozlamalari → Administratorlar → Admin qo‘shish."]
    elif not can_delete:
        lines += ["", "👉 «Xabarlarni o‘chirish» ruxsatini yoqing — buyruq xabarlari avtomatik tozalanadi."]
    if can_send:
        unmute_chat(message.chat.id)  # huquq bor: jim rejimni bekor qilamiz
    else:
        lines += ["", "⚠️ Hozir botga bu guruhga yozish taqiqlangan."]

    text = "\n".join(lines)
    try:
        await message.answer(text)
    except Exception:
        await tell_user_privately(message.bot, message.from_user.id if message.from_user else None, text)


@router.message(Command("muammo"))
async def cmd_problem_groups(message: Message) -> None:
    if message.chat.type != "private" or not is_super_admin(message.from_user):
        return
    muted = set(muted_chat_ids())
    async with get_session() as session:
        rows = (
            await session.execute(
                select(Group).where(
                    Group.is_active.is_(True),
                    (Group.status_reason.is_not(None)) | (Group.telegram_chat_id.in_(muted or {0})),
                ).limit(40)
            )
        ).scalars().all()
        kicked = (
            await session.execute(select(Group).where(Group.bot_status == "kicked").limit(15))
        ).scalars().all()

    lines = ["🩺 <b>Muammoli guruhlar</b>"]
    if rows:
        lines.append("\n<b>Faol, lekin muammo bor:</b>")
        for g in rows:
            state = "🔇 jim rejim" if g.telegram_chat_id in muted else "⚠️"
            uname = f" @{esc(g.username)}" if g.username else ""
            lines.append(f"{state} <b>{esc(g.title)}</b>{uname}\n   <code>{g.telegram_chat_id}</code> — {esc(g.status_reason or 'noma’lum')}")
    else:
        lines.append("\n✅ Faol guruhlarda muammo yo‘q.")
    if kicked:
        lines.append("\n<b>Bot haydalgan guruhlar (oxirgilari):</b>")
        for g in kicked:
            lines.append(f"🚫 {esc(g.title)} — <code>{g.telegram_chat_id}</code>")
    await message.answer("\n".join(lines))
