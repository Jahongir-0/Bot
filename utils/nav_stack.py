"""Navigatsiya tarixi: «⬅️ Orqaga» tugmasi AYNAN kirgan joyga qaytaradi.

Muammo: ko'p ekranlarda «orqaga» tugmasi qattiq (hardcoded) manzilga olib borardi. Karta qidiruvdan
ochilsa ham, bozordan ochilsa ham «orqaga» kartalar ro'yxatiga otib yuborardi.

Yechim: har bir (chat, foydalanuvchi) uchun ko'rilgan ekranlar (callback_data) tarixi saqlanadi.
«⬅️ ...» tugmasi bosilganda joriy ekran tarixdan olib tashlanadi va oldingi ekranning callback'i
qayta bajariladi (sahifa raqami, filtr, qidiruv natijasi — hammasi o'sha holatda tiklanadi).

Xavfsizlik: faqat «ko'rish» (view) callback'lari tarixga yoziladi. Sotib olish, tasdiqlash, yuborish,
o'chirish kabi amallar HECH QACHON qayta bajarilmaydi. Tarixda yo'q ekranlar (masalan, matn yozib
chiqqan qidiruv natijasi) uchun eski, dasturchi belgilagan «orqaga» manzili ishlayveradi.
"""
from __future__ import annotations

import time
from typing import Dict, List, Optional, Tuple

SENTINEL = "~msg~"  # xabar (matn/buyruq) orqali ochilgan, callback bilan tiklab bo'lmaydigan ekran belgisi
_MAX_STACK = 40
_TTL = 12 * 3600
_MAX_KEYS = 60_000

# prefix -> (action maydonlari indekslari, ko'rish (view) amallari, joyida yangilanadigan amallar)
# callback_data: "prefix:owner:field2:field3:..." (parts[0]=prefix, parts[1]=owner_id)
_SPEC: Dict[str, Tuple[Tuple[int, ...], frozenset, frozenset]] = {
    "nav": ((2,), frozenset({
        "home", "profile", "cards", "ranking", "income", "market", "savdo", "search", "grp_play", "packs",
        "quests", "referral", "settings", "stars", "help", "event", "battle", "give", "give_card",
        "grp_trade", "grp_vip", "daily", "lang_menu",
    }), frozenset({"set_ntf_tog"})),
    "col": ((2,), frozenset({
        "view", "v2_list", "anime_list", "by_anime", "anime_open", "char_list", "char_open", "card_detail",
        "by_rarity", "about", "my_search_p", "merge",
    }), frozenset({"toggle_fav", "toggle_show", "unlock_uc"})),
    "mkt": ((2,), frozenset({"view", "list", "my_listings", "bot_list"}), frozenset()),
    "srch": ((2,), frozenset({"cat", "inspect", "menu", "results", "random"}), frozenset()),
    "ofr": ((2,), frozenset({"incoming", "mine"}), frozenset()),
    "rnk": ((), frozenset({"*"}), frozenset()),
    "btl": ((2,), frozenset({"home", "pick", "top"}), frozenset({"tog", "auto", "clear", "reroll"})),
    "dul": ((2,), frozenset({"pick"}), frozenset({"tog", "auto"})),
    "qst": ((2,), frozenset({"view", "main", "daily", "weekly", "subs"}), frozenset({"claim_all", "claim_d", "claim_w"})),
    "bsb": ((2,), frozenset({"det"}), frozenset({"claim"})),
    "str": ((2,), frozenset({"shop"}), frozenset()),
    "gm": ((2,), frozenset({"v", "dice", "flip", "lucky", "slots", "mines", "wheel", "chest", "an", "seq"}), frozenset()),
    "auc": ((2,), frozenset({"v", "det", "mine", "f_adm", "f_usr"}), frozenset()),
    "wsh": ((2,), frozenset({"v", "top"}), frozenset()),
    "vip": ((2,), frozenset({"v"}), frozenset()),
    "ach": ((2,), frozenset({"v", "frames", "season"}), frozenset()),
    "sup": ((2,), frozenset({"v", "view"}), frozenset()),
    "trd": ((2,), frozenset({"v"}), frozenset()),
    "ntf": ((2,), frozenset({"v"}), frozenset({"read_all"})),
    "pck": ((2,), frozenset({"v"}), frozenset()),
    "bst": ((2,), frozenset({"v", "buy_list", "buy_det", "sell_list", "sell_det"}), frozenset()),
    "qz": ((2,), frozenset({"v", "hist", "intro"}), frozenset()),
    "adm": ((3,), frozenset({"view", "list", "detail", "group_view", "overview"}), frozenset()),
    "av2": ((3,), frozenset({
        "v", "list", "card_det", "view_tabs", "top", "rec", "stat", "about", "owners", "hist",
        "g_list", "g_det", "u_list", "u_det", "pick_rank", "pick_card", "card", "pitem", "hist", "dv",
    }), frozenset()),
}

# Tarixga yoziladi (joriy ekran sifatida), lekin «orqaga» orqali QAYTA bajarilmaydi (qayta bajarish amal qiladi)
_NO_REPLAY_ACTS = {"nav:daily"}

