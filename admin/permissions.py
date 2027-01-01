"""Admin huquqlari: bo'lim darajasi (masalan «cards») va FUNKSIYA darajasi («cards.add», «cards.delete»...).

- Bo'lim kaliti (cards) berilsa — shu bo'limning HAMMA funksiyalari ruxsat etiladi.
- Faqat funksiya kalitlari (cards.add, cards.give...) berilsa — faqat shular ishlaydi, bo'lim menyusiga kirish ham ochiladi.
- Xaritada yo'q amal bo'lim darajasidagi to'liq huquqni talab qiladi (xavfsiz standart).
"""
from __future__ import annotations

from typing import Dict, List, Optional, Set, Tuple

# bo'lim -> [(funksiya kaliti, nomi)]
SUB_PERMISSIONS: Dict[str, List[Tuple[str, str]]] = {
    "cards": [
        ("cards.view", "👁 Ko‘rish / qidirish"),
        ("cards.add", "➕ Karta qo‘shish"),
        ("cards.edit", "✏️ Tahrirlash"),
        ("cards.level", "⭐ Daraja / tur"),
        ("cards.power", "💪 Kuchni o‘zgartirish"),
        ("cards.delete", "🗑 O‘chirish / tiklash"),
        ("cards.give", "🎁 Userga berish"),
        ("cards.event", "🎯 Eventga qo‘shish"),
        ("cards.botstore", "🏛 Bot do‘koni (admin)"),
        ("cards.drop", "📤 Guruhga tashlash"),
    ],
    "auction": [
        ("auction.view", "👁 Ko‘rish"),
        ("auction.create", "➕ Auksion yaratish"),
        ("auction.edit", "✏️ Tahrir / yakunlash"),
        ("auction.cancel", "⛔ Bekor qilish"),
        ("auction.settings", "⚙️ Sozlamalar"),
    ],
    "users": [
        ("users.view", "👁 Ko‘rish / qidirish"),
        ("users.balance", "🪙 Balans o‘zgartirish"),
        ("users.ban", "🚫 Ban / unban"),
        ("users.cards", "🎴 Karta berish / olish"),
        ("users.vip", "💎 VIP berish"),
        ("users.message", "✉️ Xabar yuborish"),
    ],
}

