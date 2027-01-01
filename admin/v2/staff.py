"""ADMINLAR JAMOASI: ro'yxat, profil (kasb, daraja, XP, statistika), batafsil tarix, xabar sozlamalari,
reyting ko'rinishi, kasb tayinlash va to'xtatish/tiklash.

- Har bir admin umumiy reytingni ko'ra oladi; ko'rinish va xabar sozlamalarini faqat bosh admin boshqaradi.
- Boshqa adminlarni ko'rish/boshqarish — faqat bosh admin (ADMIN_IDS).
"""
from __future__ import annotations

import logging
import math

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from admin.filters import IsAdminFilter
from database.session import get_session
from models.card import Card
from models.user import User
from sqlalchemy import func
from utils.constants import get_rarity_meta
from models.v2_features import AdminRole
from services import admin_staff_logic as L
from services.admin_staff_service import AdminNotifier, AdminStaffService, is_owner_id
from services.community_service import CommunityService
from sqlalchemy import select
from utils.callback_data import AdminCb, AdmV2Cb
from utils.formatting import esc, sfx
from utils.tg_helpers import edit_or_answer, is_super_admin
from utils.timeutils import fmt_tashkent

logger = logging.getLogger(__name__)
router = Router(name="admin_v2_staff")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())

SEC = "staff"
PER_PAGE = 8
MEDALS = ("🥇", "🥈", "🥉")


def _cb(owner: int, act: str, tid: int = 0, ext: str = "", p: int = 1) -> str:
    return AdmV2Cb(owner_id=owner, sec=SEC, act=act, tid=tid, ext=ext, p=p).pack()


def _btn(text: str, owner: int, act: str, tid: int = 0, ext: str = "", p: int = 1) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text[:60], callback_data=_cb(owner, act, tid, ext, p))


def _fmt_dt(dt) -> str:
    return fmt_tashkent(dt, "%d.%m.%Y %H:%M") if dt else "—"


# ───────────────────────── matnlar ─────────────────────────

