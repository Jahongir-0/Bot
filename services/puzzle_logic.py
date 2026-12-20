"""Karta bo'laklari (puzzle) — sof mantiq: topshiriq turlari, qiyinlik darajalari, vazifalarni tuzish. aiogram/bazaga bog'liq emas."""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

# tur -> (topshiriq matni, birlik, baseline kerakmi)
TASK_TYPES: Dict[str, Tuple[str, str, bool]] = {
    "daily": ("🎁 Kunlik bonusni ketma-ket oling", "kun", False),
    "claim": ("🎴 Guruhda kartalarni birinchi bo‘lib toping", "ta", True),
    "quiz": ("🧠 Viktorinada yuting", "marta", True),
    "battle": ("⚔️ Karta jangida g‘alaba qozoning", "marta", True),
    "game": ("🎲 Mini o‘yinlarda yuting", "marta", True),
    "trade": ("🤝 Almashish yoki savdo qiling", "marta", True),
    "invite": ("👥 Do‘stlaringizni taklif qiling", "kishi", True),
}
# bo'laklar tartibi: avval soddalari
ORDER = ("daily", "claim", "quiz", "battle", "game", "trade", "invite")
PRESETS: Dict[str, Dict[str, int]] = {
    "easy": {"daily": 2, "claim": 1, "quiz": 1, "battle": 1, "game": 2, "trade": 1, "invite": 1},
    "medium": {"daily": 4, "claim": 3, "quiz": 2, "battle": 2, "game": 5, "trade": 1, "invite": 1},
    "hard": {"daily": 7, "claim": 8, "quiz": 5, "battle": 5, "game": 10, "trade": 3, "invite": 2},
}
DIFFICULTY_LABELS = {"easy": "🟢 Oson", "medium": "🟡 O‘rtacha", "hard": "🔴 Qiyin"}
MIN_PIECES, MAX_PIECES = 2, 6


def build_tasks(pieces: int, difficulty: str) -> List[Dict[str, Any]]:
    """N ta bo'lak uchun har xil turdagi topshiriqlar (takrorlanmaydi)."""
    pieces = max(MIN_PIECES, min(MAX_PIECES, int(pieces)))
    preset = PRESETS.get(difficulty, PRESETS["medium"])
    return [{"type": t, "target": preset[t]} for t in ORDER[:pieces]]


def task_text(task: Dict[str, Any]) -> str:
    label, _unit, _ = TASK_TYPES.get(task.get("type", ""), ("❔ Noma’lum topshiriq", "", False))
    return f"{label} — {int(task.get('target', 1))}×"


def progress_value(task_type: str, current: int, baseline: int) -> int:
    """Topshiriq bo'yicha bajarilgan miqdor (baseline'siz tur — joriy qiymat, qolganlari — farq)."""
    _, _, needs_base = TASK_TYPES.get(task_type, ("", "", True))
    return max(0, int(current) - (int(baseline) if needs_base else 0))


def board(claimed: List[int], total: int, ready: List[int]) -> str:
    """Puzzle taxtasi: 🟩 olingan, 🟨 olishga tayyor, ⬜ hali yo'q."""
    cells = []
    for i in range(total):
        cells.append("🟩" if i in claimed else ("🟨" if i in ready else "⬜"))
    return "".join(cells)


def bar(cur: int, target: int, width: int = 8) -> str:
    target = max(1, int(target))
    filled = int(round(min(1.0, cur / target) * width))
    return "▰" * filled + "▱" * (width - filled)
