"""Admin panel: ma'lumotga asoslangan (data-driven) menyular.

Har bir menu: sarlavha, tavsif, ota-menu (orqaga) va tugmalar ro'yxati.
Tugma: (matn, callback yaratuvchi, kerakli ruxsat). Ruxsati bo'lmagan tugmalar ko'rinmaydi.
Hamma tugmalar mavjud ishlovchilarga (handler) ulanadi — «Orqaga» doim aynan ota-menuga qaytaradi.
"""
from __future__ import annotations

from typing import Callable, Dict, List, Optional, Set, Tuple

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from admin.permissions import perm_ok, required_perm
from services.admin_staff_logic import PROFESSIONS
from aiogram.utils.keyboard import InlineKeyboardBuilder

from utils.callback_data import AdminCb, AdmV2Cb, NavCb, SuggestCb

CbFn = Callable[[int], str]
Item = Tuple[str, CbFn, str]  # (matn, callback, kerakli ruxsat)


def _v2(sec: str, act: str = "v", **kw) -> CbFn:
    return lambda o: AdmV2Cb(owner_id=o, sec=sec, act=act, **kw).pack()


def _old(section: str, action: str, **kw) -> CbFn:
    return lambda o: AdminCb(owner_id=o, section=section, action=action, **kw).pack()


def _menu(key: str) -> CbFn:
    return lambda o: AdmV2Cb(owner_id=o, sec="hub", act="v", ext=key).pack()


def _suggest() -> CbFn:
    return lambda o: SuggestCb(owner_id=o, act="adm", p=1).pack()


# Bo'lim = kasb. Har bir funksiya faqat BITTA kasbda turadi; uchinchi qiymat — ko'rish uchun kerakli
# huquqlar (bittasi yetarli). Huquqi yo'q adminga tugma ham, bo'lim ham ko'rinmaydi.
PANEL: Dict[str, dict] = {
    "card_master": {
        "title": "🎴 Karta Ustasi",
        "items": [
            ("➕ Karta qo‘shish", _v2("cards", "add_menu"), ("cards.add",)),
            ("📋 Kartalar ro‘yxati", _v2("cards", "view_start", ext="sent_group", p=1), ("cards.view",)),
            ("🔍 Qidirish", _v2("cards", "search"), ("cards.view",)),
            ("💡 Karta takliflari", _suggest(), ("cards.add",)),
            ("🎬 Anime bo‘yicha", _v2("cards", "titles_start", ext="anime", p=1), ("cards.view",)),
            ("📖 Manga bo‘yicha", _v2("cards", "titles_start", ext="manga", p=1), ("cards.view",)),
            ("♻️ O‘chirilganlar", _v2("cards", "view_start", ext="deleted", p=1), ("cards.delete",)),
            ("⭐ Ranklar", _v2("ranks"), ("ranks",)),
            ("📈 Daraja va narx", _v2("crules", ext="level"), ("cards.level",)),
            ("💪 Kuch", _v2("crules", ext="power"), ("cards.power",)),
            ("🔮 Birlashtirish", _v2("crules", ext="merge"), ("cards.level",)),
        ],
    },
    "drop_architect": {
        "title": "🎯 Drop Me’mori",
        "items": [
            ("📡 Drop qoidalari", _old("settings", "drop_rules"), ("settings.drop_rules",)),
            ("🎲 Rank bo‘yicha tushish", _v2("crules", ext="drop"), ("cards.drop",)),
            ("🎯 Navbatdagi karta", _old("priority", "view"), ("groups.schedule",)),
            ("🗓 Drop jadvali", _old("schedule", "overview"), ("groups.schedule",)),
            ("👥 Guruhga karta tashlash", _old("groups", "list", page=1), ("groups.drop_now",)),
        ],
    },
    "event_director": {
        "title": "🎉 Event Rejissyori",
        "items": [
            ("🎉 Eventlar", _old("evt", "menu"), ("events",)),
            ("🎴 Mavsum sovrin kartalari", _v2("sprize"), ("season.prizes",)),
        ],
    },
    "group_guardian": {
        "title": "🏰 Guruh Qo‘riqchisi",
        "items": [
            ("🏘 Guruhlar", _v2("grp"), ("groups.drop_settings", "groups.message", "groups.block", "groups.remove")),
        ],
    },
    "user_warden": {
        "title": "🛡 Adolat Posboni",
        "items": [
            ("👤 Foydalanuvchilar", _old("users", "menu"), ("users.view", "users.balance", "users.ban", "users.cards", "users.vip", "users.message")),
            ("🔐 Xavfsizlik", _v2("security"), ("security.ban", "security.maintenance", "security.resolve", "security.audit")),
        ],
    },
    "fraud_hunter": {
        "title": "🕵️ Nakrutka Ovchisi",
        "items": [
            ("🚩 Soxta guruh himoyasi", _v2("fraud"), ("security.fraud",)),
        ],
    },
    "support_envoy": {
        "title": "💬 Yordam Elchisi",
        "items": [
            ("💬 Murojaatlar", _v2("support"), ("support",)),
        ],
    },
    "community_manager": {
        "title": "📢 Jamoa Menejeri",
        "items": [
            ("📢 Xabar yuborish", _v2("message"), ("message",)),
            ("📣 Reklama", _v2("reklama"), ("reklama",)),
            ("📣 Majburiy obuna", _v2("channels"), ("channels",)),
            ("📢 Kanal va jamoa markazi", _v2("chub"), ("channels",)),
            ("🔗 Referal", _v2("ref"), ("users.referral",)),
            ("👋 Kirish matni", _old("settings", "welcome_edit"), ("settings.welcome",)),
        ],
    },
    "game_master": {
        "title": "🎮 O‘yin Ustasi",
        "items": [
            ("🧠 Viktorina", _v2("quiz"), ("quiz",)),
            ("🎮 Mini-o‘yinlar", _v2("games"), ("games",)),
            ("⚔️ Jang", _v2("battle"), ("games",)),
            ("🏆 Mavsum", _v2("season"), ("season.new", "season.extend", "season.end")),
        ],
    },
    "economist": {
        "title": "💰 Xazinachi",
        "items": [
            ("💸 Komissiya", _v2("econ", "comm"), ("settings.commission",)),
            ("🤝 Coin yuborish", _old("settings", "cg_menu"), ("settings.coin_gift",)),
            ("💰 Ko‘pchilikka coin", _v2("bulkcoin"), ("users.balance",)),
            ("🎁 Kunlik bonus", _old("settings", "daily_menu"), ("settings.daily",)),
            ("🤝 Bonus va mukofotlar", _old("settings", "rewards_menu"), ("settings.rewards",)),
            ("💤 Passiv daromad", _v2("passive"), ("settings.passive",)),
            ("📦 Paket limiti", _old("settings", "pack_limit"), ("settings.pack",)),
            ("💎 VIP", _old("settings", "vip_menu"), ("settings.vip",)),
            ("⭐ Stars", _old("stars", "list"), ("stars",)),
        ],
    },
    "merchant": {
        "title": "🔨 Savdo Nazoratchisi",
        "items": [
            ("🏛 Bot Market", _v2("econ", "bs"), ("settings.botmarket",)),
            ("🔨 Auksion", _v2("auction"), ("auction",)),
        ],
    },
    "analyst": {
        "title": "📊 Tahlilchi",
        "items": [
            ("📜 Tarix va savdolar", _v2("hist"), ("history",)),
            ("📊 Statistika", _v2("hist", "stat"), ("stats",)),
            ("📈 Faollik", _v2("report"), ("report",)),
            ("📋 Admin jurnali", _v2("logs"), ("logs",)),
        ],
    },
    "boss": {
        "title": "👑 Bosh boshqaruv",
        "items": [
            ("⚙️ Tizim sozlamalari", _v2("sys"), ("settings.maintenance", "settings.ranking")),
            ("👁 Adminlar ko‘rinishi", _v2("vis"), ("admins",)),
            ("💾 Zaxira nusxa", _v2("memory"), ("memory",)),
        ],
    },
}