async def _profile_view(session, tg_id: int, viewer: int, viewer_is_super: bool):
    """(matn, tugmalar) — admin profili."""
    user = (await session.execute(select(User).where(User.telegram_id == tg_id))).scalar_one_or_none()
    role = (await session.execute(select(AdminRole).where(AdminRole.telegram_id == tg_id))).scalar_one_or_none()
    owner = is_owner_id(tg_id)
    viewer_is_owner = is_owner_id(viewer)
    name = esc(user.display_name) if user else str(tg_id)
    uname = f" · @{esc(user.username)}" if user and user.username else ""
    me = viewer == tg_id

    if owner:
        prof, _ = await AdminStaffService.get_profile(session, tg_id)
        text = (
            "👑 <b>BOSH ADMIN</b>\n━━━━━━━━━━━━━━━\n"
            f"👤 <b>{name}</b>{uname} · <code>{tg_id}</code>\n"
            "🏷 Lavozim: <b>Bot egasi</b>\n🛡 Cheklovsiz huquq · hech qachon to‘xtatilmaydi"
            + (
                f"\n🏆 Reytingda: <b>{'ko‘rinadi' if prof.ranking_visible else 'yashirin'}</b>\n"
                if viewer_is_owner else "\n"
            )
        )
        b = InlineKeyboardBuilder()
        b.row(
            _btn("📜 Faoliyat tarixi", viewer, "hist", tg_id),
            _btn("🏆 Adminlar reytingi", viewer, "v"),
        )
        if viewer_is_owner:
            b.row(
                _btn("🔔 Xabarlar", viewer, "ntf", tg_id),
                _btn(
                    "🙈 Reytingdan yashirish" if prof.ranking_visible else "👁 Reytingda ko‘rsatish",
                    viewer,
                    "rankvis",
                    tg_id,
                ),
            )
        b.row(_btn("⬅️ Jamoa", viewer, "v") if viewer_is_super else InlineKeyboardButton(
            text="⬅️ Admin Panel", callback_data=AdminCb(owner_id=viewer, section="home").pack()))
        return text, b.as_markup()

    prof, _fresh = await AdminStaffService.get_profile(session, tg_id)
    sup_role = bool(role and role.is_super_admin)
    my_cards = int((await session.execute(select(func.count(Card.id)).where(Card.added_by == tg_id, Card.is_deleted.is_(False)))).scalar_one() or 0)
    lv, into, need = L.progress(prof.xp)
    title = L.title_for(prof.profession, lv)
    nxt_idx = next((i for i, t in enumerate(L.LEVEL_TIERS) if t > lv), None)
    nxt_txt = ""
    if nxt_idx is not None and prof.profession in L.PROFESSIONS:
        nxt_txt = f"\n🎯 Keyingi unvon: <b>{(L.PROFESSIONS.get(prof.profession) or L.PROFESSIONS['co_admin']).titles[nxt_idx]}</b> ({L.LEVEL_TIERS[nxt_idx]}-darajada)"
    stats = {k: v for k, v in (prof.stats or {}).items() if v and k in L.STAT_LABELS and k != "alerts"}
    stat_lines = [f"• {L.STAT_LABELS[k]}: <b>{v:,}</b>" for k, v in sorted(stats.items(), key=lambda kv: -kv[1])[:9]]
    perms = list(role.permissions or []) if role else []
    n_sec = sum(1 for p in perms if "." not in p)
    n_fun = sum(1 for p in perms if "." in p)
    profession_keys = list(prof.professions or [])
    if not profession_keys and prof.profession:
        profession_keys = [prof.profession]
    profession_names = " · ".join(L.profession_label(key) for key in profession_keys) if profession_keys else "Kasb belgilanmagan"
    adder = ""
    if role and role.added_by_tg_id:
        adder = f" · qo‘shgan: <code>{role.added_by_tg_id}</code>"
    enabled = sum(1 for c in L.NOTIFY_CATEGORIES if L.notify_enabled(c, prof.notify, sup_role))
    if prof.is_suspended:
        status = f"⏸ <b>To‘xtatilgan</b>\n📝 {esc(prof.suspended_reason or '—')}\n🕒 {_fmt_dt(prof.suspended_at)}"
    else:
        status = "🟢 Faol"
    text = (
        f"{title}\n━━━━━━━━━━━━━━━\n"
        f"👤 <b>{name}</b>{uname} · <code>{tg_id}</code>\n"
        f"🏷 Kasblar: <b>{esc(profession_names)}</b>"
        + (f"\n📌 Lavozim: {esc(role.role_name)}{' · 👑 Super' if sup_role else ''}" if role else "")
        + f"\n\n⭐ Daraja <b>{lv}</b> · <b>{int(prof.xp):,}</b> XP\n"
        f"{L.xp_bar(into, need)} {into:,}/{need:,}{nxt_txt}\n\n"
        "📊 <b>Faoliyati</b>\n" + ("\n".join(stat_lines) if stat_lines else "• Hali faoliyat yo‘q") + "\n"
        f"🎴 Hozir botda uning kartalari: <b>{my_cards:,}</b> ta\n\n"
        f"🕒 Oxirgi faollik: <b>{_fmt_dt(prof.last_action_at)}</b>\n"
        f"📅 Qo‘shilgan: <b>{_fmt_dt(role.created_at if role else None)}</b>{adder}\n"
        f"🔐 Ruxsat: <b>{n_sec}</b> bo‘lim · <b>{n_fun}</b> funksiya\n"
        + (
            f"🔔 Xabar toifalari: <b>{enabled}/{len(L.NOTIFY_CATEGORIES)}</b> yoqiq\n"
            f"🏆 Reytingda: <b>{'ko‘rinadi' if prof.ranking_visible else 'yashirin'}</b>\n"
            if viewer_is_owner else ""
        )
        + f"🚨 Xavf hodisalari: <b>{int(prof.risk_events or 0)}</b>\n"
        f"🛡 Holat: {status}"
    )
    b = InlineKeyboardBuilder()
    if not viewer_is_owner:
        if me:
            b.row(_btn("📖 Qo‘llanma (oddiy tushuntirish)", viewer, "guide"))
        b.row(_btn(f"🎴 Qo‘shgan kartalarim ({my_cards})" if me else f"🎴 Qo‘shgan kartalari ({my_cards})", viewer, "mycards", tg_id))
        b.row(
            _btn("📜 Tarixim" if me else "📜 Faoliyat tarixi", viewer, "hist", tg_id),
            _btn("🏆 Reyting", viewer, "v"),
        )
        b.row(InlineKeyboardButton(text="⬅️ Admin Panel", callback_data=AdminCb(owner_id=viewer, section="home").pack()))
    else:
        b.row(_btn(f"🎴 Qo‘shgan kartalari ({my_cards})", viewer, "mycards", tg_id))
        b.row(_btn("📜 To‘liq tarix", viewer, "hist", tg_id), _btn("🚨 Xavfli harakatlar", viewer, "hist", tg_id, "danger"))
        b.row(_btn("🏷 Kasbni o‘zgartirish", viewer, "prof", tg_id),
              InlineKeyboardButton(text="🔐 Ruxsatlar (funksiyalar)",
                                   callback_data=AdmV2Cb(owner_id=viewer, sec="admins", act="edit_p", tid=tg_id).pack()))
        b.row(_btn("🔔 Xabarlar", viewer, "ntf", tg_id),
              _btn("▶️ Tiklash" if prof.is_suspended else "⏸ To‘xtatish", viewer, "susask", tg_id))
        b.row(
            _btn("🙈 Reytingdan yashirish" if prof.ranking_visible else "👁 Reytingda ko‘rsatish", viewer, "rankvis", tg_id),
            _btn("🗑 Adminlikdan olish", viewer, "delask", tg_id),
        )
        b.row(_btn("⬅️ Jamoa", viewer, "v"))
    return text, b.as_markup()


