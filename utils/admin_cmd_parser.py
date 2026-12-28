"""Bosh admin guruhda foydalanuvchi xabariga REPLY qilib yozadigan oddiy matn buyruqlari.

Misollar:
    +500            → 500 coin berish          -200 → 200 coin ayirish
    1000 coin       → 1000 coin berish         2k / 1.5k / 1m → 2000 / 1500 / 1 000 000
    30 kun ban      → 30 kunga ban             ban → umrbod ban        bandan ol → bandan chiqarish
    karta berish    → karta tanlash paneli     karta gojo / karta epic → ism yoki rank bo'yicha qidirish
    info            → foydalanuvchi paneli     vip → VIP berish

Qoida: faqat qat'iy shakldagi gaplar buyruq hisoblanadi. Oddiy suhbat ("ban qilaman senga", "+ salom")
buyruq EMAS — adashib biror odam ban bo'lib qolmasligi uchun.
Bu modul sof Python (aiogram/bazaga bog'liq emas), shuning uchun alohida sinovdan o'tkaziladi.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

MAX_COINS = 1_000_000_000_000
MAX_BAN_HOURS = 24 * 365 * 10

_APOS = re.compile(r"[‘’ʻ`´]")
_NUM = r"(\d{1,3}(?:[ _.,]\d{3})+|\d+(?:[.,]\d+)?)\s*(k|m|ming|mln|million)?"
_COIN = r"(?:coin\w*|koin\w*|tanga\w*|🪙|so'?m|sum)"
_GIVE = r"(?:ber\w*|qo'?sh\w*|tashla\w*|o'?tkaz\w*)"
_TAKE = r"(?:ol\w*|ayir\w*|yech\w*|kamaytir\w*)"
_SIGN_PLUS = "+＋"
_SIGN_MINUS = "-−–—"

_DUR_UNITS = {"soat": 1, "kun": 24, "hafta": 24 * 7, "oy": 24 * 30, "yil": 24 * 365}
_DUR = r"(\d{1,4})\s*(soat|kun|hafta|oy|yil)\w*"

_RE_SIGNED = re.compile(rf"^([{re.escape(_SIGN_PLUS + _SIGN_MINUS)}])\s*{_NUM}\s*(?:{_COIN})?\s*(?:{_GIVE})?$")
_RE_NUM_COIN = re.compile(rf"^{_NUM}\s*{_COIN}\s*(?:({_GIVE})|({_TAKE}))?$")
_RE_COIN_NUM = re.compile(rf"^{_COIN}\s*([{re.escape(_SIGN_PLUS + _SIGN_MINUS)}])?\s*{_NUM}$")

_RE_UNBAN = re.compile(
    r"^(?:unban|bandan\s+(?:ol|olib|chiqar|chiqarish|chiqarib)\w*|ban(?:ni)?\s+(?:ol|olib\s+tashla|bekor)\w*)$"
)
_RE_BAN = re.compile(
    rf"^(?:(?:{_DUR})\s*(?:lik|ga|li)?\s*|(?P<perm1>umrbod|abadiy)\s*)?"
    rf"(?:ban|blok|bloklash|bloklang)\s*(?:ber\w*|qil\w*|ayla\w*)?"
    rf"\s*(?:(?:{_DUR})\s*(?:lik|ga|li)?|(?P<perm2>umrbod|abadiy))?"
    rf"\s*(?:(?:sabab|:)\s*(?P<reason>.+))?$"
)
_RE_INFO = re.compile(r"^(?:info|panel|profil|profile|malumot|ma'lumot|admin)$")
_RE_VIP = re.compile(r"^vip(?:\s+ber\w*)?$")
_RE_CARD = re.compile(r"^(?:karta|kartani|kartа)\s*(?:ber\w*)?\s*(?P<q>.*)$")


@dataclass(frozen=True)
class AdminCmd:
    kind: str                 # coins | ban | unban | info | vip | give_card
    amount: int = 0           # coins: musbat — berish, manfiy — ayirish
    hours: Optional[int] = None   # ban: None = umrbod
    reason: str = ""
    query: str = ""           # give_card: ism / rank / karta kodi


def normalize(text: str) -> str:
    t = _APOS.sub("'", (text or "").strip().lower())
    return re.sub(r"\s+", " ", t).strip(" .!")


def parse_amount(num: str, suffix: Optional[str]) -> Optional[int]:
    """'1 000' → 1000, '2.5' + 'k' → 2500. Suffiksiz kasr son — noaniq, shuning uchun None."""
    num = (num or "").strip()
    if not num:
        return None
    mult = {"k": 1_000, "ming": 1_000, "m": 1_000_000, "mln": 1_000_000, "million": 1_000_000}.get(suffix or "", 1)
    if suffix:
        clean = num.replace(" ", "").replace("_", "").replace(",", ".")
        try:
            val = int(round(float(clean) * mult))
        except ValueError:
            return None
    else:
        if re.fullmatch(r"\d+[.,]\d+", num) and not re.fullmatch(r"\d{1,3}([.,]\d{3})+", num):
            return None
        clean = re.sub(r"[ _.,]", "", num)
        if not clean.isdigit():
            return None
        val = int(clean)
    return val if 0 < val <= MAX_COINS else None


def _hours(n: str, unit: str) -> Optional[int]:
    try:
        h = int(n) * _DUR_UNITS[unit]
    except (ValueError, KeyError):
        return None
    return h if 0 < h <= MAX_BAN_HOURS else None


def parse_admin_text(text: str) -> Optional[AdminCmd]:
    """Matnni buyruqqa aylantiradi; buyruq bo'lmasa None."""
    t = normalize(text)
    if not t or len(t) > 80 or t.startswith("/"):
        return None

    m = _RE_SIGNED.match(t)
    if m:
        amt = parse_amount(m.group(2), m.group(3))
        if amt is None:
            return None
        return AdminCmd("coins", amount=-amt if m.group(1) in _SIGN_MINUS else amt)

    m = _RE_NUM_COIN.match(t)
    if m:
        amt = parse_amount(m.group(1), m.group(2))
        if amt is None:
            return None
        return AdminCmd("coins", amount=-amt if m.group(4) else amt)

    m = _RE_COIN_NUM.match(t)
    if m:
        amt = parse_amount(m.group(2), m.group(3))
        if amt is None:
            return None
        return AdminCmd("coins", amount=-amt if m.group(1) and m.group(1) in _SIGN_MINUS else amt)

    if _RE_UNBAN.match(t):
        return AdminCmd("unban")

    m = _RE_BAN.match(t)
    if m:
        gd = m.groups()
        # (n1, unit1, perm1, n2, unit2, perm2, reason) — nomlangan guruhlar bilan ishlaymiz
        n1, u1, n2, u2 = gd[0], gd[1], gd[3], gd[4]
        n, u = (n1, u1) if n1 else (n2, u2)
        hours = _hours(n, u) if n else None
        if n and hours is None:
            return None  # "0 kun ban" kabi noto'g'ri muddat — buyruq emas
        reason = (m.group("reason") or "").strip()
        return AdminCmd("ban", hours=hours, reason=reason[:200])

    if _RE_INFO.match(t):
        return AdminCmd("info")
    if _RE_VIP.match(t):
        return AdminCmd("vip")

    m = _RE_CARD.match(t)
    if m:
        return AdminCmd("give_card", query=m.group("q").strip()[:60])
    return None
