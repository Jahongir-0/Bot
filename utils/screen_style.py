"""Oynalar uchun yagona sarlavha uslubi: «EMOJI <b>SARLAVHA</b>» ostiga ajratuvchi chiziq."""
from __future__ import annotations

import re
from typing import Optional

DIVIDER = "━━━━━━━━━━━━━━━"
# Faqat BOSH HARFLI sarlavha (ichida kichik harf yo'q) va undan keyin bo'sh qator
_TITLE = re.compile(r"\A([^\w<\n]{0,8}<b>[^<>a-z\n]{4,60}</b>[^\w<\n]{0,8})\n\n")


def style_header(text: str) -> Optional[str]:
    """Chiziq qo'shilgan matn; o'zgarish kerak bo'lmasa None."""
    match = _TITLE.match(text or "")
    if not match:
        return None
    styled = f"{match[1]}\n{DIVIDER}\n{text[match.end():]}"
    return styled if len(styled) <= 4096 else None