async def _roster_view(owner: int):
    async with get_session() as session:
        rows = await AdminStaffService.roster(session)
    viewer_is_owner = is_owner_id(owner)
    ranked = sorted(
        (row for row in rows if row["ranking_visible"]),
        key=lambda row: (-row["xp"], row["name"].lower(), row["tg"]),
    )
    rank_by_tg = {row["tg"]: index + 1 for index, row in enumerate(ranked)}
    hidden = [row for row in rows if not row["ranking_visible"]]
    display_rows = ranked + hidden if viewer_is_owner else ranked
    heading = "🏆 <b>ADMINLAR REYTINGI</b>"
    count = (
        f"Jami admin: <b>{len(rows)}</b> · Reytingda: <b>{len(ranked)}</b>\n"
        if viewer_is_owner else f"Reytingda: <b>{len(ranked)}</b> ta admin\n"
    )
    lines = [heading, "━━━━━━━━━━━━━━━", count]
    b = InlineKeyboardBuilder()
    for r in display_rows:
        title = "👑 Bot egasi" if r["owner"] else L.title_for(r["profession"], r["level"])
        flags = (" ⏸" if r["suspended"] else "") + (" 🚨" if r["risk"] else "") if viewer_is_owner else ""
        if not r["ranking_visible"]:
            lines.append(
                f"🙈 <b>{esc(r['name'])}</b>{flags} — Reytingda yashirin · {title} · "
                f"Lvl <b>{r['level']}</b> · ⭐ {r['xp']:,} XP"
            )
            if viewer_is_owner:
                b.row(_btn(f"🙈 {r['name'][:26]} · yashirin", owner, "det", r["tg"]))
            continue
        rank = rank_by_tg[r["tg"]]
        medal = MEDALS[rank - 1] if rank <= len(MEDALS) else f"{rank}."
        cards = r["stats"].get("cards_added", 0)
        lines.append(
            f"{medal} <b>{esc(r['name'])}</b>{flags}\n   {title} · Lvl <b>{r['level']}</b> · ⭐ {r['xp']:,} XP"
            + (f" · 🎴 {cards:,} karta" if cards else "")
        )
        if viewer_is_owner:
            b.row(_btn(f"{rank}. {r['name'][:32]} · Lvl {r['level']}", owner, "det", r["tg"]))
    if viewer_is_owner:
        b.row(
            InlineKeyboardButton(text="➕ Admin qo‘shish", callback_data=AdmV2Cb(owner_id=owner, sec="admins", act="add_pick", p=1).pack()),
            InlineKeyboardButton(text="📋 Umumiy jurnal", callback_data=AdmV2Cb(owner_id=owner, sec="logs", act="v").pack()),
        )
    b.row(InlineKeyboardButton(text="⬅️ Admin Panel", callback_data=AdminCb(owner_id=owner, section="home").pack()))
    lines.append("\n💡 <i>XP: karta qo‘shish, murojaatga javob, ban va boshqa ishlar uchun beriladi.</i>")
    return "\n".join(lines)[:4000], b.as_markup()


