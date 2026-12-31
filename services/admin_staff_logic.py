"""Adminlar jamoasi: kasblar, XP/daraja, harakat tavsiflari, xavf qoidalari va xabar toifalari.

Bu modul SOF Python (aiogram va bazaga bog'liq emas) — shuning uchun alohida testlanadi.
Ma'lumotni bazaga yozish va xabar yuborish `admin_staff_service.py` da.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# ───────────────────────── KASBLAR ─────────────────────────


@dataclass(frozen=True)
class Profession:
    key: str
    emoji: str
    name: str            # kasb nomi
    desc: str            # nima bilan shug'ullanadi
    perms: Tuple[str, ...]   # tavsiya etilgan ruxsatlar (bo'lim yoki funksiya kalitlari)
    titles: Tuple[str, str, str, str, str]  # daraja unvonlari (1, 3, 6, 10, 15-darajadan)


PROFESSIONS: Dict[str, Profession] = {p.key: p for p in (
    Profession(
        "card_master", "🎴", "Karta Ustasi", "Yangi kartalar qo‘shadi, tahrirlaydi va darajalarini sozlaydi.",
        ("cards.view", "cards.add", "cards.edit", "cards.level", "cards.event", "cards.botstore", "stats"),
        ("Karta Shogirdi", "Karta Kolleksioneri", "Karta Ustasi", "Karta Sehrgari", "Karta Allomasi"),
    ),
    Profession(
        "group_guardian", "🏰", "Guruh Qo‘riqchisi", "Guruhlarni nazorat qiladi, nakrutka va soxta guruhlarni aniqlaydi.",
        ("groups.drop_settings", "groups.message", "groups.block", "groups.schedule",
         "security.audit", "security.fraud", "report", "stats"),
        ("Guruh Posboni", "Guruh Qo‘riqchisi", "Qal’a Posboni", "Guruh Sardori", "Guruhlar Hukmdori"),
    ),
    Profession(
        "user_warden", "🛡", "Adolat Posboni", "Foydalanuvchilarni kuzatadi, qoidabuzarlarni bloklaydi.",
        ("users.view", "users.ban", "users.message", "history.user", "history.balance",
         "security.ban", "support.reply", "support.close"),
        ("Tartib Shogirdi", "Tartib Posboni", "Adolat Qo‘riqchisi", "Adolat Hakami", "Qonun Himoyachisi"),
    ),
    Profession(
        "drop_architect", "🎯", "Drop Me’mori", "Kartalar guruhlarga qachon va qanday tushishini boshqaradi.",
        ("cards.view", "cards.drop", "groups.drop_settings", "groups.drop_now", "groups.schedule",
         "events.create", "events.stop", "events.bonus", "settings.drop_rules"),
        ("Drop Shogirdi", "Drop Kuzatuvchisi", "Drop Me’mori", "Drop Sehrgari", "Drop Allomasi"),
    ),
    Profession(
        "quiz_master", "🧠", "Viktorina Hakami", "Kanal va bot viktorinalari, o‘yinlar va mavsumni yuritadi.",
        ("quiz.create", "quiz.toggle", "quiz.clone", "games.toggle", "games.edit", "season.prizes", "message.send"),
        ("Savol Shogirdi", "Savol Ustasi", "Viktorina Hakami", "Bilimdon Sehrgar", "Bilim Allomasi"),
    ),
    Profession(
        "support_envoy", "💬", "Yordam Elchisi", "Foydalanuvchi murojaatlariga javob beradi.",
        ("support.reply", "support.close", "users.view", "history.user"),
        ("Yordam Shogirdi", "Yordam Elchisi", "Mehribon Maslahatchi", "Ishonch Ustasi", "Xizmat Allomasi"),
    ),
    Profession(
        "economist", "💰", "Xazinachi", "Iqtisod: tariflar, mukofotlar, VIP narxlari va hisobotlar.",
        ("stars.add", "stars.edit", "settings.daily", "settings.coin_gift", "settings.rewards", "settings.vip",
         "history.user", "history.balance", "history.shop", "report", "settings.commission", "settings.passive", "settings.pack"),
        ("Hisob Shogirdi", "Xazinachi", "Iqtisod Ustasi", "Oltin Hisobchi", "Xazina Hukmdori"),
    ),
    Profession(
        "card_curator", "🔍", "Karta Nazoratchisi", "Kartalar sifatini tekshiradi: ism, tavsif, alias va takliflar.",
        ("cards.view", "cards.edit", "cards.level", "stats",),
        ("Sifat Shogirdi", "Sifat Kuzatuvchisi", "Karta Nazoratchisi", "Sifat Ustasi", "Sifat Allomasi"),
    ),
    Profession(
        "event_director", "🎉", "Event Rejissyori", "Eventlar, event kartalari va mavsum sovrinlarini tashkil qiladi.",
        ("events.create", "events.stop", "events.bonus", "cards.view", "cards.event", "season.prizes",),
        ("Bayram Shogirdi", "Event Tashkilotchisi", "Event Rejissyori", "Bayram Sehrgari", "Bayram Allomasi"),
    ),
    Profession(
        "game_master", "🎮", "O‘yin Ustasi", "Mini-o‘yinlar, jang, mavsum va viktorinalarni yuritadi.",
        ("games.toggle", "games.edit", "season.new", "season.extend", "season.prizes", "quiz.toggle", "stats",),
        ("O‘yin Shogirdi", "O‘yin Kuzatuvchisi", "O‘yin Ustasi", "Arena Hakami", "Arena Allomasi"),
    ),
    Profession(
        "fraud_hunter", "🕵️", "Nakrutka Ovchisi", "Nakrutka, chiter va soxta hisoblarni aniqlab chora ko‘radi.",
        ("security.audit", "security.fraud", "security.resolve", "security.ban", "history.user", "history.balance", "users.view", "logs", "report",),
        ("Iz Izlovchi", "Kuzatuvchi", "Nakrutka Ovchisi", "Bosh Tergovchi", "Haqiqat Posboni"),
    ),
    Profession(
        "community_manager", "📢", "Jamoa Menejeri", "Kanallar, e’lonlar, reklama va jamoa bilan aloqani yuritadi.",
        ("channels.add", "channels.toggle", "message.send", "reklama.add", "reklama.edit", "reklama.toggle", "support.reply", "stats", "settings.welcome", "users.referral"),
        ("Targ‘ibot Shogirdi", "Jamoa Faoli", "Jamoa Menejeri", "Jamoa Yetakchisi", "Jamoa Ovozi"),
    ),
    Profession(
        "merchant", "🔨", "Savdo Nazoratchisi", "Auksion, bot do‘koni va savdolarni nazorat qiladi.",
        ("auction.view", "auction.create", "auction.edit", "auction.cancel", "cards.view", "cards.botstore", "history.shop", "history.user", "settings.botmarket"),
        ("Savdo Shogirdi", "Savdogar", "Savdo Nazoratchisi", "Bozor Ustasi", "Bozor Hukmdori"),
    ),
    Profession(
        "analyst", "📊", "Tahlilchi", "Statistika, hisobot va jurnallarni kuzatadi (hech narsani o‘zgartirmaydi).",
        ("stats", "report", "history.user", "history.balance", "history.shop", "logs",),
        ("Hisobot Shogirdi", "Kuzatuvchi Tahlilchi", "Tahlilchi", "Bosh Tahlilchi", "Ma’lumot Allomasi"),
    ),
    Profession(
        "co_admin", "👑", "Qo‘mondon", "Deyarli hamma bo‘limda ishlaydi (adminlar va zaxira bundan mustasno).",
        ("cards", "events", "users", "groups", "channels", "ranks", "stars", "quiz", "games", "stats", "settings",
         "message", "report", "history", "auction", "season", "reklama", "support", "logs",
         "security.ban", "security.resolve", "security.audit", "security.fraud"),
        ("Yordamchi Admin", "Katta Admin", "Bosh Maslahatchi", "Qo‘mondon", "Oliy Qo‘mondon"),
    ),
)}

LEVEL_TIERS = (1, 3, 6, 10, 15)

# Tanlash oynalaridagi tartib: har bir kasb aynan bitta guruhda
PROFESSION_GROUPS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("🎴 Kartalar va eventlar", ("card_master", "card_curator", "drop_architect", "event_director")),
    ("👥 Jamoa va tartib", ("group_guardian", "user_warden", "fraud_hunter", "support_envoy", "community_manager")),
    ("🎮 O‘yin va iqtisod", ("quiz_master", "game_master", "economist", "merchant")),
    ("📊 Boshqaruv", ("analyst", "co_admin")),
)


def grouped_professions() -> List[Tuple[str, List[Profession]]]:
    return [(title, [PROFESSIONS[k] for k in keys]) for title, keys in PROFESSION_GROUPS]


def perms_after_change(current, old_keys, new_keys) -> List[str]:
    """Olib tashlangan kasbning ruxsatlari ham olib tashlanadi; qo'lda berilgan boshqa ruxsatlar qoladi."""
    removed = {perm for key in old_keys for perm in profession_perms(key)}
    added = {perm for key in new_keys for perm in profession_perms(key)}
    return sorted((set(current or []) - removed) | added)