# stack[(chat_id, user_id)] = {"s": [data,...], "cur": bool, "t": ts}
_STACKS: Dict[Tuple[int, int], dict] = {}


def classify(data: str) -> Tuple[str, str]:
    """callback_data ni ('view'|'inplace'|'other', family) ga ajratadi. family = prefix:amal (sahifasiz)."""
    if not data or data == SENTINEL:
        return "other", ""
    parts = data.split(":")
    prefix = parts[0]
    spec = _SPEC.get(prefix)
    if spec is None:
        return "other", ""
    idxs, views, inplace = spec
    if not idxs:  # butun prefix «ko'rish»
        return ("view", prefix) if "*" in views else ("other", "")
    try:
        acts = [parts[i] for i in idxs]
    except IndexError:
        return "other", ""
    act = acts[-1]
    if prefix == "nav" and act == "home":
        return "view", "nav:home"
    family = f"{prefix}:{':'.join(acts)}"
    if prefix in ("adm", "av2"):
        # admin: bo'lim (parts[2]) + amal (parts[3]); bo'lim ham family ga kiradi
        family = f"{prefix}:{parts[2] if len(parts) > 2 else ''}:{act}"
    if act in views:
        return "view", family
    if act in inplace:
        return "inplace", family
    return "other", family


def _key(chat_id: int, user_id: int) -> Tuple[int, int]:
    return int(chat_id), int(user_id)


def _slot(chat_id: int, user_id: int) -> dict:
    now = time.monotonic()
    if len(_STACKS) > _MAX_KEYS:
        for k in sorted(_STACKS, key=lambda x: _STACKS[x]["t"])[: _MAX_KEYS // 2]:
            _STACKS.pop(k, None)
    k = _key(chat_id, user_id)
    slot = _STACKS.get(k)
    if slot is None or now - slot["t"] > _TTL:
        slot = {"s": [], "cur": False, "t": now}
        _STACKS[k] = slot
    slot["t"] = now
    return slot


def reset(chat_id: int, user_id: int) -> None:
    _STACKS.pop(_key(chat_id, user_id), None)


def note_message(chat_id: int, user_id: int) -> None:
    """Foydalanuvchi matn/buyruq yozdi: shundan keyingi ekran callback bilan tiklanmaydi."""
    slot = _slot(chat_id, user_id)
    if slot["s"] and slot["s"][-1] != SENTINEL:
        slot["s"].append(SENTINEL)
        del slot["s"][:-_MAX_STACK]
    slot["cur"] = False


def note_callback(chat_id: int, user_id: int, data: str) -> None:
    """Oddiy (orqaga bo'lmagan) callback bosildi: tarixni yangilaydi."""
    kind, family = classify(data)
    slot = _slot(chat_id, user_id)
    st: List[str] = slot["s"]
    if kind == "view":
        if family == "nav:home":
            slot["s"] = [data]
        else:
            top_kind, top_family = classify(st[-1]) if st else ("other", "")
            if st and slot["cur"] and top_kind == "view" and top_family == family:
                st[-1] = data  # shu bo'lim ichida sahifa/filtr almashdi: almashtiramiz
            elif st and st[-1] == data and slot["cur"]:
                pass
            else:
                st.append(data)
                del st[:-_MAX_STACK]
        slot["cur"] = True
    elif kind == "inplace":
        pass  # ekran joyida yangilandi, tarix o'zgarmaydi
    else:
        # tasdiqlash/amal ekrani: tarixga yozilmaydi, joriy ekran tarixda emas
        slot["cur"] = False


def resolve_back(chat_id: int, user_id: int) -> Optional[str]:
    """«Orqaga» bosilganda qaytariladigan callback_data. None bo'lsa — eski (qattiq) manzil ishlaydi."""
    k = _key(chat_id, user_id)
    slot = _STACKS.get(k)
    if slot is None or time.monotonic() - slot["t"] > _TTL:
        return None
    st: List[str] = slot["s"]
    if not st:
        return None
    if slot["cur"]:
        st.pop()  # joriy ekranni olib tashlaymiz
    while st and st[-1] != SENTINEL and classify(st[-1])[1] in _NO_REPLAY_ACTS:
        st.pop()  # qayta bajarilmaydigan ekran (masalan kunlik bonus): bir pog'ona yuqoriga
    if not st:
        slot["cur"] = False
        return None
    target = st[-1]
    if target == SENTINEL:
        slot["cur"] = False
        return None  # xabar orqali ochilgan ekran: dasturchi belgilagan manzil ishlaydi
    kind, _ = classify(target)
    if kind != "view":
        slot["cur"] = False
        return None
    slot["cur"] = True
    return target


def is_back_text(text: Optional[str]) -> bool:
    """«⬅️ Orqaga», «⬅️ Karta», «⬅️ ORQAGA (ro'yxat)» kabi tugmalar. Sahifalash (faqat «⬅️») emas."""
    t = (text or "").strip()
    if not t.startswith(("⬅️", "⬅", "🔙", "◀️")):
        return False
    rest = t.lstrip("⬅️⬅🔙◀️ ").strip()
    if not rest or rest.isdigit():
        return False
    low = rest.lower()
    if low.startswith(("oldingi", "prev")):
        return False
    return True