# Qolgan bo'limlar: funksiya -> (label, [(prefiks, bo'lim, amal), ...]).
# Xaritada yo'q amallar (menyu, ro'yxat, keyingi qadamlar) bo'limga kirish huquqi bor har bir admin uchun ochiq,
# shuning uchun funksiyaning bosqichlari uzilib qolmaydi.
_FINE_SPEC: Dict[str, List[Tuple[str, str, List[Tuple[str, str, List[str]]]]]] = {
    "admins": [
        ("admins.add", "➕ Admin qo‘shish", [("av2", "admins", ["add_search", "add_id", "add_pick", "pick_u", "set_role"])]),
        ("admins.edit", "✏️ Ruxsatlarni tahrirlash", [("av2", "admins", ["edit_p", "psup", "ptog", "ptogs", "pfun", "psave", "pback"])]),
        ("admins.delete", "🗑 Adminni o‘chirish", [("av2", "admins", ["del"])]),
    ],
    "channels": [
        ("channels.add", "➕ Kanal / guruh / havola qo‘shish", [("av2", "channels", ["add", "purp", "mode", "days", "bcoin", "jr"])]),
        ("channels.toggle", "🔄 Yoqish / o‘chirib qo‘yish", [("av2", "channels", ["tog"])]),
        ("channels.delete", "🗑 O‘chirish", [("av2", "channels", ["del"])]),
    ],
    "events": [
        ("events.create", "➕ Limitli event yaratish", [("adm", "evt", ["pick", "dur", "go", "card", "ptype", "pstars", "etgt"])]),
        ("events.stop", "⏹ Eventni to‘xtatish", [("adm", "evt", ["stop"])]),
        ("events.bonus", "⚡ Bonus event (ko‘paytirgich)", [("adm", "events", ["bonus_menu", "bonus_new", "bonus_rar", "bonus_go", "bonus_stop"])]),
    ],
    "groups": [
        ("groups.drop_settings", "⚙️ Drop sozlamalari (kunlik soni, avto)", [("adm", "groups", ["toggle_drop", "toggle_auto", "drop_dec", "drop_set", "drop_inc"])]),
        ("groups.drop_now", "⚡ Hozir karta tashlash", [("adm", "groups", ["drop_now"]), ("av2", "groups", ["drop_go", "pick_card"])]),
        ("groups.message", "✉️ Guruhga xabar yuborish", [("adm", "groups", ["msg_prompt"])]),
        ("groups.remove", "❌ Guruhni o‘chirish", [("adm", "groups", ["remove_prompt"])]),
        ("groups.block", "🚫 Guruhni bloklash / blokdan chiqarish", [("adm", "groups", ["block_prompt", "unblock"])]),
        ("groups.schedule", "📅 Drop jadvali / navbatdagi karta", [("adm", "schedule", ["overview", "group_view", "regen", "slot_prio"]), ("adm", "priority", ["view", "clear"])]),
    ],
    "settings": [
        ("settings.daily", "🎁 Kunlik bonus sozlamalari", [("adm", "settings", ["daily_menu", "daily_ed", "daily_card_tog"])]),
        ("settings.pack", "📦 Paket limiti", [("adm", "settings", ["pack_limit"])]),
        ("settings.commission", "💸 Komissiya", [("av2", "econ", ["comm", "comm_ed", "comm_tog"])]),
        ("settings.botmarket", "🏛 Bot Market", [("av2", "econ", ["bs", "bs_tog", "disc"])]),
        ("settings.passive", "💤 Passiv daromad", [("av2", "passive", ["*"])]),
        ("settings.coin_gift", "💸 Coin yuborish sozlamalari", [("adm", "settings", ["cg_menu", "cg_tog", "cg_ed"])]),
        ("settings.rewards", "⚙️ Mukofot sozlamalari", [("adm", "settings", ["rewards_menu", "grp_ed", "grp_tog", "edit_ref_inviter", "edit_ref_invitee"])]),
        ("settings.drop_rules", "📡 Drop qoidalari", [("adm", "settings", ["drop_rules", "dr_tog_ann", "dr_ed"])]),
        ("settings.vip", "💎 VIP narxlari", [("adm", "settings", ["vip_menu", "vip_ed"])]),
        ("settings.welcome", "👋 Kirish matni", [("adm", "settings", ["welcome_edit"])]),
        ("settings.maintenance", "🛠 Texnik rejim", [("av2", "sys", ["maint"])]),
        ("settings.ranking", "🏆 Reyting ko‘rinishi", [("av2", "sys", ["rank"])]),
    ],
    "stars": [
        ("stars.add", "➕ Yangi tarif qo‘shish", [("adm", "stars", ["add"])]),
        ("stars.edit", "✏️ Tarifni tahrirlash", [("adm", "stars", ["edit"])]),
        ("stars.delete", "🗑 Tarifni o‘chirish", [("adm", "stars", ["del", "del_ok"])]),
    ],
    "quiz": [
        ("quiz.create", "➕ Viktorina yaratish", [("av2", "quiz", ["new", "rv_title", "rv_coins", "q_more", "q_scope", "rv_ok", "rv_qt", "rv_qo", "rv_qd", "rv", "q_done", "scope_all", "scope_grp", "when_now", "when_sched", "coins_p", "q_ans", "rv_q", "set_grp", "rv_qc"])]),
        ("quiz.toggle", "🔄 Yoqish / o‘chirish", [("av2", "quiz", ["tog"])]),
        ("quiz.clone", "📋 Qayta o‘tkazish", [("av2", "quiz", ["clone", "clone_go"])]),
        ("quiz.delete", "🗑 O‘chirish", [("av2", "quiz", ["del"])]),
    ],
    "games": [
        ("games.toggle", "🔄 O‘yinni yoqish / o‘chirish", [("av2", "games", ["tog"])]),
        ("games.edit", "✏️ O‘yin sozlamalari", [("av2", "games", ["ed"])]),
    ],
    "history": [
        ("history.user", "📜 Foydalanuvchi tarixi", [("av2", "hist", ["usr"])]),
        ("history.balance", "⚖️ Coin balansi", [("av2", "hist", ["bal"])]),
        ("history.shop", "🛒 Do‘kon tarixi", [("av2", "hist", ["tx"])]),
    ],
    "message": [
        ("message.send", "📨 Xabar yuborish / rejalash", [("av2", "message", ["who", "when_now", "when_sched"])]),
    ],
    "ranks": [
        ("ranks.add", "➕ Yangi rank", [("av2", "ranks", ["add"])]),
        ("ranks.edit", "✏️ Rankni tahrirlash / 100% ga moslash", [("av2", "ranks", ["ef", "norm"])]),
        ("ranks.delete", "🗑 Rankni o‘chirish", [("av2", "ranks", ["del"])]),
    ],
    "reklama": [
        ("reklama.add", "➕ Reklama qo‘shish", [("av2", "reklama", ["add"])]),
        ("reklama.toggle", "🔄 Yoqish / o‘chirish", [("av2", "reklama", ["tog"])]),
        ("reklama.edit", "✏️ Matn / joy / vaqtni tahrirlash", [("av2", "reklama", ["edtxt", "edplc", "eddur"])]),
        ("reklama.delete", "🗑 O‘chirish", [("av2", "reklama", ["del"])]),
    ],
    "season": [
        ("season.new", "➕ Yangi mavsum boshlash", [("av2", "season", ["new", "days_p"])]),
        ("season.extend", "⏳ Muddatni uzaytirish", [("av2", "season", ["ext_menu", "ext_go"])]),
        ("season.end", "🏁 Mavsumni yakunlash", [("av2", "season", ["end_conf", "end_go"])]),
        ("season.prizes", "🏆 Sezon sovrin kartalari", [("av2", "sprize", ["*"])]),
    ],
    "security": [
        ("security.ban", "🚫 Ban (vaqtli / umrbod)", [("av2", "security", ["ban_start", "ban_type", "ban_dur"])]),
        ("security.maintenance", "🛠 Texnik rejim", [("av2", "security", ["maint"])]),
        ("security.resolve", "✅ Shikoyatni yopish", [("av2", "security", ["res"])]),
        ("security.audit", "🔎 Qattiq tekshiruv (guruh / akkaunt)", [("av2", "audit", ["*"])]),
        ("security.fraud", "🕵️ Antifrod: mukofot / rad etish", [("av2", "fraud", ["*"])]),
    ],
    "memory": [
        ("memory.backup", "💾 Zaxira nusxa olish", [("av2", "memory", ["backup_now"])]),
        ("memory.download", "⬇️ Zaxirani yuklab olish", [("av2", "memory", ["dl", "date_q"])]),
        ("memory.restore", "♻️ Zaxiradan tiklash", [("av2", "memory", ["restore"])]),
        ("memory.clean", "🧹 Eski zaxiralarni tozalash", [("av2", "memory", ["clean"])]),
    ],
    "users": [
        ("users.referral", "🔗 Referal tizimi", [("av2", "ref", ["*"])]),
    ],
    "support": [
        ("support.reply", "✍️ Murojaatga javob berish", [("av2", "support", ["reply"])]),
        ("support.close", "🔒 Murojaatni yopish", [("av2", "support", ["close"])]),
    ],
}
_FINE_MAP: Dict[Tuple[str, str, str], str] = {}
_FINE_SEC_WILDCARD: Dict[Tuple[str, str], str] = {}
for _section, _items in _FINE_SPEC.items():
    SUB_PERMISSIONS.setdefault(_section, [])
    for _key, _label, _targets in _items:
        SUB_PERMISSIONS[_section].append((_key, _label))
        for _pfx, _sec, _acts in _targets:
            for _a in _acts:
                if _a == "*":
                    _FINE_SEC_WILDCARD[(_pfx, _sec)] = _key
                else:
                    _FINE_MAP[(_pfx, _sec, _a)] = _key

