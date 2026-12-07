"""Admin: QATTIQ TEKSHIRUV — nakrutka guruhlar va ko'p akkauntli foydalanuvchilar."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime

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
from services.audit_service import GroupAuditService, UserAuditService
from utils.callback_data import AdminCb, AdmV2Cb, NavCb
from utils.formatting import esc, fmt_coins
from utils.tg_helpers import edit_or_answer
from utils.timeutils import fmt_tashkent

logger = logging.getLogger(__name__)
router = Router(name="admin_v2_audit")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())

SEC = "audit"
PAGE = 8
_RUNNING: dict = {}
_BG: set = set()


def _cb(o: int, act: str, **kw) -> str:
    return AdmV2Cb(owner_id=o, sec=SEC, act=act, **kw).pack()


def _ago(iso: str | None) -> str:
    if not iso:
        return "—"
    try:
        return fmt_tashkent(datetime.fromisoformat(iso))
    except Exception:
        return iso[:16]


def _footer(b: InlineKeyboardBuilder, o: int, back_act: str = "v") -> None:
    b.row(
        InlineKeyboardButton(text="⬅️ ORQAGA", callback_data=_cb(o, back_act)),
        InlineKeyboardButton(text="🏠 BOSH MENU", callback_data=NavCb(owner_id=o, target="home").pack()),
    )


async def _run_in_background(callback: CallbackQuery, kind: str) -> None:
    """Uzoq tekshiruvni fonda bajaradi; tugagach xabarni yangilaydi."""
    o = callback.from_user.id
    key = (kind, o)
    if _RUNNING.get(key):
        await callback.answer("⏳ Tekshiruv allaqachon ketmoqda...", show_alert=False)
        return
    _RUNNING[key] = True
    bot = callback.bot
    chat_id = callback.message.chat.id
    msg_id = callback.message.message_id
    await edit_or_answer(
        callback,
        "⏳ <b>Tekshiruv boshlandi...</b>\n"
        + ("Har bir faol guruh Telegramdan jonli tekshiriladi (a’zolar, yozish ruxsati). Bu 1–2 daqiqa olishi mumkin."
           if kind == "g" else "Akkauntlar orasidagi bog‘lanishlar (karta/coin oqimi, referal, nomlar, vaqt) tekshirilmoqda."),
    )

    async def _job() -> None:
        try:
            async with get_session() as session:
                if kind == "g":
                    res = await GroupAuditService.run_audit(bot, session, days=7, live=True)
                else:
                    res = await UserAuditService.find_clusters(session, days=30)
                await session.commit()
            if kind == "g":
                text, kb = await _render_groups(o, "all", 1, res)
            else:
                text, kb = await _render_users(o, 1, res)
            try:
                await bot.edit_message_text(text, chat_id=chat_id, message_id=msg_id, reply_markup=kb)
            except Exception:
                await bot.send_message(chat_id, text, reply_markup=kb)
        except Exception as exc:
            logger.exception("Audit xatosi: %s", exc)
            try:
                await bot.send_message(chat_id, f"⚠️ Tekshiruvda xatolik: <code>{esc(str(exc)[:200])}</code>")
            except Exception:
                pass
        finally:
            _RUNNING.pop(key, None)

    task = asyncio.create_task(_job())
    _BG.add(task)
    task.add_done_callback(_BG.discard)


# ------------------------------------------------------------------ GURUHLAR
async def _render_groups(o: int, flt: str, page: int, res: dict):
    rows = res.get("rows", [])
    red = [r for r in rows if r["score"] >= 60]
    yellow = [r for r in rows if 30 <= r["score"] < 60]
    green = [r for r in rows if r["score"] < 30]
    shown = {"all": rows, "red": red, "yellow": yellow, "green": green}.get(flt, rows)
    pages = max(1, -(-len(shown) // PAGE))
    page = min(max(1, page), pages)
    chunk = shown[(page - 1) * PAGE: page * PAGE]
    track = int(res.get("tracking_days", 0))
    lines = [
        "🔍 <b>GURUHLAR TEKSHIRUVI</b> (faqat faol guruhlar)\n━━━━━━━━━━━━━━━",
        f"🕒 {_ago(res.get('at'))} · oxirgi {res.get('days', 7)} kun",
        f"Jami: <b>{len(rows)}</b> · 🔴 {len(red)} · 🟡 {len(yellow)} · 🟢 {len(green)}",
    ]
    if track < 3:
        lines.append(
            f"\n📉 Faollik ma’lumoti hali <b>{track}</b> kunlik. Yozuvchilar bo‘yicha xulosa 3 kundan keyin aniqroq bo‘ladi "
            "(bot guruhda ADMIN bo‘lishi kerak, aks holda oddiy xabarlarni ko‘rmaydi)."
        )
    lines.append("\n<i>✍️ yozuvchi · 🤖 botdan foydalanuvchi · 🎴 olingan karta</i>")
    b = InlineKeyboardBuilder()
    flt_btns = [("all", "Hammasi"), ("red", "🔴"), ("yellow", "🟡"), ("green", "🟢")]
    b.row(*[
        InlineKeyboardButton(text=("✅ " if flt == k else "") + lbl, callback_data=_cb(o, "g_list", ext=k, p=1))
        for k, lbl in flt_btns
    ])
    for r in chunk:
        b.row(
            InlineKeyboardButton(
                text=f"{r['emoji']} {r['score']} · {r['title'][:20]} · 👥{r['members']} ✍️{r['writers_7d']} 🤖{r['bot_users']}"[:60],
                callback_data=_cb(o, "g_det", tid=r["gid"], ext=flt, p=page),
            )
        )
    if pages > 1:
        nav = []
        if page > 1:
            nav.append(InlineKeyboardButton(text="⬅️", callback_data=_cb(o, "g_list", ext=flt, p=page - 1)))
        nav.append(InlineKeyboardButton(text=f"{page}/{pages}", callback_data=_cb(o, "g_list", ext=flt, p=page)))
        if page < pages:
            nav.append(InlineKeyboardButton(text="➡️", callback_data=_cb(o, "g_list", ext=flt, p=page + 1)))
        b.row(*nav)
    b.row(InlineKeyboardButton(text="🔄 Qayta tekshirish (jonli)", callback_data=_cb(o, "g_run")))
    _footer(b, o)
    return "\n".join(lines)[:4000], b.as_markup()


async def _render_group_detail(o: int, gid: int, flt: str, page: int, res: dict):
    row = next((r for r in res.get("rows", []) if r["gid"] == gid), None)
    if row is None:
        return None, None
    lines = [
        f"{row['emoji']} <b>{esc(row['title'])}</b> — {esc(row['label'])} ({row['score']}/100)\n━━━━━━━━━━━━━━━",
        f"🆔 <code>{row['chat_id']}</code>" + (f" · @{esc(row['username'])}" if row.get("username") else ""),
        f"👥 A’zolar (botlarsiz): <b>{fmt_coins(row['members'])}</b>"
        + (f" (jami {fmt_coins(row['members_total'])})" if row.get("members_total") else ""),
        f"✍️ Yozuvchilar: bugun <b>{row['writers_1d']}</b> · 7 kunda <b>{row['writers_7d']}</b> · kuniga ~{row['msgs_per_day']} xabar",
        f"🤖 Botdan foydalanganlar (7 kun): <b>{row['bot_users']}</b>",
        f"🎴 Tashlangan: <b>{row['drops']}</b> · olingan: <b>{row['claimed']}</b> · olganlar: <b>{row['claimers']}</b> kishi"
        + (f" · eng faoli {int(row['top_share'] * 100)}%" if row["claimed"] else ""),
    ]
    cw = row.get("can_write")
    if cw is not None:
        lines.append("✏️ A’zolar yozishi: " + ("✅ ruxsat bor" if cw else "🚫 TAQIQLANGAN"))
    if not row.get("have_data"):
        lines.append("📉 Faollik ma’lumoti hali yetarli emas (kamida 2 kun kerak).")
    if row["reasons"]:
        lines.append("\n<b>Shubha belgilari:</b>")
        lines += [f"• {esc(x)}" for x in row["reasons"]]
    else:
        lines.append("\n✅ Shubhali belgi topilmadi.")
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="📅 Drop jadvali / boshqaruv", callback_data=AdminCb(owner_id=o, section="schedule", action="group_view", target_id=gid).pack()))
    if row.get("added_by"):
        b.row(InlineKeyboardButton(text="👤 Qo‘shgan foydalanuvchi", callback_data=AdminCb(owner_id=o, section="users", action="detail", target_id=int(row["added_by"])).pack()))
    b.row(InlineKeyboardButton(text="⬅️ Ro‘yxat", callback_data=_cb(o, "g_list", ext=flt, p=page)))
    return "\n".join(lines)[:4000], b.as_markup()


# ------------------------------------------------------------------ FOYDALANUVCHILAR
async def _render_users(o: int, page: int, res: dict):
    cl = res.get("clusters", [])
    pages = max(1, -(-len(cl) // PAGE))
    page = min(max(1, page), pages)
    chunk = list(enumerate(cl))[(page - 1) * PAGE: page * PAGE]
    lines = [
        "🕵️ <b>KO‘P AKKAUNT TEKSHIRUVI</b>\n━━━━━━━━━━━━━━━",
        f"🕒 {_ago(res.get('at'))} · oxirgi {res.get('days', 30)} kun · tekshirildi: <b>{res.get('scanned', 0)}</b> akkaunt",
        f"Topilgan guruhlar: <b>{len(cl)}</b> · shubhali akkauntlar: <b>{res.get('accounts_flagged', 0)}</b>",
        "\n<i>Telegram telefon/IP/qurilmani bermaydi, shuning uchun bu XATTI-HARAKAT dalillari: karta/coin oqimi, "
        "referal zanjiri, bir vaqtda ochilgan va o‘xshash nomli akkauntlar, bir vaqtda kunlik bonus olish. "
        "Bu isbot emas — tekshirish uchun shubhali ro‘yxat.</i>",
    ]
    if not cl:
        lines.append("\n✅ Hozircha shubhali akkaunt guruhlari topilmadi.")
    b = InlineKeyboardBuilder()
    for idx, c in chunk:
        names = ", ".join(m["name"] for m in c["members"][:2])
        b.row(
            InlineKeyboardButton(
                text=f"👥{c['size']} · 🎴{c['cards']} · {names}"[:60],
                callback_data=_cb(o, "u_det", tid=idx, p=page),
            )
        )
    if pages > 1:
        nav = []
        if page > 1:
            nav.append(InlineKeyboardButton(text="⬅️", callback_data=_cb(o, "u_list", p=page - 1)))
        nav.append(InlineKeyboardButton(text=f"{page}/{pages}", callback_data=_cb(o, "u_list", p=page)))
        if page < pages:
            nav.append(InlineKeyboardButton(text="➡️", callback_data=_cb(o, "u_list", p=page + 1)))
        b.row(*nav)
    b.row(InlineKeyboardButton(text="🔄 Qayta tekshirish", callback_data=_cb(o, "u_run")))
    _footer(b, o)
    return "\n".join(lines)[:4000], b.as_markup()


async def _render_cluster(o: int, idx: int, page: int, res: dict):
    cl = res.get("clusters", [])
    if not (0 <= idx < len(cl)):
        return None, None
    c = cl[idx]
    lines = [
        f"🕵️ <b>Bog‘langan akkauntlar: {c['size']} ta</b> · jami kartalar: {c['cards']}\n━━━━━━━━━━━━━━━",
    ]
    for m in c["members"]:
        flag = " 🚫" if m.get("banned") else ""
        lines.append(f"• {esc(m['name'])}{flag} · <code>{m['tg']}</code> · 🎴{m['cards']} · 🪙{fmt_coins(m['coins'])} · {_ago(m['created'])}")
    lines.append("\n<b>Dalillar:</b>")
    lines += [f"• {esc(x)}" for x in c["evidence"]]
    b = InlineKeyboardBuilder()
    for m in c["members"][:10]:
        b.row(InlineKeyboardButton(text=f"👤 {m['name']}"[:60], callback_data=AdminCb(owner_id=o, section="users", action="detail", target_id=int(m["id"])).pack()))
    b.row(InlineKeyboardButton(text="⬅️ Ro‘yxat", callback_data=_cb(o, "u_list", p=page)))
    return "\n".join(lines)[:4000], b.as_markup()


# ------------------------------------------------------------------ ROUTER
@router.callback_query(AdmV2Cb.filter(F.sec == SEC))
async def cb_audit(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "security"):
        return
    await state.clear()
    o = callback.from_user.id
    act, tid, ext, page = callback_data.act, callback_data.tid, callback_data.ext, max(1, callback_data.p)

    if act == "g_run":
        await _run_in_background(callback, "g")
        return
    if act == "u_run":
        await _run_in_background(callback, "u")
        return

    async with get_session() as session:
        gres = await GroupAuditService.get_cached(session)
        ures = await UserAuditService.get_cached(session)

    if act in ("g_list", "g_det"):
        if gres is None:
            await _run_in_background(callback, "g")
            return
        if act == "g_list":
            text, kb = await _render_groups(o, ext or "all", page, gres)
        else:
            text, kb = await _render_group_detail(o, tid, ext or "all", page, gres)
            if text is None:
                await callback.answer("Guruh topilmadi (qayta tekshiring).", show_alert=True)
                return
        await edit_or_answer(callback, text, reply_markup=kb)
        return

    if act in ("u_list", "u_det"):
        if ures is None:
            await _run_in_background(callback, "u")
            return
        if act == "u_list":
            text, kb = await _render_users(o, page, ures)
        else:
            text, kb = await _render_cluster(o, tid, page, ures)
            if text is None:
                await callback.answer("Topilmadi (qayta tekshiring).", show_alert=True)
                return
        await edit_or_answer(callback, text, reply_markup=kb)
        return

    # bosh ekran
    lines = ["🔎 <b>QATTIQ TEKSHIRUV</b>\n━━━━━━━━━━━━━━━"]
    if gres:
        rows = gres.get("rows", [])
        lines.append(
            f"🏘 Guruhlar: {_ago(gres.get('at'))} · 🔴 {sum(1 for r in rows if r['score'] >= 60)} · "
            f"🟡 {sum(1 for r in rows if 30 <= r['score'] < 60)} · 🟢 {sum(1 for r in rows if r['score'] < 30)}"
        )
    else:
        lines.append("🏘 Guruhlar: hali tekshirilmagan")
    if ures:
        lines.append(f"🕵️ Akkauntlar: {_ago(ures.get('at'))} · {len(ures.get('clusters', []))} ta shubhali guruh")
    else:
        lines.append("🕵️ Akkauntlar: hali tekshirilmagan")
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="🏘 Nakrutka guruhlarni tekshirish", callback_data=_cb(o, "g_run")))
    if gres:
        b.row(InlineKeyboardButton(text="📋 Oxirgi guruh natijalari", callback_data=_cb(o, "g_list", ext="all", p=1)))
    b.row(InlineKeyboardButton(text="🕵️ Ko‘p akkauntlarni tekshirish", callback_data=_cb(o, "u_run")))
    if ures:
        b.row(InlineKeyboardButton(text="📋 Oxirgi akkaunt natijalari", callback_data=_cb(o, "u_list", p=1)))
    b.row(
        InlineKeyboardButton(text="⬅️ ORQAGA", callback_data=AdmV2Cb(owner_id=o, sec="grp", act="v").pack()),
        InlineKeyboardButton(text="🏠 BOSH MENU", callback_data=NavCb(owner_id=o, target="home").pack()),
    )
    await edit_or_answer(callback, "\n".join(lines), reply_markup=b.as_markup())
