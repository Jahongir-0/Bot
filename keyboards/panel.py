"""Admin panel: ma'lumotga asoslangan (data-driven) menyular.

Har bir menu: sarlavha, tavsif, ota-menu (orqaga) va tugmalar ro'yxati.
Tugma: (matn, callback yaratuvchi, kerakli ruxsat). Ruxsati bo'lmagan tugmalar ko'rinmaydi.
Hamma tugmalar mavjud ishlovchilarga (handler) ulanadi — «Orqaga» doim aynan ota-menuga qaytaradi.
"""
from __future__ import annotations

from typing import Callable, Dict, List, Optional, Set, Tuple

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from admin.permissions import perm_ok, required_perm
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


# Har bir tugma faqat BITTA bo‘limda turadi; uchinchi qiymat — ko‘rish huquqlari (bittasi yetarli).
PANEL: Dict[str, dict] = {
    "cards_evt": {
        "title": "🎴 KARTALAR",
        "desc": "➕ qo‘shish · 📋 ro‘yxat va 🔍 qidirish (karta ichida tahrirlash, o‘chirish)\n⭐ ranklar · 📈 daraja va narx · 💪 kuch · 🔮 birlashtirish",
        "parent": None,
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
    "drop": {
        "title": "📡 DROP VA EVENT",
        "desc": "Kartalar guruhlarga qachon, qaysi rankda va qancha tushishi.",
        "parent": None,
        "items": [
            ("📡 Drop qoidalari", _old("settings", "drop_rules"), ("settings.drop_rules",)),
            ("🎲 Rank bo‘yicha tushish", _v2("crules", ext="drop"), ("cards.drop",)),
            ("🎯 Navbatdagi karta", _old("priority", "view"), ("groups.schedule",)),
            ("🗓 Drop jadvali", _old("schedule", "overview"), ("groups.schedule",)),
            ("👥 Guruhga karta tashlash", _old("groups", "list", page=1), ("groups.drop_now",)),
            ("🎉 Event", _old("evt", "menu"), ("events",)),
        ],
    },
    "coin": {
        "title": "💰 IQTISOD",
        "desc": "Coin kirim-chiqimi: komissiya, bonuslar, savdo, VIP va Stars.",
        "parent": None,
        "items": [
            ("💸 Komissiya", _v2("econ", "comm"), ("settings.commission",)),
            ("🏛 Bot Market", _v2("econ", "bs"), ("settings.botmarket",)),
            ("🔨 Auksion", _v2("auction"), ("auction",)),
            ("🤝 Coin yuborish", _old("settings", "cg_menu"), ("settings.coin_gift",)),
            ("💰 Ko‘pchilikka coin", _v2("bulkcoin"), ("users.balance",)),
            ("🎁 Kunlik bonus", _old("settings", "daily_menu"), ("settings.daily",)),
            ("💤 Passiv daromad", _v2("passive"), ("settings.passive",)),
            ("🤝 Bonus va mukofotlar", _old("settings", "rewards_menu"), ("settings.rewards",)),
            ("📦 Paket limiti", _old("settings", "pack_limit"), ("settings.pack",)),
            ("💎 VIP", _old("settings", "vip_menu"), ("settings.vip",)),
            ("⭐ Stars", _old("stars", "list"), ("stars",)),
        ],
    },
    "gameplay": {
        "title": "🎮 O‘YINLAR",
        "desc": "Viktorina, mini-o‘yinlar, jang va mavsum sovrinlari.",
        "parent": None,
        "items": [
            ("🧠 Viktorina", _v2("quiz"), ("quiz",)),
            ("🎮 Mini-o‘yinlar", _v2("games"), ("games",)),
            ("⚔️ Jang", _v2("battle"), ("games",)),
            ("🏆 Mavsum", _v2("season"), ("season.new", "season.extend", "season.end")),
            ("🎴 Mavsum sovrin kartalari", _v2("sprize"), ("season.prizes",)),
        ],
    },
    "community": {
        "title": "👥 FOYDALANUVCHILAR",
        "desc": "Foydalanuvchi va guruhlarni boshqarish, majburiy obuna va referal.",
        "parent": None,
        "items": [
            ("👤 Foydalanuvchilar", _old("users", "menu"), ("users.view", "users.balance", "users.ban", "users.cards", "users.vip", "users.message")),
            ("🏘 Guruhlar", _v2("grp"), ("groups.drop_settings", "groups.message", "groups.block", "groups.remove")),
            ("📣 Majburiy obuna", _v2("channels"), ("channels",)),
            ("📢 Kanal va jamoa markazi", _v2("chub"), ("channels",)),
            ("🔗 Referal", _v2("ref"), ("users.referral",)),
            ("👋 Kirish matni", _old("settings", "welcome_edit"), ("settings.welcome",)),
        ],
    },
    "comms": {
        "title": "📣 ALOQA",
        "desc": "Murojaatlarga javob, hammaga xabar va reklama.",
        "parent": None,
        "items": [
            ("💬 Murojaatlar", _v2("support"), ("support",)),
            ("📢 Xabar yuborish", _v2("message"), ("message",)),
            ("📣 Reklama", _v2("reklama"), ("reklama",)),
        ],
    },
    "history": {
        "title": "📊 HISOBOTLAR",
        "desc": "Kim nima qilgani, savdolar va statistika.",
        "parent": None,
        "items": [
            ("📜 Tarix va savdolar", _v2("hist"), ("history",)),
            ("📊 Statistika", _v2("hist", "stat"), ("stats",)),
            ("📈 Faollik", _v2("report"), ("report",)),
            ("📋 Admin jurnali", _v2("logs"), ("logs",)),
        ],
    },
    "system": {
        "title": "⚙️ TIZIM",
        "desc": "Texnik rejim, adminlar ko‘rinishi, himoya va zaxira nusxa.",
        "parent": None,
        "items": [
            ("⚙️ Tizim sozlamalari", _v2("sys"), ("settings.maintenance", "settings.ranking")),
            ("👁 Adminlar ko‘rinishi", _v2("vis"), ("admins",)),
            ("🔐 Xavfsizlik", _v2("security"), ("security.ban", "security.maintenance", "security.resolve", "security.audit")),
            ("🚩 Soxta guruh himoyasi", _v2("fraud"), ("security.fraud",)),
            ("💾 Zaxira nusxa", _v2("memory"), ("memory",)),
        ],
    },
}

# Bosh admin ekranidagi toifalar: (kalit, sarlavha, kamida bittasi kerak bo‘lgan ruxsatlar)

ROOT_CATEGORIES: List[Tuple[str, str]] = [
    ("cards_evt", "🎴 Kartalar"),
    ("drop", "📡 Drop va event"),
    ("coin", "💰 Iqtisod"),
    ("gameplay", "🎮 O‘yinlar"),
    ("community", "👥 Foydalanuvchilar"),
    ("comms", "📣 Aloqa"),
    ("history", "📊 Hisobotlar"),
    ("system", "⚙️ Tizim"),
]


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
    m = PANEL[key]
    lines = [f"<b>{m['title']}</b>", "━━━━━━━━━━━━━━━"]
    if stats:
        lines += ["<blockquote>" + "\n".join(stats) + "</blockquote>"]
    lines += [f"<i>{m['desc']}</i>", "", "👇 Tanlang:"]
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