async def _history_view(owner: int, tg_id: int, flt: str, page: int):
    async with get_session() as session:
        rows, total = await AdminStaffService.history(session, tg_id, flt, page, PER_PAGE)
        name = await AdminStaffService.display_name(session, tg_id)
    label = L.HISTORY_FILTERS.get(flt, L.HISTORY_FILTERS["all"])[0]
    pages = max(1, math.ceil(total / PER_PAGE))
    lines = [f"📜 <b>{esc(name)} — TARIX</b> · {esc(label)}", f"Jami: <b>{total}</b> · sahifa {page}/{pages}", "━━━━━━━━━━━━━━━"]
    # Kartalar nomi bir so'rovda olinadi (tarixda «Gojo» ko'rinsin, faqat raqam emas)
    names: dict = {}
    ids = [int(r.target_id) for r in rows if r.target_type == "card" and str(r.target_id or "").isdigit()]
    if ids:
        async with get_session() as session:
            for cid, cname, ccode in (await session.execute(select(Card.id, Card.character_name, Card.card_code).where(Card.id.in_(ids)))).all():
                names[int(cid)] = (cname, ccode)
    for r in rows:
        det = dict(r.details) if isinstance(r.details, dict) else {}
        if r.target_type == "card" and str(r.target_id or "").isdigit() and int(r.target_id) in names and not det.get("character"):
            det["character"], det["code"] = names[int(r.target_id)]
        lines.append(f"<code>{fmt_tashkent(r.created_at, '%d.%m %H:%M')}</code> {esc(L.describe_action(r.action_type, r.target_type, r.target_id, det))}")
    if not rows:
        lines.append("📭 Bu bo‘limda harakat yo‘q.")
    b = InlineKeyboardBuilder()
    b.row(*[_btn(("✅ " if k == flt else "") + v[0], owner, "hist", tg_id, k) for k, v in L.HISTORY_FILTERS.items()][:3])
    b.row(*[_btn(("✅ " if k == flt else "") + v[0], owner, "hist", tg_id, k) for k, v in L.HISTORY_FILTERS.items()][3:])
    nav = []
    if page > 1:
        nav.append(_btn("⬅️", owner, "hist", tg_id, flt, page - 1))
    nav.append(_btn(f"{page}/{pages}", owner, "hist", tg_id, flt, page))
    if page < pages:
        nav.append(_btn("➡️", owner, "hist", tg_id, flt, page + 1))
    b.row(*nav)
    b.row(_btn("⬅️ Profilga", owner, "det" if owner != tg_id else "me", tg_id))
    return "\n".join(lines)[:4000], b.as_markup()


async def _notify_view(owner: int, tg_id: int):
    async with get_session() as session:
        prof, _ = await AdminStaffService.get_profile(session, tg_id)
        role = (await session.execute(select(AdminRole).where(AdminRole.telegram_id == tg_id))).scalar_one_or_none()
        name = await AdminStaffService.display_name(session, tg_id)
        await session.commit()
        prefs = dict(prof.notify or {})
    sup = is_owner_id(tg_id) or bool(role and role.is_super_admin)
    lines = [f"🔔 <b>XABAR SOZLAMALARI</b> — {esc(name)}", "━━━━━━━━━━━━━━━",
             "Bu admin qaysi xabarlarni olishini faqat bosh admin belgilaydi.\n"]
    b = InlineKeyboardBuilder()
    for key, cat in L.NOTIFY_CATEGORIES.items():
        on = L.notify_enabled(key, prefs, sup)
        locked = cat.locked_super and sup
        lines.append(f"{'✅' if on else '⬜'} {cat.label}\n   <i>{cat.desc}</i>")
        b.row(_btn(f"{'🔒' if locked else ('✅' if on else '⬜')} {cat.label}", owner, "ntg", tg_id, key))
    b.row(_btn("⬅️ Profilga", owner, "det" if owner != tg_id else "me", tg_id))
    return "\n".join(lines)[:4000], b.as_markup()