ROOT_CATEGORIES: List[Tuple[str, str]] = [(key, menu["title"]) for key, menu in PANEL.items()]


def visible_items(key: str, allowed: Optional[Set[str]]) -> list:
    """allowed=None — cheklovsiz (bosh admin)."""
    items = PANEL[key]["items"]
    if allowed is None:
        return list(items)
    return [item for item in items if any(perm_ok(allowed, perm) for perm in item[2])]


def _signature(data: str) -> tuple:
    """Callback'ning egasidan mustaqil qismi (menyu tugmasini tanib olish uchun)."""
    parts = data.split(":")
    return (parts[0], *parts[2:])


_ITEM_PERMS: Dict[tuple, tuple] = {_signature(fn(1)): perms for menu in PANEL.values() for _t, fn, perms in menu["items"]}


def button_allowed(data: str, allowed: Set[str]) -> bool:
    """Admin tugmasi shu huquqlar bilan ko'rinishi kerakmi (menyu ro'yxati, keyin server tekshiruvi)."""
    perms = _ITEM_PERMS.get(_signature(data))
    if perms is None:
        need = required_perm(data)
        perms = (need,) if need else ()
    return not perms or any(perm_ok(allowed, perm) for perm in perms)


def panel_text(key: str, stats: Optional[List[str]] = None) -> str:
    profession = PROFESSIONS.get(key)
    hint = profession.desc if profession else "Tizim, zaxira va adminlar ko‘rinishi."
    lines = [f"<b>{PANEL[key]['title']}</b>", "━━━━━━━━━━━━━━━"]
    if stats:
        lines += ["<blockquote>" + "\n".join(stats) + "</blockquote>"]
    lines += [f"<i>{hint}</i>", "", "👇 Tanlang:"]
    return "\n".join(lines)


def panel_kb(owner_id: int, key: str, allowed: Optional[Set[str]]) -> InlineKeyboardMarkup:
    """Menu tugmalari (2 ustun). «Orqaga» ota-menuga, ota yo'q bo'lsa Admin Panelga qaytaradi."""
    m = PANEL[key]
    b = InlineKeyboardBuilder()
    btns = [
        InlineKeyboardButton(text=text, callback_data=fn(owner_id))
        for text, fn, _perms in visible_items(key, allowed)
    ]
    for i in range(0, len(btns), 2):
        b.row(*btns[i : i + 2])
    parent = m.get("parent")
    back = (
        AdmV2Cb(owner_id=owner_id, sec="hub", act="v", ext=parent).pack()
        if parent
        else AdminCb(owner_id=owner_id, section="home").pack()
    )
    b.row(
        InlineKeyboardButton(text="⬅️ Orqaga", callback_data=back),
        InlineKeyboardButton(text="🏠 Bosh menu", callback_data=NavCb(owner_id=owner_id, target="home").pack()),
    )
    return b.as_markup()
