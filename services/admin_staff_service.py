"""Adminlar jamoasi: profil, XP/daraja, xavfsizlik nazorati (avto-to'xtatish) va markaziy xabar yuborish.

Bosh admin (ADMIN_IDS) — egasi: unga XP/ogohlantirish qo'llanmaydi, u hech qachon to'xtatilmaydi.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

from aiogram.exceptions import TelegramRetryAfter
from sqlalchemy import func, select

from config.settings import get_settings
from models.admin import AdminAction, AdminProfile
from models.base import ensure_utc, utcnow
from models.user import User
from models.v2_features import AdminRole
from services import admin_staff_logic as L

logger = logging.getLogger(__name__)

ALERT_REPEAT_SEC = 600   # bir xil qoida bo'yicha ogohlantirishni 10 daqiqada 1 martadan ko'p yubormaymiz


def is_owner_id(tg_id: Optional[int], username: Optional[str] = None) -> bool:
    """Asosiy bosh admin (env) — egasi."""
    s = get_settings()
    if tg_id is not None and tg_id in s.admin_ids:
        return True
    return bool(username and username.lstrip("@").lower() in s.admin_usernames)


def _bot():
    try:
        from services.hub_service import HubService

        return HubService.get_bot()
    except Exception:  # pragma: no cover
        return None


def _spawn(coro) -> None:
    """Fon vazifasi (xabar yuborish) — asosiy amalni sekinlashtirmaydi va xatosi uni buzmaydi."""
    try:
        task = asyncio.get_running_loop().create_task(coro)
        task.add_done_callback(lambda t: t.exception() and logger.debug("fon vazifasi xatosi: %s", t.exception()))
    except RuntimeError:  # pragma: no cover
        coro.close()


# ───────────────────────── XABAR YUBORISH (markaziy) ─────────────────────────

class AdminNotifier:
    """Adminlarga xabar yuboruvchi yagona nuqta. Xabar sozlamalarini faqat bosh admin boshqaradi.

    Standart: faqat zarur toifalar (xavfsizlik, xatolik, murojaat...) yoqiq; ma'lumot beruvchi
    xabarlar (drop jadvali, guruh qo'shildi...) hamma uchun O'CHIQ.
    """

    _DIR: Optional[Tuple[float, List[Dict[str, Any]]]] = None
    _TTL = 30.0

    @staticmethod
    def invalidate() -> None:
        AdminNotifier._DIR = None

    @staticmethod
    async def _directory() -> List[Dict[str, Any]]:
        hit = AdminNotifier._DIR
        if hit is not None and time.monotonic() - hit[0] < AdminNotifier._TTL:
            return hit[1]
        from database.session import get_session

        async with get_session() as session:
            roles = (await session.execute(select(AdminRole).where(AdminRole.is_active.is_(True)))).scalars().all()
            profiles = {
                p.telegram_id: p for p in (await session.execute(select(AdminProfile))).scalars().all()
            }
        env = {int(x) for x in get_settings().admin_ids if x}
        entries: Dict[int, Dict[str, Any]] = {}
        for tg in env:
            p = profiles.get(tg)
            entries[tg] = {"tg": tg, "super": True, "perms": set(), "prefs": dict(p.notify or {}) if p else {}, "susp": False}
        for r in roles:
            tg = int(r.telegram_id)
            p = profiles.get(tg)
            sup = bool(r.is_super_admin) or tg in env
            entries[tg] = {
                "tg": tg, "super": sup, "perms": {str(x) for x in (r.permissions or [])},
                "prefs": dict(p.notify or {}) if p else {}, "susp": bool(p.is_suspended) if p else False,
            }
        data = list(entries.values())
        AdminNotifier._DIR = (time.monotonic(), data)
        return data

    @staticmethod
    async def recipients(category: str, section: Optional[str] = None, exclude: Optional[int] = None) -> List[int]:
        """Shu toifadagi xabarni olishni xohlagan adminlar (to'xtatilganlar va ruxsati yo'qlar chiqarib tashlanadi)."""
        from admin.permissions import perm_ok

        out: List[int] = []
        for e in await AdminNotifier._directory():
            if e["susp"] or e["tg"] == exclude:
                continue
            if not L.notify_enabled(category, e["prefs"], e["super"]):
                continue
            if section and not e["super"] and not perm_ok(e["perms"], section):
                continue
            out.append(e["tg"])
        return sorted(out)

    @staticmethod
    async def send(
        bot,
        category: str,
        text: str,
        *,
        markup_factory: Optional[Callable[[int], Any]] = None,
        section: Optional[str] = None,
        exclude: Optional[int] = None,
        **kwargs: Any,
    ) -> int:
        """Matnli xabarni toifaga obuna bo'lgan adminlarga yuboradi. Yuborilganlar sonini qaytaradi."""
        sent = 0
        for aid in await AdminNotifier.recipients(category, section, exclude):
            markup = markup_factory(aid) if markup_factory else None
            for attempt in range(2):
                try:
                    await bot.send_message(aid, text, reply_markup=markup, **kwargs)
                    sent += 1
                    break
                except TelegramRetryAfter as exc:
                    await asyncio.sleep(float(exc.retry_after) + 0.3)
                except Exception as exc:
                    logger.debug("admin xabari yuborilmadi (%s, %s): %s", aid, category, exc)
                    break
            await asyncio.sleep(0.03)
        return sent

    @staticmethod
    async def security_alert(
        *, admin_tg_id: int, name: str, profession: Optional[str], rule_label: str, detail: str, suspended: bool,
    ) -> None:
        from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

        from utils.callback_data import AdmV2Cb
        from utils.formatting import esc

        bot = _bot()
        if bot is None:
            return
        head = "🚨 <b>XAVFLI HARAKAT ANIQLANDI!</b>"
        text = (
            f"{head}\n━━━━━━━━━━━━━━━\n"
            f"👤 Admin: <b>{esc(name)}</b> (<code>{admin_tg_id}</code>)\n"
            f"🏷 Kasb: {esc(L.profession_label(profession))}\n"
            f"⚠️ Sabab: <b>{esc(rule_label)}</b>\n"
            f"📊 {esc(detail)}\n\n"
            + ("⏸ <b>Admin avtomatik to‘xtatildi</b> — hozircha hech qanday admin amalini bajara olmaydi.\n"
               "Tekshirib, «Tiklash» tugmasi bilan qayta yoqishingiz mumkin."
               if suspended else "👀 Tekshirib ko‘ring. Kerak bo‘lsa «To‘xtatish» tugmasini bosing.")
        )

        def markup(aid: int):
            rows = [[InlineKeyboardButton(text="📜 Xavfli harakatlar tarixi", callback_data=AdmV2Cb(owner_id=aid, sec="staff", act="hist", tid=admin_tg_id, ext="danger").pack())]]
            rows.append([
                InlineKeyboardButton(
                    text="▶️ Tiklash" if suspended else "⏸ To‘xtatish",
                    callback_data=AdmV2Cb(owner_id=aid, sec="staff", act="susask", tid=admin_tg_id).pack(),
                )
            ])
            return InlineKeyboardMarkup(inline_keyboard=rows)

        await AdminNotifier.send(bot, "security", text, markup_factory=markup, exclude=admin_tg_id)


# ───────────────────────── PROFIL / XP / XAVFSIZLIK ─────────────────────────

class AdminStaffService:
    _SUSP: Dict[int, Tuple[float, bool]] = {}
    _SUSP_TTL = 15.0

    # ---- profil ----
    @staticmethod
    async def get_profile(session, tg_id: int, create: bool = True) -> Tuple[Optional[AdminProfile], bool]:
        """(profil, yangi_yaratildimi). Yangi profil eski jurnaldan XP va statistikani tiklab oladi."""
        p = (await session.execute(select(AdminProfile).where(AdminProfile.telegram_id == tg_id))).scalar_one_or_none()
        if p is not None or not create:
            return p, False
        p = AdminProfile(telegram_id=tg_id, xp=0, level=1, stats={}, notify={}, ranking_visible=True, alerts={})
        xp, stats = 0, {}
        rows = (
            await session.execute(
                select(AdminAction.action_type, AdminAction.target_id, AdminAction.details)
                .where(AdminAction.admin_telegram_id == tg_id)
                .order_by(AdminAction.id.desc())
                .limit(5000)
            )
        ).all()
        role = (await session.execute(select(AdminRole).where(AdminRole.telegram_id == tg_id))).scalar_one_or_none()
        if role is not None:
            p.profession = AdminStaffService.guess_profession(role.role_name)
        allowed = await AdminStaffService.allowed_perms(session, tg_id, p.profession)
        for action_type, target_id, details in rows:
            if action_type in ("security_alert", "admin_suspended", "admin_resumed"):
                continue
            gain, stat, n = AdminStaffService.xp_gain(action_type, target_id, details if isinstance(details, dict) else {}, allowed)
            xp += gain
            stats[stat] = stats.get(stat, 0) + n
        p.xp, p.level, p.stats = xp, L.level_from_xp(xp), stats
        session.add(p)
        await session.flush()
        return p, True

    @staticmethod
    async def allowed_perms(session, tg_id: int, profession: Optional[str]) -> Optional[set]:
        """XP faqat shu ruxsatlarga mos ishdan beriladi: kasb bo'lsa — kasb funksiyalari, bo'lmasa — admin ruxsatlari."""
        profile = (await session.execute(select(AdminProfile).where(AdminProfile.telegram_id == tg_id))).scalar_one_or_none()
        professions = list(profile.professions or []) if profile is not None else []
        if profession in L.PROFESSIONS and profession not in professions:
            professions.append(profession)
        if professions:
            out: set[str] = set()
            for key in professions:
                if key in L.PROFESSIONS:
                    out.update(L.profession_perms(key))
            if out:
                return out
        role = (await session.execute(select(AdminRole).where(AdminRole.telegram_id == tg_id))).scalar_one_or_none()
        if role is None:
            return None
        return {str(x) for x in (role.permissions or [])}

    @staticmethod
    def xp_gain(action_type: str, target_id, details: dict, allowed: Optional[set]) -> Tuple[int, str, int]:
        gain, stat, n = L.action_xp(action_type, target_id, details)
        if gain and not L.xp_allowed(action_type, allowed):
            gain = 0
        return gain, stat, n

    @staticmethod
    async def recalc_all(session) -> int:
        """Hamma adminlar XP/darajasini jurnaldan yangi adolatli qoidalar bilan qayta hisoblaydi (bir marta)."""
        profiles = (await session.execute(select(AdminProfile))).scalars().all()
        for p in profiles:
            allowed = await AdminStaffService.allowed_perms(session, p.telegram_id, p.profession)
            xp, stats = 0, {}
            rows = (
                await session.execute(
                    select(AdminAction.action_type, AdminAction.target_id, AdminAction.details).where(
                        AdminAction.admin_telegram_id == p.telegram_id,
                        AdminAction.action_type.in_(list(L.ACTIONS.keys())),
                    )
                )
            ).all()
            for action_type, target_id, details in rows:
                if action_type in ("security_alert", "admin_suspended", "admin_resumed"):
                    continue
                gain, stat, n = AdminStaffService.xp_gain(action_type, target_id, details if isinstance(details, dict) else {}, allowed)
                xp += gain
                stats[stat] = stats.get(stat, 0) + n
            p.xp, p.level, p.stats = xp, L.level_from_xp(xp), stats
        await session.flush()
        return len(profiles)

    @staticmethod
    def guess_profession(role_name: Optional[str]) -> Optional[str]:
        """Kasb nomi matnidan kasb kalitini topadi («🎴 Karta Ustasi» → card_master)."""
        low = (role_name or "").lower()
        for p in L.PROFESSIONS.values():
            if p.name.lower() in low:
                return p.key
        return None

    @staticmethod
    async def set_profession(session, tg_id: int, key: Optional[str]) -> None:
        p, _ = await AdminStaffService.get_profile(session, tg_id)
        p.profession = key if key in L.PROFESSIONS else None
        if p.profession:
            selected = list(p.professions or [])
            if p.profession not in selected:
                selected.insert(0, p.profession)
            p.professions = selected
        elif not key:
            p.professions = []
        await session.flush()

    @staticmethod
    async def set_professions(session, tg_id: int, keys: List[str]) -> None:
        p, _ = await AdminStaffService.get_profile(session, tg_id)
        selected = [key for key in keys if key in L.PROFESSIONS]
        p.professions = selected
        p.profession = selected[0] if selected else None
        await session.flush()

    # ---- har bir admin amali: XP + xavf nazorati ----
    @staticmethod
    async def record_action(session, admin_tg_id: int, action_type: str, target_type: str,
                            target_id: Optional[str], details: Optional[dict]) -> None:
        """Jurnalga yozilgan har bir admin amalidan keyin chaqiriladi. Hech qachon asosiy amalni buzmaydi."""
        try:
            if action_type in ("security_alert", "admin_suspended", "admin_resumed") or is_owner_id(admin_tg_id):
                return
            details = details if isinstance(details, dict) else {}
            prof, fresh = await AdminStaffService.get_profile(session, admin_tg_id)
            old_level = prof.level
            if not fresh:  # yangi profilda bu amal tiklashda allaqachon hisoblangan
                allowed = await AdminStaffService.allowed_perms(session, admin_tg_id, prof.profession)
                gain, stat, n = AdminStaffService.xp_gain(action_type, target_id, details, allowed)
                prof.xp = int(prof.xp or 0) + gain
                stats = dict(prof.stats or {})
                stats[stat] = int(stats.get(stat, 0)) + n
                prof.stats = stats
                prof.level = L.level_from_xp(prof.xp)
            prof.last_action_at = utcnow()
            await AdminStaffService._check_danger(session, prof, admin_tg_id, action_type, target_id, details)
            await session.flush()
            if prof.level > old_level:
                _spawn(AdminStaffService._notify_level_up(admin_tg_id, prof.profession, prof.level))
        except Exception:
            logger.exception("AdminStaffService.record_action xatosi (admin=%s, action=%s)", admin_tg_id, action_type)

    @staticmethod
    async def _notify_level_up(tg_id: int, profession: Optional[str], level: int) -> None:
        bot = _bot()
        if bot is None:
            return
        try:
            await bot.send_message(
                tg_id,
                f"🎉 <b>TABRIKLAYMIZ!</b>\nSiz <b>{level}-darajaga</b> ko‘tarildingiz!\n"
                f"🏅 Yangi unvon: <b>{L.title_for(profession, level)}</b>\n"
                "📈 Profilingiz: /admin → 👤 Mening profilim",
            )
        except Exception as exc:
            logger.debug("daraja xabari yuborilmadi: %s", exc)

    @staticmethod
    async def _check_danger(session, prof: AdminProfile, tg_id: int, action_type: str,
                            target_id: Optional[str], details: dict) -> None:
        now = utcnow()
        since = now - timedelta(seconds=L.MAX_WINDOW)
        rows = (
            await session.execute(
                select(AdminAction.action_type, AdminAction.details, AdminAction.created_at).where(
                    AdminAction.admin_telegram_id == tg_id,
                    AdminAction.created_at >= since,
                    AdminAction.action_type.in_(list(L.ALL_RULE_ACTIONS)),
                )
            )
        ).all()
        aged = [
            (a, d if isinstance(d, dict) else {}, (now - ensure_utc(c)).total_seconds()) for a, d, c in rows
        ]
        hits: List[Tuple[str, str, int, str]] = []   # (kalit, yorliq, daraja, tafsilot)
        for rule, value, sev in L.evaluate_rows(aged):
            mins = max(1, rule.window_sec // 60)
            hits.append((rule.key, rule.label, sev, f"Oxirgi {mins} daqiqada: {value:,} {rule.unit}"))
        if action_type in L.INSTANT_ALERTS:
            hits.append((f"instant:{action_type}:{int(time.time())}", L.INSTANT_ALERTS[action_type], 1, "Bitta amal — darhol xabar"))
        if not hits:
            return

        alerts = dict(prof.alerts or {})
        fresh_hits = []
        for key, label, sev, detail in hits:
            prev = alerts.get(key) or {}
            last = prev.get("t", 0)
            if sev <= int(prev.get("sev", 0)) and time.time() - float(last) < ALERT_REPEAT_SEC:
                continue
            alerts[key] = {"t": time.time(), "sev": sev}
            fresh_hits.append((key, label, sev, detail))
        if not fresh_hits:
            return
        # eski kalitlarni tozalaymiz (JSON o'smasin)
        alerts = {k: v for k, v in alerts.items() if time.time() - float(v.get("t", 0)) < 86400}
        prof.alerts = alerts
        prof.risk_events = int(prof.risk_events or 0) + len(fresh_hits)

        role = (await session.execute(select(AdminRole).where(AdminRole.telegram_id == tg_id))).scalar_one_or_none()
        db_super = bool(role and role.is_super_admin)
        worst = max(sev for _k, _l, sev, _d in fresh_hits)
        suspend = worst >= 2 and not db_super
        if suspend and not prof.is_suspended:
            prof.is_suspended = True
            prof.suspended_at = utcnow()
            prof.suspended_reason = "Avto: " + "; ".join(l for _k, l, s, _d in fresh_hits if s >= 2)[:300]
            AdminStaffService._SUSP.pop(tg_id, None)
            AdminNotifier.invalidate()
            from services.community_service import CommunityService

            CommunityService.clear_admin_cache()
            session.add(AdminAction(admin_telegram_id=tg_id, action_type="admin_suspended", target_type="admin",
                                    target_id=str(tg_id), details={"auto": True, "reason": prof.suspended_reason}))
        label_txt = "; ".join(l for _k, l, _s, _d in fresh_hits)
        detail_txt = " | ".join(d for _k, _l, _s, d in fresh_hits)
        session.add(AdminAction(admin_telegram_id=tg_id, action_type="security_alert", target_type="admin",
                                target_id=str(tg_id), details={"rule": label_txt[:200], "detail": detail_txt[:300], "suspended": suspend}))
        name = await AdminStaffService.display_name(session, tg_id)
        _spawn(AdminNotifier.security_alert(
            admin_tg_id=tg_id, name=name, profession=prof.profession, rule_label=label_txt[:200],
            detail=detail_txt[:300], suspended=suspend or prof.is_suspended,
        ))

    # ---- to'xtatish / tiklash ----
    @staticmethod
    async def is_suspended(tg_id: int) -> bool:
        """Tez tekshiruv (15 soniya kesh). Egasi hech qachon to'xtatilmaydi."""
        if is_owner_id(tg_id):
            return False
        hit = AdminStaffService._SUSP.get(tg_id)
        if hit is not None and time.monotonic() - hit[0] < AdminStaffService._SUSP_TTL:
            return hit[1]
        from database.session import get_session

        async with get_session() as session:
            val = (await session.execute(select(AdminProfile.is_suspended).where(AdminProfile.telegram_id == tg_id))).scalar_one_or_none()
        res = bool(val)
        if len(AdminStaffService._SUSP) > 5000:
            AdminStaffService._SUSP.clear()
        AdminStaffService._SUSP[tg_id] = (time.monotonic(), res)
        return res

    @staticmethod
    async def set_suspended(session, tg_id: int, suspended: bool, by_tg_id: int, reason: str = "") -> Tuple[bool, str]:
        if is_owner_id(tg_id):
            return False, "Bosh adminni to‘xtatib bo‘lmaydi."
        prof, _ = await AdminStaffService.get_profile(session, tg_id)
        prof.is_suspended = suspended
        prof.suspended_at = utcnow() if suspended else None
        prof.suspended_reason = (reason or "Bosh admin qarori")[:300] if suspended else None
        if not suspended:
            prof.alerts = {}
        AdminStaffService._SUSP.pop(tg_id, None)
        AdminNotifier.invalidate()
        from services.community_service import CommunityService

        CommunityService.clear_admin_cache()
        session.add(AdminAction(admin_telegram_id=by_tg_id, action_type="admin_suspended" if suspended else "admin_resumed",
                                target_type="admin", target_id=str(tg_id), details={"reason": reason}))
        await session.flush()
        return True, "⏸ Admin to‘xtatildi." if suspended else "▶️ Admin tiklandi."

    # ---- xabar sozlamalari ----
    @staticmethod
    async def toggle_notify(session, tg_id: int, category: str) -> Optional[bool]:
        cat = L.NOTIFY_CATEGORIES.get(category)
        if cat is None:
            return None
        prof, _ = await AdminStaffService.get_profile(session, tg_id)
        sup = is_owner_id(tg_id) or bool(
            (await session.execute(select(AdminRole.is_super_admin).where(AdminRole.telegram_id == tg_id))).scalar_one_or_none()
        )
        if cat.locked_super and sup:
            return True
        prefs = dict(prof.notify or {})
        new = not L.notify_enabled(category, prefs, sup)
        prefs[category] = new
        prof.notify = prefs
        AdminNotifier.invalidate()
        await session.flush()
        return new

    # ---- ma'lumot olish ----
    @staticmethod
    async def display_name(session, tg_id: int) -> str:
        u = (await session.execute(select(User).where(User.telegram_id == tg_id))).scalar_one_or_none()
        return u.display_name if u is not None else str(tg_id)

    @staticmethod
    async def roster(session) -> List[Dict[str, Any]]:
        """Hamma adminlar: egasi + bazadagi faol adminlar (XP bo'yicha tartiblangan)."""
        env = [int(x) for x in get_settings().admin_ids if x]
        roles = {r.telegram_id: r for r in (await session.execute(select(AdminRole).where(AdminRole.is_active.is_(True)))).scalars().all()}
        ids = list(dict.fromkeys(env + list(roles)))
        if not ids:
            return []
        profiles = {p.telegram_id: p for p in (await session.execute(select(AdminProfile).where(AdminProfile.telegram_id.in_(ids)))).scalars().all()}
        users = {u.telegram_id: u for u in (await session.execute(select(User).where(User.telegram_id.in_(ids)))).scalars().all()}
        out = []
        for tg in ids:
            p, r, u = profiles.get(tg), roles.get(tg), users.get(tg)
            owner = tg in env
            out.append({
                "tg": tg, "owner": owner, "super": owner or bool(r and r.is_super_admin),
                "name": u.display_name if u else str(tg), "username": u.username if u else None,
                "profession": p.profession if p else AdminStaffService.guess_profession(r.role_name if r else None),
                "role_name": r.role_name if r else "Bosh admin",
                "xp": int(p.xp) if p else 0, "level": int(p.level) if p else 1,
                "stats": dict(p.stats or {}) if p else {}, "suspended": bool(p.is_suspended) if p else False,
                "ranking_visible": bool(p.ranking_visible) if p else True,
                "last": p.last_action_at if p else None, "risk": int(p.risk_events) if p else 0,
            })
        out.sort(key=lambda d: (not d["owner"], -d["xp"], d["name"].lower()))
        return out

    @staticmethod
    async def history(session, tg_id: int, flt: str = "all", page: int = 1, per_page: int = 8) -> Tuple[List[AdminAction], int]:
        conds = [AdminAction.admin_telegram_id == tg_id]
        label, actions = L.HISTORY_FILTERS.get(flt, L.HISTORY_FILTERS["all"])
        if actions:
            conds.append(AdminAction.action_type.in_(list(actions)))
        total = int((await session.execute(select(func.count(AdminAction.id)).where(*conds))).scalar_one() or 0)
        rows = (
            await session.execute(
                select(AdminAction).where(*conds).order_by(AdminAction.id.desc()).offset(max(0, page - 1) * per_page).limit(per_page)
            )
        ).scalars().all()
        return list(rows), total