def profession_perms(key: str) -> List[str]:
    p = PROFESSIONS.get(key)
    return list(p.perms) if p else []


def profession_label(key: Optional[str]) -> str:
    p = PROFESSIONS.get(key or "")
    return f"{p.emoji} {p.name}" if p else "🏷 Kasb belgilanmagan"


# ───────────────────────── XP VA DARAJA ─────────────────────────

def level_from_xp(xp: int) -> int:
    """Daraja: 50 XP → 2, 200 → 3, 450 → 4, 800 → 5, 1250 → 6, 4050 → 10."""
    return 1 + math.isqrt(max(0, int(xp)) // 50)


def xp_for_level(level: int) -> int:
    return 50 * (max(1, int(level)) - 1) ** 2


def progress(xp: int) -> Tuple[int, int, int]:
    """(daraja, joriy darajada to'plangan XP, keyingi darajagacha kerak bo'lgan XP)."""
    lv = level_from_xp(xp)
    base = xp_for_level(lv)
    return lv, int(xp) - base, xp_for_level(lv + 1) - base


def xp_bar(into: int, need: int, width: int = 10) -> str:
    ratio = 0.0 if need <= 0 else max(0.0, min(1.0, into / need))
    filled = int(round(ratio * width))
    return "▰" * filled + "▱" * (width - filled)


def title_for(profession: Optional[str], level: int) -> str:
    """Kasb va darajaga mos chiroyli unvon, masalan «🎴 Karta Ustasi»."""
    p = PROFESSIONS.get(profession or "")
    if p is None:
        return "🛡 Admin"
    idx = max(i for i, t in enumerate(LEVEL_TIERS) if level >= t)
    return f"{p.emoji} {p.titles[idx]}"


# ───────────────────────── HARAKATLAR: yorliq, XP, statistika ─────────────────────────
# action_type -> (yorliq, asosiy XP, statistika kaliti)
ACTIONS: Dict[str, Tuple[str, int, str]] = {
    "create_card": ("🎴 Karta qo‘shdi", 10, "cards_added"),
    "batch_add_cards": ("📦 Ommaviy karta qo‘shdi", 5, "cards_added"),
    "zip_import": ("🗜 ZIP orqali karta qo‘shdi", 5, "cards_added"),
    "json_import_cards": ("📄 JSON orqali karta qo‘shdi", 5, "cards_added"),
    "edit_card": ("✏️ Kartani tahrirladi", 3, "cards_edited"),
    "set_card_preset_level": ("⭐ Karta darajasini o‘zgartirdi", 3, "cards_edited"),
    "set_card_element": ("🧬 Karta turini o‘zgartirdi", 3, "cards_edited"),
    "set_card_state": ("🔁 Karta holatini o‘zgartirdi", 2, "cards_edited"),
    "event_type_create": ("🏷 Event turi yaratdi", 6, "events"),
    "event_type_delete": ("🏷 Event turini o‘chirdi", 1, "events"),
    "puzzle_create": ("🧩 Puzzle yaratdi", 10, "events"),
    "puzzle_delete": ("🧩 Puzzleni o‘chirdi", 1, "events"),
    "card_channel_add": ("📣 Karta kanalini qo‘shdi", 2, "settings"),
    "card_channel_remove": ("📣 Karta kanalini olib tashladi", 1, "settings"),
    "card_channel_backfill": ("📤 Kartalarni kanalga yubordi", 2, "settings"),
    "restore_card": ("♻️ Kartani tikladi", 4, "cards_edited"),
    "soft_delete_card": ("🗑 Kartani o‘chirdi", 1, "cards_deleted"),
    "give_card": ("🎁 Foydalanuvchiga karta berdi", 3, "cards_given"),
    "give_card_level": ("⭐ Karta darajasini ko‘tardi", 3, "cards_given"),
    "remove_card": ("➖ Foydalanuvchidan karta oldi", 1, "cards_taken"),
    "remove_all_cards": ("💥 Foydalanuvchining HAMMA kartasini oldi", 1, "cards_taken"),
    "manual_card_drop": ("📤 Guruhga karta tashladi", 4, "drops"),
    "set_priority_card": ("🎯 Navbatdagi kartani belgiladi", 3, "drops"),
    "create_limited_event": ("🎯 Limitli event yaratdi", 15, "events"),
    "create_event": ("🎁 Event yaratdi", 12, "events"),
    "stop_limited_event": ("⏹ Eventni to‘xtatdi", 2, "events"),
    "bonus_event_stop": ("⏹ Bonus eventni to‘xtatdi", 2, "events"),
    "ban_user": ("🚫 Foydalanuvchini blokladi", 4, "bans"),
    "unban_user": ("🔓 Blokdan chiqardi", 3, "bans"),
    "adjust_coins": ("🪙 Coin balansini o‘zgartirdi", 2, "coins"),
    "vip_grant": ("💎 VIP berdi", 3, "users"),
    "vip_revoke": ("💎 VIP olib tashladi", 2, "users"),
    "ban_group": ("🚫 Guruhni blokladi", 6, "groups"),
    "unban_group": ("🔓 Guruhni blokdan chiqardi", 4, "groups"),
    "remove_group": ("❌ Guruhni o‘chirdi", 6, "groups"),
    "edit_group_reward_cfg": ("⚙️ Guruh mukofotini sozladi", 3, "groups"),
    "support_reply": ("💬 Murojaatga javob berdi", 5, "support"),
    "suggestion": ("💡 Karta taklifini ko‘rib chiqdi", 4, "support"),
    "bot_store_add": ("🏛 Bot do‘koniga karta qo‘shdi", 4, "cards_added"),
    "bot_store_remove": ("🏛 Bot do‘konidan karta oldi", 2, "cards_edited"),
    "bot_store_discount": ("🏛 Bot do‘koni chegirmasini o‘zgartirdi", 2, "settings"),
    "stars_package_delete": ("⭐ Stars tarifini o‘chirdi", 2, "settings"),
    "upsert_admin": ("👑 Admin ruxsatlarini o‘zgartirdi", 5, "staff"),
    "remove_admin": ("👑 Adminni olib tashladi", 5, "staff"),
    "toggle_maintenance": ("🛠 Texnik rejimni o‘zgartirdi", 2, "settings"),
    "set_maintenance": ("🛠 Texnik rejimni o‘zgartirdi", 2, "settings"),
    "backup_restore": ("♻️ Bazani zaxiradan tikladi", 2, "settings"),
    "settings": ("⚙️ Sozlamani o‘zgartirdi", 2, "settings"),
    "set_ranking_mode": ("🏆 Reyting ko‘rinishini o‘zgartirdi", 1, "settings"),
    "toggle_daily_card": ("🎁 Kunlik kartani yoqdi/o‘chirdi", 1, "settings"),
    "toggle_coin_gift": ("💸 Coin yuborishni yoqdi/o‘chirdi", 1, "settings"),
    "edit_coin_gift": ("💸 Coin yuborish sozlamasini o‘zgartirdi", 1, "settings"),
    "set_pack_daily_limit": ("🎁 Paket limitini o‘zgartirdi", 1, "settings"),
    "commission_toggle": ("💸 Komissiyani yoqdi/o‘chirdi", 1, "settings"),
    "commission_percent": ("💸 Komissiya foizini o‘zgartirdi", 1, "settings"),
    "quiz_create": ("🧠 Viktorina yaratdi", 12, "quiz"),
    "channel_quiz_start": ("📢 Kanal viktorinasini boshladi", 15, "quiz"),
    "security_alert": ("🚨 Xavfsizlik ogohlantirishi", 0, "alerts"),
    "admin_suspended": ("⏸ Admin to‘xtatildi", 0, "alerts"),
    "admin_resumed": ("▶️ Admin tiklandi", 0, "alerts"),
}
# WebApp yozgan nomlar -> umumiy amal nomi (XP, tarix va xavf nazorati bir xil ishlashi uchun)
WEB_ALIASES: Dict[str, str] = {
    "webapp_add_card": "create_card",
    "webapp_clone_card": "create_card",
    "webapp_batch_add": "batch_add_cards",
    "webapp_edit_card": "edit_card",
    "webapp_delete_card": "soft_delete_card",
    "webapp_bulk_delete": "soft_delete_card",
    "webapp_restore_card": "restore_card",
    "webapp_priority_card": "set_priority_card",
    "webapp_manual_drop": "manual_card_drop",
    "webapp_give_vip": "vip_grant",
    "webapp_revoke_vip": "vip_revoke",
}


def canonical_action(action_type: str, details: Optional[Dict[str, Any]] = None) -> Tuple[str, Dict[str, Any]]:
    """(umumiy nom, tafsilot). WebApp'dan kelgani tafsilotda belgilanadi."""
    name = WEB_ALIASES.get(action_type)
    if name is None:
        return action_type, dict(details or {})
    return name, {**(details or {}), "source": "webapp"}


BULK_ACTIONS = {"batch_add_cards", "zip_import", "json_import_cards"}
DEFAULT_XP = 0   # ro'yxatda yo'q harakatlar XP bermaydi (avval 1 XP edi — mayda harakatlar bilan "nakrutka" bo'lardi)

# ───────────────────────── ADOLATLI XP QOIDALARI ─────────────────────────
# 1) Karta qo'shish: XP faqat QO'SHILGAN KARTALAR SONIGA bog'liq — qaysi usulda (bittalab, ZIP, JSON, ommaviy) qo'shilgani farq qilmaydi.
CARD_ADD_ACTIONS = frozenset({"create_card", "batch_add_cards", "zip_import", "json_import_cards"})
CARD_ADD_XP = 4            # har bir qo'shilgan karta uchun
CARD_ADD_MAX_PER_ACTION = 500
# 2) Tahrirlash, daraja/holat o'zgartirish, o'chirish, olish/berish, sozlama o'zgartirish — XP BERMAYDI.
ZERO_XP_ACTIONS = frozenset({
    "edit_card", "set_card_preset_level", "set_card_element", "set_card_state", "restore_card", "soft_delete_card",
    "give_card", "give_card_level", "remove_card", "remove_all_cards", "adjust_coins", "upsert_admin", "remove_admin",
    "toggle_maintenance", "set_maintenance", "backup_restore", "settings", "set_ranking_mode", "toggle_daily_card",
    "toggle_coin_gift", "edit_coin_gift", "set_pack_daily_limit", "commission_toggle", "commission_percent",
    "card_channel_add", "card_channel_remove", "card_channel_backfill", "stars_package_delete", "bot_store_discount",
})
for _k in ZERO_XP_ACTIONS:
    if _k in ACTIONS:
        _lbl, _xp, _stat = ACTIONS[_k]
        ACTIONS[_k] = (_lbl, 0, _stat)

# 3) XP faqat adminning KASBIGA (berilgan funksiyalariga) mos ishdan beriladi.
ACTION_PERM: Dict[str, str] = {
    **{a: "cards.add" for a in CARD_ADD_ACTIONS},
    "bot_store_add": "cards.botstore", "bot_store_remove": "cards.botstore",
    "event_type_create": "cards.event", "event_type_delete": "cards.event",
    "puzzle_create": "cards.event", "puzzle_delete": "cards.event",
    "manual_card_drop": "cards.drop", "set_priority_card": "cards.drop",
    "create_limited_event": "events.create", "create_event": "events.create",
    "stop_limited_event": "events.stop", "bonus_event_stop": "events.stop",
    "ban_user": "users.ban", "unban_user": "users.ban",
    "vip_grant": "settings.vip", "vip_revoke": "settings.vip",
    "ban_group": "groups.block", "unban_group": "groups.block", "remove_group": "groups.block",
    "edit_group_reward_cfg": "groups.drop_settings",
    "support_reply": "support.reply", "suggestion": "support.reply",
    "quiz_create": "quiz.create", "channel_quiz_start": "quiz.create",
}


def _perm_ok(perms: Iterable[str], key: str) -> bool:
    perms = set(perms or ())
    if key in perms:
        return True
    if "." in key:
        return key.split(".", 1)[0] in perms
    return any(p.startswith(key + ".") for p in perms)


def xp_allowed(action_type: str, allowed_perms: Optional[Iterable[str]]) -> bool:
    """Harakat adminning kasbiga mosmi? allowed_perms=None — cheklanmagan (kasb ham, rol ham yo'q)."""
    if allowed_perms is None:
        return True
    key = ACTION_PERM.get(action_type)
    return bool(key) and _perm_ok(allowed_perms, key)


STAT_LABELS: Dict[str, str] = {
    "cards_added": "🎴 Qo‘shgan kartalari", "cards_edited": "✏️ Tahrirlagan", "cards_deleted": "🗑 O‘chirgan kartalari",
    "cards_given": "🎁 Bergan kartalari", "cards_taken": "➖ Olgan kartalari", "drops": "📤 Drop harakatlari",
    "events": "🎯 Eventlar", "bans": "🚫 Ban/unban", "coins": "🪙 Coin harakatlari", "users": "👤 Foydalanuvchi ishlari",
    "groups": "🏘 Guruh ishlari", "support": "💬 Murojaat/takliflar", "settings": "⚙️ Sozlamalar", "quiz": "🧠 Viktorinalar",
    "staff": "👑 Admin boshqaruvi", "alerts": "🚨 Ogohlantirishlar",
}

HISTORY_FILTERS: Dict[str, Tuple[str, Optional[Sequence[str]]]] = {
    "all": ("Hammasi", None),
    "cards": ("🎴 Kartalar", tuple(k for k, v in ACTIONS.items() if v[2].startswith("cards"))),
    "users": ("👤 Userlar", ("ban_user", "unban_user", "adjust_coins", "vip_grant", "vip_revoke", "give_card",
                              "remove_card", "remove_all_cards", "support_reply")),
    "groups": ("🏘 Guruhlar", ("ban_group", "unban_group", "remove_group", "edit_group_reward_cfg", "manual_card_drop")),
    "danger": ("🚨 Xavfli", ("soft_delete_card", "remove_card", "remove_all_cards", "adjust_coins", "ban_user",
                             "remove_group", "ban_group", "backup_restore", "security_alert", "admin_suspended")),
}


def action_label(action_type: str) -> str:
    info = ACTIONS.get(action_type)
    return info[0] if info else f"▫️ {action_type}"


def _count_from(action_type: str, target_id: Optional[str], details: Dict[str, Any]) -> int:
    """Ommaviy amallarda nechta karta qo'shilgani (3 xil yozuv shakli bor)."""
    for key in ("added", "created", "count"):
        v = details.get(key)
        if isinstance(v, int) and v > 0:
            return v
    if action_type in BULK_ACTIONS and target_id and str(target_id).isdigit():
        return int(target_id)
    return 1


def action_xp(action_type: str, target_id: Optional[str] = None, details: Optional[Dict[str, Any]] = None) -> Tuple[int, str, int]:
    """(berilgan XP, statistika kaliti, soni).

    Karta qo'shish: har bir karta uchun bir xil XP (usulidan qat'i nazar). Tahrirlash/daraja/o'chirish — 0 XP.
    """
    details = details or {}
    label, base, stat = ACTIONS.get(action_type, ("", DEFAULT_XP, "other"))
    n = _count_from(action_type, target_id, details)
    if action_type in CARD_ADD_ACTIONS:
        return CARD_ADD_XP * min(n, CARD_ADD_MAX_PER_ACTION), stat, n
    return base, stat, 1


def describe_action(action_type: str, target_type: str = "", target_id: Optional[str] = None,
                    details: Optional[Dict[str, Any]] = None) -> str:
    """Tarixda ko'rinadigan tushunarli bir qator: «Karta qo‘shdi: Gojo (Epic)»."""
    d = details or {}
    label = action_label(action_type)
    extra = ""
    if action_type == "create_card":
        name = d.get("character") or d.get("name")
        rank = d.get("rarity") or d.get("rank")
        extra = f": {name}" + (f" ({rank})" if rank else "") if name else ""
    elif action_type in BULK_ACTIONS:
        extra = f": {_count_from(action_type, target_id, d)} ta"
    elif action_type == "adjust_coins":
        delta = d.get("delta")
        if isinstance(delta, int):
            extra = f": {'+' if delta > 0 else '−'}{abs(delta):,} 🪙" + (f" → balans {d['balance_after']:,}" if isinstance(d.get("balance_after"), int) else "")
    elif action_type in ("soft_delete_card", "edit_card", "restore_card", "set_card_preset_level", "set_card_element", "set_card_state"):
        who = f"«{d['character']}»" + (f" ({d['code']})" if d.get("code") else "") if d.get("character") else f"karta #{target_id}"
        extra = f": {who}" + (f" — <b>{d['field_label']}</b> tahrirlandi" if d.get("field_label") else "")
        if d.get("affected_copies"):
            extra += f", {d['affected_copies']} ta kartada"
    elif action_type in ("ban_user", "ban_group"):
        extra = f": {d['reason']}" if d.get("reason") else ""
        if d.get("hours"):
            extra += f" ({d['hours']} soat)"
    elif action_type == "remove_all_cards":
        extra = f": {d.get('removed', '?')} ta karta"
    elif action_type in ("give_card", "give_card_level", "remove_card"):
        extra = f": karta #{d.get('card_id', '?')} → user #{target_id}"
    elif action_type == "security_alert":
        extra = f": {d.get('rule', '')}"
    elif target_id and target_type:
        extra = f" → {target_type} #{target_id}"
    return label + extra


# ───────────────────────── XAVFSIZLIK QOIDALARI ─────────────────────────

@dataclass(frozen=True)
class DangerRule:
    key: str
    label: str
    actions: frozenset
    window_sec: int
    warn_at: int       # shu qiymatdan boshlab egaga ogohlantirish
    suspend_at: int    # shu qiymatdan boshlab admin avtomatik to'xtatiladi
    metric: str = "count"   # count | coins_neg | coins_pos
    unit: str = "ta"


RULES: Tuple[DangerRule, ...] = (
    DangerRule("card_delete", "Ko‘p karta o‘chirilmoqda", frozenset({"soft_delete_card"}), 600, 3, 8),
    DangerRule("card_take", "Foydalanuvchilardan ko‘p karta olinmoqda", frozenset({"remove_card", "remove_all_cards"}), 600, 3, 8),
    DangerRule("coin_take", "Katta miqdorda coin ayirilmoqda", frozenset({"adjust_coins"}), 600, 200_000, 2_000_000, "coins_neg", "🪙"),
    DangerRule("coin_give", "Katta miqdorda coin berilmoqda", frozenset({"adjust_coins"}), 3600, 1_000_000, 10_000_000, "coins_pos", "🪙"),
    DangerRule("ban_wave", "Ko‘p foydalanuvchi bloklanmoqda", frozenset({"ban_user"}), 600, 5, 12),
    DangerRule("group_wave", "Guruhlar ketma-ket o‘chirilmoqda/bloklanmoqda", frozenset({"remove_group", "ban_group"}), 900, 3, 8),
    DangerRule("give_wave", "Ko‘p karta berilmoqda", frozenset({"give_card", "give_card_level"}), 600, 15, 40),
)
RULES_BY_KEY = {r.key: r for r in RULES}
ALL_RULE_ACTIONS = frozenset().union(*(r.actions for r in RULES))
MAX_WINDOW = max(r.window_sec for r in RULES)

# Bitta amalning o'zi xavfli — har doim egaga xabar (admin egasi bo'lmasa)
INSTANT_ALERTS: Dict[str, str] = {
    "remove_all_cards": "Foydalanuvchining HAMMA kartalari olindi",
    "backup_restore": "Baza zaxiradan tiklandi",
    "remove_admin": "Admin olib tashlandi",
    "remove_group": "Guruh botdan olib tashlandi",
}


def rule_value(rule: DangerRule, rows: Iterable[Tuple[str, Dict[str, Any], float]]) -> int:
    """rows: (action_type, details, necha soniya oldin). Qoida oynasidagi qiymatni hisoblaydi."""
    total = 0
    for action_type, details, age in rows:
        if action_type not in rule.actions or age > rule.window_sec:
            continue
        if rule.metric == "count":
            total += 1
        else:
            delta = (details or {}).get("delta")
            if isinstance(delta, int):
                if rule.metric == "coins_neg" and delta < 0:
                    total += -delta
                elif rule.metric == "coins_pos" and delta > 0:
                    total += delta
    return total


def severity(rule: DangerRule, value: int) -> int:
    """0 — xavfsiz, 1 — ogohlantirish, 2 — avtomatik to'xtatish."""
    if value >= rule.suspend_at:
        return 2
    if value >= rule.warn_at:
        return 1
    return 0


def evaluate_rows(rows: Sequence[Tuple[str, Dict[str, Any], float]]) -> List[Tuple[DangerRule, int, int]]:
    """Barcha qoidalar bo'yicha [(qoida, qiymat, xavf darajasi)] — faqat xavfli (>0) larni qaytaradi."""
    out = []
    for rule in RULES:
        value = rule_value(rule, rows)
        sev = severity(rule, value)
        if sev:
            out.append((rule, value, sev))
    return out


# ───────────────────────── XABAR TOIFALARI ─────────────────────────

@dataclass(frozen=True)
class NotifyCategory:
    key: str
    label: str
    desc: str
    default_super: bool      # bosh adminlar uchun standart holat
    default_admin: bool      # oddiy adminlar uchun standart holat
    locked_super: bool = False   # bosh adminda o'chirib bo'lmaydi (xavfsizlik)


NOTIFY_CATEGORIES: Dict[str, NotifyCategory] = {c.key: c for c in (
    NotifyCategory("security", "🚨 Xavfsizlik ogohlantirishlari", "Admin xavfli ish qilsa darhol xabar.", True, False, True),
    NotifyCategory("errors", "🔴 Bot xatoliklari", "Botda kutilmagan xato chiqsa.", True, False),
    NotifyCategory("card_sync", "🃏 Karta sinxronlash", "Bot ishga tushganda karta kanali avtomatik tozalash va sinxronlash haqida.", True, False),
    NotifyCategory("fraud", "🕵️ Nakrutka / antifrod", "Shubhali guruh yoki mukofot.", True, False),
    NotifyCategory("support", "💬 Foydalanuvchi murojaatlari", "Yangi murojaat va javoblar.", True, True),
    NotifyCategory("suggestions", "💡 Karta takliflari", "Foydalanuvchilar yuborgan karta takliflari.", True, True),
    NotifyCategory("drop_schedule", "📅 Kunlik drop jadvali", "Har kuni tungi drop vaqtlari ro‘yxati.", False, False),
    NotifyCategory("group_events", "🏘 Guruh qo‘shildi / chiqdi", "Bot yangi guruhga qo‘shilganda.", False, False),
    NotifyCategory("season", "🏆 Mavsum eslatmalari", "Mavsum tugashiga oz qolganda.", False, False),
    NotifyCategory("live_feed", "🔔 Jonli harakatlar lentasi", "Coin harakatlari digesti.", False, False),
    NotifyCategory("network", "📡 Tarmoq uzilishlari", "Telegram bilan aloqa uzilishlari.", False, False),
)}


def notify_default(category: str, is_super: bool) -> bool:
    c = NOTIFY_CATEGORIES.get(category)
    if c is None:
        return False
    return c.default_super if is_super else c.default_admin


def notify_enabled(category: str, prefs: Optional[Dict[str, Any]], is_super: bool) -> bool:
    c = NOTIFY_CATEGORIES.get(category)
    if c is None:
        return False
    if c.locked_super and is_super:
        return True
    if prefs and category in prefs:
        return bool(prefs[category])
    return notify_default(category, is_super)
