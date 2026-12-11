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
        ("cards.delete", "🗑 O‘chirish / tiklash"),
        ("cards.give", "🎁 Userga berish"),
        ("cards.event", "🎯 Eventga qo‘shish"),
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

ALL_SUB_KEYS: Set[str] = {k for items in SUB_PERMISSIONS.values() for k, _ in items}
SUB_LABELS: Dict[str, str] = {k: v for items in SUB_PERMISSIONS.values() for k, v in items}

_AV2_CARDS: Dict[str, str] = {}
for _act in ("v", "view_start", "view_tabs", "titles", "titles_start", "mtitle", "jump", "srch_res", "search",
             "about", "owners", "hist", "card_det", "lvl_info"):
    _AV2_CARDS[_act] = "cards.view"
for _act in ("add_menu", "batch", "zip", "zip_sample", "jsonq", "jq_cancel", "jq_done", "jq_list", "jq_prompt", "jq_skip", "jq_undo"):
    _AV2_CARDS[_act] = "cards.add"
for _act in ("edit_pick", "edit_f", "edit_list", "edit_search", "set_mtype", "set_rank"):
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
    "menu": "users.view", "list": "users.view", "detail": "users.view", "search_prompt": "users.view",
    "add_coins": "users.balance", "sub_coins": "users.balance", "sub_all_coins": "users.balance", "sub_all_coins_do": "users.balance",
    "rem_all_cards": "users.cards", "rem_all_cards_do": "users.cards",
    "quick_ban": "users.ban", "quick_unban": "users.ban",
    "give_pick": "users.cards", "give_prev": "users.cards", "give_exec": "users.cards", "rem_pick": "users.cards", "rem_exec": "users.cards",
    "vip_menu": "users.vip", "vip_days": "users.vip", "vip_give": "users.vip", "vip_revoke": "users.vip",
    "msg_prompt": "users.message",
}

_ADM_CARDS: Dict[str, str] = {
    "menu": "cards.view",
    "add_start": "cards.add", "add_mtype": "cards.add", "add_rarity": "cards.add", "add_meta_skip": "cards.add",
    "delete_confirm": "cards.delete", "delete_exec": "cards.delete",
    "drop_pick_grp": "cards.drop", "drop_exec": "cards.drop",
}


def required_perm(callback_data: Optional[str]) -> Optional[str]:
    """callback_data uchun talab qilinadigan FUNKSIYA huquqi (xaritada bo'lmasa None — bo'lim tekshiruvi ishlayveradi)."""
    if not callback_data:
        return None
    parts = callback_data.split(":")
    prefix = parts[0]
    if prefix == "av2" and len(parts) > 3:
        sec, act = parts[2], parts[3]
        if sec == "cards":
            return _AV2_CARDS.get(act, "cards")
        if sec == "qadd":
            return "cards.add"
        if sec == "auction":
            return _AV2_AUCTION.get(act, "auction")
    elif prefix == "adm" and len(parts) > 3:
        sec, act = parts[2], parts[3]
        if sec == "users":
            return _ADM_USERS.get(act, "users")
        if sec == "ban":
            return "users.ban"
        if sec == "cards":
            return _ADM_CARDS.get(act, "cards")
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