for _a in ("v", "go", "cancel", "list", "ch", "pick", "mode", "gift_go"):  # ko'pchilikka coin — balans huquqi bilan
    _FINE_MAP[("av2", "bulkcoin", _a)] = "users.balance"

ALL_SUB_KEYS: Set[str] = {k for items in SUB_PERMISSIONS.values() for k, _ in items}
SUB_LABELS: Dict[str, str] = {k: v for items in SUB_PERMISSIONS.values() for k, v in items}

_AV2_CARDS: Dict[str, str] = {}
for _act in ("v", "view_start", "view_tabs", "titles", "titles_start", "mtitle", "jump", "srch_res", "search",
             "about", "owners", "hist", "card_det", "lvl_info", "nbr"):
    _AV2_CARDS[_act] = "cards.view"
for _act in ("add_menu", "jsonq", "jq_cancel", "jq_done", "jq_list", "jq_prompt", "jq_skip", "jq_undo",
             "quick", "qpick", "qrank", "qback", "qskip", "qdone"):
    _AV2_CARDS[_act] = "cards.add"
for _act in ("edit_pick", "edit_f", "edit_list", "edit_search", "set_mtype", "set_rank",
             "chsync", "ani_ref", "ani_ok"):
    _AV2_CARDS[_act] = "cards.edit"
for _act in ("lvl_inc", "lvl_dec", "elem"):
    _AV2_CARDS[_act] = "cards.level"
for _act in ("del_one", "del_list", "del_search", "restore"):
    _AV2_CARDS[_act] = "cards.delete"
for _act in ("give_u", "give_us", "give_go"):
    _AV2_CARDS[_act] = "cards.give"
_AV2_CARDS["evt_go"] = "cards.event"

_AV2_AUCTION: Dict[str, str] = {
    "v": "auction.view", "det": "auction.view", "hist": "auction.view", "srch": "auction.view",
    "cfg": "auction.settings", "cfg_snipe": "auction.settings",
    "ext_h": "auction.edit", "ed_f": "auction.edit", "fin": "auction.edit",
    "can": "auction.cancel",
    "pick_card": "auction.create", "new_card": "auction.create", "dur": "auction.create", "step": "auction.create",
}