async def _prof_pick_view(owner: int, tg_id: int):
    async with get_session() as session:
        prof, _ = await AdminStaffService.get_profile(session, tg_id)
    selected = set(prof.professions or ([prof.profession] if prof and prof.profession else []))
    lines = ["🏷 <b>BIR NECHA KASB TANLASH</b>", "━━━━━━━━━━━━━━━",
             "Bir nechta kasb tanlansa, ularning ruxsatlari birlashtiriladi.\n"]
    b = InlineKeyboardBuilder()
    for p in L.PROFESSIONS.values():
        mark = "✅ " if p.key in selected else ""
        lines.append(f"{mark}{p.emoji} <b>{p.name}</b> — {p.desc}")
        b.row(_btn(f"{mark}{p.emoji} {p.name}", owner, "setprof", tg_id, p.key))
    b.row(_btn("⬅️ Profilga", owner, "det", tg_id))
    return "\n".join(lines)[:4000], b.as_markup()


def _confirm_kb(owner: int, tg_id: int, yes_act: str, yes_text: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[_btn(yes_text, owner, yes_act, tg_id), _btn("❌ Bekor", owner, "det", tg_id)]])


async def _mycards_view(owner: int, tg_id: int, page: int, flt: str):
    """Admin qo'shgan kartalar: ochish → tahrirlash / o'chirish / holat."""
    deleted = flt == "deleted"
    async with get_session() as session:
        name = await AdminStaffService.display_name(session, tg_id)
        base = [Card.added_by == tg_id, Card.is_deleted.is_(deleted)]
        total = int((await session.execute(select(func.count(Card.id)).where(*base))).scalar_one() or 0)
        pages = max(1, math.ceil(total / PER_PAGE))
        page = max(1, min(page, pages))
        cards = (await session.execute(select(Card).where(*base).order_by(Card.id.desc()).offset((page - 1) * PER_PAGE).limit(PER_PAGE))).scalars().all()
        n_del = int((await session.execute(select(func.count(Card.id)).where(Card.added_by == tg_id, Card.is_deleted.is_(True)))).scalar_one() or 0)
    title = "O‘CHIRILGAN" if deleted else "QO‘SHGAN"
    lines = [f"🎴 <b>{esc(name)} — {title} KARTALARI</b>", f"Jami: <b>{total}</b> · sahifa {page}/{pages}", "━━━━━━━━━━━━━━━",
             "Kartani bossangiz tahrirlash, o‘chirish va holat oynasi ochiladi.\n"]
    b = InlineKeyboardBuilder()
    for c in cards:
        emoji = "🎯" if c.event_category_id else get_rarity_meta(c.rarity).emoji
        lines.append(f"{emoji} <b>{esc(c.character_name)}</b>{sfx(esc(c.anime_name))} · <code>{esc(c.card_code)}</code> · {fmt_tashkent(c.created_at, '%d.%m.%Y')}")
        b.row(InlineKeyboardButton(text=f"{emoji} {c.character_name[:22]} · {c.card_code}"[:60],
                                   callback_data=AdmV2Cb(owner_id=owner, sec="cards", act="card_det", tid=c.id).pack()))
    if not cards:
        lines.append("📭 Bu bo‘limda karta yo‘q.")
    nav = []
    if page > 1:
        nav.append(_btn("⬅️", owner, "mycards", tg_id, flt, page - 1))
    nav.append(_btn(f"{page}/{pages}", owner, "mycards", tg_id, flt, page))
    if page < pages:
        nav.append(_btn("➡️", owner, "mycards", tg_id, flt, page + 1))
    b.row(*nav)
    b.row(_btn("🟢 Faol kartalar" if deleted else f"🗑 O‘chirilgan ({n_del})", owner, "mycards", tg_id, "" if deleted else "deleted"))
    b.row(_btn("⬅️ Profilga", owner, "det" if owner != tg_id else "me", tg_id))
    return "\n".join(lines)[:4000], b.as_markup()


