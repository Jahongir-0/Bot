"""MAVSUM BALLARI: bitta shaffof jadval, kunlik limitlar (kimdir bir xil narsani takrorlab ball yig'masin),
Stars sarflaganlar va VIP obunachilarga ozgina ko'proq ball.

Reytingga faqat kamida 1 ta kartasi bor o'yinchilar kiradi.
"""
from __future__ import annotations

import math
from datetime import date
from typing import Dict, Tuple

# manba -> (bitta harakat uchun ball, shu manbadan kuniga olish mumkin bo'lgan eng ko'p ball, tavsif)
SEASON_POINTS: Dict[str, Tuple[int, int, str]] = {
    "drop": (12, 240, "🎴 Guruhda kartani birinchi bo‘lib topish"),
    "trade": (15, 75, "🤝 Almashish / savdoni yakunlash"),
    "quiz": (10, 150, "🧠 Viktorinada yutish"),
    "pack": (8, 40, "🎁 Paket ochish"),
    "store": (6, 36, "🏛 Bot do‘konidan karta olish"),
    "game": (3, 45, "🎲 Mini o‘yinlar"),
    "daily": (4, 4, "📅 Kunlik bonus"),
    "other": (2, 30, "✨ Boshqa faoliyat"),
}
STARS_BASE = 10          # har bir Stars to'lovi uchun asosiy ball
STARS_PER = 5            # har 5 Stars uchun +1 ball
STARS_MAX = 60           # bitta to'lovdan eng ko'pi
VIP_BONUS_PCT = 10       # VIP obunachilarga barcha ballga +10%

_USED: Dict[Tuple[int, str, date], int] = {}


def stars_points(stars: int) -> int:
    """Stars bilan xarid qilgan o'yinchiga beriladigan ball."""
    if stars <= 0:
        return 0
    return min(STARS_MAX, STARS_BASE + int(stars) // STARS_PER)


def vip_points(points: int) -> int:
    """VIP bonusi bilan yakuniy ball (kamida +1)."""
    if points <= 0:
        return points
    return points + max(1, math.ceil(points * VIP_BONUS_PCT / 100))


def apply_daily_cap(user_id: int, source: str, points: int, today: date) -> int:
    """Manba bo'yicha kunlik limitni qo'llaydi. Qolgan limitdan ortiq ball berilmaydi."""
    rule = SEASON_POINTS.get(source)
    if rule is None or points <= 0:
        return max(0, points)
    cap = rule[1]
    key = (user_id, source, today)
    used = _USED.get(key, 0)
    give = max(0, min(points, cap - used))
    if give:
        if len(_USED) > 50_000:
            _USED.clear()
        _USED[key] = used + give
    return give


def canonical_points(source: str, fallback: int) -> int:
    rule = SEASON_POINTS.get(source)
    return rule[0] if rule else fallback


def info_text() -> str:
    lines = ["📖 <b>BALLLAR QANDAY YIG‘ILADI?</b>", "━━━━━━━━━━━━━━━"]
    for src in ("drop", "trade", "quiz", "pack", "store", "game", "daily"):
        pts, cap, label = SEASON_POINTS[src]
        lines.append(label)
        lines.append(f"   <b>+{pts}</b> ball · kuniga ko‘pi bilan <b>{cap}</b> ball")
    lines += [
        "",
        f"⭐ <b>Stars bilan xarid</b> (event karta, coin, VIP, daraja): <b>+{STARS_BASE}</b> ball + har {STARS_PER} Stars uchun +1 (bir to‘lovga eng ko‘pi {STARS_MAX})",
        f"💎 <b>VIP obuna</b>: barcha ballga <b>+{VIP_BONUS_PCT}%</b>",
        "",
        "⚖️ <b>Adolat qoidalari</b>",
        "• <b>Mavsum bali = faollik balli + kolleksiya qiymati</b>: karta ko‘p va kuchli bo‘lsa — yuqorida",
        "• Reytingga faqat <b>kamida 1 ta kartasi bor</b> o‘yinchilar kiradi (kartasiz odam reytingda yo‘q)",
        "• Ikki akkaunt orasida karta aylantirib ball yig‘ib bo‘lmaydi: bir juftlik bilan 7 kunda 1 marta mukofot",
        "• Har bir manbadan kunlik limit bor — bitta narsani takrorlab ball yig‘ib bo‘lmaydi",
        "• Ball teng bo‘lsa: ko‘p karta topgan, keyin ko‘p XP yig‘gan yuqorida",
        "• Bloklangan o‘yinchilar reytingda ko‘rinmaydi",
    ]
    return "\n".join(lines)