_ADM_USERS: Dict[str, str] = {
    "menu": "users", "list": "users", "detail": "users", "search_prompt": "users",
    "add_coins": "users.balance", "sub_coins": "users.balance", "sub_all_coins": "users.balance", "sub_all_coins_do": "users.balance",
    "rem_all_cards": "users.cards", "rem_all_cards_do": "users.cards",
    "quick_ban": "users.ban", "quick_unban": "users.ban",
    "give_pick": "users.cards", "give_find": "users.cards", "give_clear": "users.cards", "give_prev": "users.cards", "give_exec": "users.cards", "rem_pick": "users.cards", "rem_exec": "users.cards",
    "vip_menu": "users.vip", "vip_days": "users.vip", "vip_give": "users.vip", "vip_revoke": "users.vip",
    "msg_prompt": "users.message",
}

_ADM_CARDS: Dict[str, str] = {
    "menu": "cards.view",
    "add_start": "cards.add", "add_mtype": "cards.add", "add_rarity": "cards.add", "add_meta_skip": "cards.add",
    "delete_confirm": "cards.delete", "delete_exec": "cards.delete",
    "drop_pick_grp": "cards.drop", "drop_exec": "cards.drop",
}


# «adm:» bo'limi -> huquq bo'limi. Xaritada alohida ko'rsatilmagan amal ham shu huquqni talab qiladi.
_ADM_SECTIONS: Dict[str, str] = {
    "settings": "settings",
    "stars": "stars",
    "events": "events",
    "evt": "events",
    "groups": "groups",
    "schedule": "groups",
    "priority": "groups",
}


def required_perm(callback_data: Optional[str]) -> Optional[str]:
    """callback_data uchun talab qilinadigan FUNKSIYA huquqi (xaritada bo'lmasa None — bo'lim tekshiruvi ishlayveradi)."""
    if not callback_data:
        return None
    parts = callback_data.split(":")
    prefix = parts[0]
    if prefix in ("av2", "adm") and len(parts) > 3:
        fine = _FINE_MAP.get((prefix, parts[2], parts[3])) or _FINE_SEC_WILDCARD.get((prefix, parts[2]))
        if fine:
            return fine
    if prefix == "sug" and len(parts) > 2 and parts[2] in ("adm", "ok", "no"):
        return "cards.add"
    if prefix == "av2" and len(parts) > 3:
        sec, act = parts[2], parts[3]
        if sec == "chub" and act.startswith("quiz"):
            return "quiz"  # kanal viktorinasi ham «Viktorina» huquqi bilan boshqariladi
        if sec == "crules":
            ext = parts[5] if len(parts) > 5 else ""
            return {"power": "cards.power", "drop": "cards.drop"}.get(ext, "cards.level")
        if sec == "cards":
            if act == "view_start" and len(parts) > 5 and parts[5] == "deleted":
                return "cards.delete"
            return _AV2_CARDS.get(act, "cards")
        if sec == "auction":
            return _AV2_AUCTION.get(act, "auction")
    elif prefix == "bst" and len(parts) > 2 and parts[2].startswith("adm"):
        return "cards.botstore"
    elif prefix == "adm" and len(parts) > 3:
        sec, act = parts[2], parts[3]
        if sec == "users":
            return _ADM_USERS.get(act, "users")
        if sec == "ban":
            return "users.ban"
        if sec == "cards":
            return _ADM_CARDS.get(act, "cards")
        return _ADM_SECTIONS.get(sec)
    return None


def perm_ok(perms: Optional[Set[str]], key: str, is_super: bool = False) -> bool:
    """«cards.add» ruxsatini tekshiradi: to'liq «cards» yoki aynan «cards.add» bo'lsa ruxsat."""
    if is_super:
        return True
    perms = perms or set()
    if key in perms:
        return True
    if "." in key:
        return key.split(".", 1)[0] in perms
    return any(p.startswith(key + ".") for p in perms)


def normalize_toggle(perms: Set[str], key: str) -> Set[str]:
    """Huquq tugmasi bosilganda to'plamni yangilaydi (bo'lim ↔ funksiyalar o'zaro to'g'ri o'tadi)."""
    perms = set(perms)
    if key in SUB_LABELS:  # funksiya
        parent = key.split(".", 1)[0]
        if parent in perms:  # to'liq bo'lim berilgan edi: faqat shu funksiyani olib tashlaymiz, qolganlari qoladi
            perms.discard(parent)
            perms |= {k for k, _ in SUB_PERMISSIONS[parent]} - {key}
        elif key in perms:
            perms.discard(key)
        else:
            perms.add(key)
        return perms
    # bo'lim
    if key in perms:
        perms.discard(key)
    else:
        perms.add(key)
        for sk, _ in SUB_PERMISSIONS.get(key, []):
            perms.discard(sk)  # to'liq bo'lim — alohida funksiyalar kerak emas
    return perms