# ───────────────────────── handler ─────────────────────────

@router.callback_query(AdmV2Cb.filter(F.sec == SEC))
async def cb_staff(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    await state.clear()
    me = callback.from_user.id
    sup = is_super_admin(callback.from_user)
    act, tid, ext, page = callback_data.act, callback_data.tid or me, callback_data.ext, max(1, callback_data.p)

    # Boshqa adminlarga tegishli amallar faqat bosh admin uchun; o'zi uchun hamma ruxsat etilgan
    own_ok = {"me", "hist", "mycards", "guide"}
    if act in ("ntf", "ntg", "rankvis") and not is_owner_id(me):
        await callback.answer("⛔ Bu sozlamalarni faqat bosh admin o‘zgartira oladi.", show_alert=True)
        return
    if tid != me and not sup:
        await callback.answer("⛔ Boshqa adminning ma’lumotini faqat bosh admin ko‘ra oladi.", show_alert=True)
        return
    if act not in own_ok and act not in ("v",) and not sup:
        await callback.answer("⛔ Bu amal faqat bosh admin uchun.", show_alert=True)
        return

    if act == "v":
        text, kb = await _roster_view(me)
        await edit_or_answer(callback, text, reply_markup=kb)
        return

    if act in ("me", "det"):
        async with get_session() as session:
            text, kb = await _profile_view(session, tid if act == "det" else me, me, sup)
            await session.commit()
        await edit_or_answer(callback, text, reply_markup=kb)
        return

    if act == "guide":
        async with get_session() as session:
            profile, _ = await AdminStaffService.get_profile(session, me)
            keys = [k for k in (profile.professions or ([profile.profession] if profile.profession else [])) if k in L.PROFESSIONS]
            await session.commit()
        text = "\n\n".join(L.profession_guide(k) for k in keys) or L.profession_guide(None)
        b = InlineKeyboardBuilder()
        b.row(_btn("⬅️ Profilim", me, "me"))
        await edit_or_answer(callback, text[:4000], reply_markup=b.as_markup())
        return

    if act == "mycards":
        text, kb = await _mycards_view(me, tid, page, ext)
        await edit_or_answer(callback, text, reply_markup=kb)
        return

    if act == "hist":
        text, kb = await _history_view(me, tid, ext if ext in L.HISTORY_FILTERS else "all", page)
        await edit_or_answer(callback, text, reply_markup=kb)
        return

    if act in ("ntf", "ntg"):
        if act == "ntg":
            async with get_session() as session:
                new = await AdminStaffService.toggle_notify(session, tid, ext)
                await session.commit()
            await callback.answer("✅ Yoqildi" if new else "⬜ O‘chirildi")
            text, kb = await _notify_view(me, tid)
            await edit_or_answer(callback, text, reply_markup=kb, answer=False)
            return
        text, kb = await _notify_view(me, tid)
        await edit_or_answer(callback, text, reply_markup=kb)
        return

    if act == "rankvis":
        async with get_session() as session:
            prof, _ = await AdminStaffService.get_profile(session, tid)
            prof.ranking_visible = not bool(prof.ranking_visible)
            visible = bool(prof.ranking_visible)
            await CommunityService.log_audit(
                session,
                me,
                "admin_ranking_visibility",
                "admin",
                str(tid),
                details={"visible": visible},
            )
            await session.commit()
        await callback.answer("🏆 Reytingda ko‘rinadi" if visible else "🙈 Reytingda yashirin")
        async with get_session() as session:
            text, kb = await _profile_view(session, tid, me, sup)
            await session.commit()
        await edit_or_answer(callback, text, reply_markup=kb, answer=False)
        return

    if act == "prof":
        text, kb = await _prof_pick_view(me, tid)
        await edit_or_answer(callback, text, reply_markup=kb)
        return

    if act == "setprof":
        prof = L.PROFESSIONS.get(ext)
        if prof is None or is_owner_id(tid):
            await callback.answer("Kasbni o‘zgartirib bo‘lmaydi.", show_alert=True)
            return
        async with get_session() as session:
            role = (await session.execute(select(AdminRole).where(AdminRole.telegram_id == tid))).scalar_one_or_none()
            if role is None:
                await callback.answer("Admin topilmadi.", show_alert=True)
                return
            if role.is_super_admin:
                await callback.answer("Super admin ruxsatlari kasb bilan o‘zgarmaydi.", show_alert=True)
                return
            profile, _ = await AdminStaffService.get_profile(session, tid)
            selected = [k for k in (profile.professions or ([profile.profession] if profile.profession else [])) if k in L.PROFESSIONS]
            previous = list(selected)
            if prof.key in selected:
                selected.remove(prof.key)
            else:
                selected.append(prof.key)
            await AdminStaffService.set_professions(session, tid, selected)
            union_perms = L.perms_after_change(role.permissions, previous, selected)
            await CommunityService.upsert_admin_role(
                session,
                tid,
                " · ".join(f"{L.PROFESSIONS[key].emoji} {L.PROFESSIONS[key].name}" for key in selected) or "Moderator",
                union_perms,
                me,
                is_super=False,
                username=role.username,
            )
            await CommunityService.log_audit(session, me, "upsert_admin", "admin", str(tid),
                                             new_value={"professions": selected, "perms": union_perms})
            await session.commit()
        CommunityService.clear_admin_cache()
        AdminNotifier.invalidate()
        if prof.key in selected:
            try:
                await callback.bot.send_message(tid, L.profession_guide(prof.key))
            except Exception as exc:
                logger.debug("Qo'llanmani yuborib bo'lmadi (%s): %s", tid, exc)
        await callback.answer(f"✅ Kasblar yangilandi: {prof.name}.", show_alert=True)
        async with get_session() as session:
            text, kb = await _profile_view(session, tid, me, sup)
            await session.commit()
        text2, kb2 = await _prof_pick_view(me, tid)
        await edit_or_answer(callback, text2, reply_markup=kb2, answer=False)
        return

    if act == "susask":
        async with get_session() as session:
            prof, _ = await AdminStaffService.get_profile(session, tid)
            await session.commit()
            suspended = bool(prof.is_suspended)
        txt = ("▶️ <b>Adminni tiklaysizmi?</b>\nU yana o‘z ruxsatlari doirasida ishlay oladi." if suspended else
               "⏸ <b>Adminni to‘xtatasizmi?</b>\nU qaytarib yoqilguncha hech qanday admin amalini bajara olmaydi.")
        await edit_or_answer(callback, txt, reply_markup=_confirm_kb(me, tid, "sus", "✅ Ha"))
        return

    if act == "sus":
        async with get_session() as session:
            prof, _ = await AdminStaffService.get_profile(session, tid)
            ok, msg = await AdminStaffService.set_suspended(session, tid, not prof.is_suspended, me)
            await session.commit()
        await callback.answer(msg, show_alert=True)
        async with get_session() as session:
            text, kb = await _profile_view(session, tid, me, sup)
            await session.commit()
        await edit_or_answer(callback, text, reply_markup=kb, answer=False)
        return

    if act == "delask":
        if is_owner_id(tid):
            await callback.answer("Bosh adminni olib bo‘lmaydi.", show_alert=True)
            return
        await edit_or_answer(
            callback,
            "🗑 <b>Adminlikdan olasizmi?</b>\nAdmin barcha huquqlarini yo‘qotadi. Faoliyat tarixi saqlanib qoladi.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Ha, olish", callback_data=AdmV2Cb(owner_id=me, sec="admins", act="del", tid=tid).pack()),
                _btn("❌ Bekor", me, "det", tid),
            ]]),
        )
        return

    await callback.answer()
