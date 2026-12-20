"""Guruhdagi xabarlarda @username yozilganda odamga bildirishnoma (ping/"atm") bormasligi uchun.

Muammo: reyting, karta egalari, g'oliblar ro'yxati kabi xabarlarda 10 ta odamning @username i yozilsa,
Telegram hammasiga "sizni belgilashdi" deb bildirishnoma yuborardi — boshqalar bundan norozi edi.

Yechim: guruhga ketadigan xabarlardagi @username ning "@" belgisidan keyin ko'zga ko'rinmaydigan belgi qo'yiladi.
Matn aynan o'sha ko'rinishda qoladi, lekin Telegram uni belgilash (mention) deb tanimaydi.
Botning o'z nomi (/buyruq@bot_nomi) va havolalar buzilmaydi.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Optional

from aiogram.client.session.middlewares.base import BaseRequestMiddleware

logger = logging.getLogger(__name__)

_INVISIBLE = "\u2060"  # WORD JOINER: ko'rinmaydi, lekin mention aniqlanishini buzadi
_MENTION = re.compile(r"(?<![\w/@.\u2060])@(?=[A-Za-z][A-Za-z0-9_]{3,})")


def defang_mentions(text: Optional[str], keep: Optional[str] = None) -> Optional[str]:
    """«@user» → «@<ko'rinmas>user». keep — buzilmasligi kerak bo'lgan username (botning o'zi)."""
    if not text or "@" not in text:
        return text
    keep_l = (keep or "").lstrip("@").lower()

    def _sub(m: "re.Match[str]") -> str:
        if keep_l:
            tail = text[m.end(): m.end() + len(keep_l)]
            if tail.lower() == keep_l:
                return m.group(0)
        return "@" + _INVISIBLE

    return _MENTION.sub(_sub, text)


class GroupMentionGuardMiddleware(BaseRequestMiddleware):
    async def __call__(self, make_request, bot, method) -> Any:
        try:
            chat_id = getattr(method, "chat_id", None)
            if isinstance(chat_id, int) and chat_id < 0:
                try:
                    keep = (await bot.me()).username
                except Exception:
                    keep = None
                for attr in ("text", "caption"):
                    val = getattr(method, attr, None)
                    if isinstance(val, str) and "@" in val:
                        setattr(method, attr, defang_mentions(val, keep))
        except Exception:  # pragma: no cover - xabar yuborilishini hech qachon to'xtatmaymiz
            logger.debug("Mention guard xatosi", exc_info=True)
        return await make_request(bot, method)
