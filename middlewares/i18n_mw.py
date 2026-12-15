"""Chiqish xabarlarini foydalanuvchi (yoki guruh) tiliga o'giruvchi so'rov middleware'i."""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, Optional

from aiogram import BaseMiddleware
from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.types import InlineKeyboardMarkup

from utils.translator import current_lang, set_current_lang, translate_text

logger = logging.getLogger(__name__)

LANG_CACHE: Dict[int, str] = {}   # telegram_id -> til
GROUP_LANG: Dict[int, str] = {}   # chat_id (manfiy) -> guruh tili
_GROUP_LOADED = False


async def _load_group_langs() -> None:
    global _GROUP_LOADED
    _GROUP_LOADED = True
    try:
        from database.session import get_session
        from services.settings_service import SettingsService

        async with get_session() as session:
            raw = await SettingsService.get_value(session, "group_langs", {})
        if isinstance(raw, dict):
            for k, v in raw.items():
                try:
                    GROUP_LANG[int(k)] = str(v)
                except (TypeError, ValueError):
                    continue
    except Exception as exc:  # pragma: no cover
        logger.debug("group_langs yuklanmadi: %s", exc)


async def set_group_lang(chat_id: int, lang: str) -> None:
    from database.session import get_session
    from services.settings_service import SettingsService

    if not _GROUP_LOADED:
        await _load_group_langs()
    GROUP_LANG[int(chat_id)] = lang
    async with get_session() as session:
        await SettingsService.set_value(session, "group_langs", {str(k): v for k, v in GROUP_LANG.items()})
        await session.commit()


async def _user_lang(tg_id: int) -> Optional[str]:
    lang = LANG_CACHE.get(tg_id)
    if lang:
        return lang
    try:
        from sqlalchemy import select

        from database.session import get_session
        from models.user import User

        async with get_session() as session:
            lang = (await session.execute(select(User.language).where(User.telegram_id == tg_id))).scalar_one_or_none()
    except Exception:
        lang = None
    lang = lang or "uz"
    LANG_CACHE[tg_id] = lang
    return lang


async def lang_for_chat(chat_id: Any) -> str:
    """Qabul qiluvchi chat tili: shaxsiy chat — foydalanuvchi tili, guruh — guruh tili; noma'lum bo'lsa joriy yangilanish tili."""
    try:
        cid = int(chat_id)
    except (TypeError, ValueError):
        return current_lang()
    if cid > 0:
        return await _user_lang(cid) or "uz"
    if not _GROUP_LOADED:
        await _load_group_langs()
    return GROUP_LANG.get(cid, "uz")


_HTML_TAG = re.compile(r"<[^>]+>")
_LIMITS = {"text": 4096, "caption": 1024}


def _fit(original: str, translated: str, limit: int) -> str:
    """Tarjima Telegram chegarasidan oshsa asl matn yuboriladi (xabar umuman ketmay qolmasin)."""
    if len(_HTML_TAG.sub("", translated)) > limit >= len(_HTML_TAG.sub("", original)):
        return original
    return translated


def _tr_markup(markup: Any, lang: str) -> Any:
    if not isinstance(markup, InlineKeyboardMarkup):
        return markup
    rows = []
    changed = False
    for row in markup.inline_keyboard:
        new_row = []
        for btn in row:
            t = translate_text(btn.text, lang)
            if t != btn.text:
                changed = True
                btn = btn.model_copy(update={"text": t})
            new_row.append(btn)
        rows.append(new_row)
    return markup.model_copy(update={"inline_keyboard": rows}) if changed else markup


def _tr_result(res: Any, lang: str) -> Any:
    """Inline qidiruv natijasi (sarlavha, tavsif, matn, tugmalar)."""
    upd: Dict[str, Any] = {}
    for f in ("title", "description", "caption"):
        v = getattr(res, f, None)
        if isinstance(v, str):
            upd[f] = translate_text(v, lang)
    icc = getattr(res, "input_message_content", None)
    if icc is not None and isinstance(getattr(icc, "message_text", None), str):
        upd["input_message_content"] = icc.model_copy(update={"message_text": translate_text(icc.message_text, lang)})
    rm = getattr(res, "reply_markup", None)
    if rm is not None:
        upd["reply_markup"] = _tr_markup(rm, lang)
    return res.model_copy(update=upd) if upd else res


class InlineLangMiddleware(BaseMiddleware):
    """Inline qidiruv: natijalar so'rov yuborgan foydalanuvchi tilida chiqadi."""

    async def __call__(self, handler, event, data):
        try:
            user = getattr(event, "from_user", None)
            if user is not None:
                set_current_lang(await _user_lang(user.id))
        except Exception:
            pass
        return await handler(event, data)


class I18nRequestMiddleware(BaseRequestMiddleware):
    async def __call__(self, make_request, bot, method):
        try:
            chat_id = getattr(method, "chat_id", None)
            lang = await lang_for_chat(chat_id) if chat_id is not None else current_lang()
            if lang != "uz":
                for f in ("text", "caption", "title", "description", "question"):
                    v = getattr(method, f, None)
                    if isinstance(v, str) and v:
                        done_text = translate_text(v, lang)
                        setattr(method, f, _fit(v, done_text, _LIMITS[f]) if f in _LIMITS else done_text)
                # Telegram cheklovi: tugma bosilgandagi ogohlantirish 200 belgidan oshmasin
                if type(method).__name__ == "AnswerCallbackQuery":
                    alert = getattr(method, "text", None)
                    if isinstance(alert, str) and len(alert) > 200:
                        setattr(method, "text", alert[:199] + "…")
                # editMessageMedia / sendMediaGroup: izoh media obyektining ichida bo'ladi
                media = getattr(method, "media", None)
                if media is not None and not isinstance(media, str):
                    items = media if isinstance(media, list) else [media]
                    done = [
                        m.model_copy(update={"caption": _fit(m.caption, translate_text(m.caption, lang), 1024)})
                        if isinstance(getattr(m, "caption", None), str) else m
                        for m in items
                    ]
                    setattr(method, "media", done if isinstance(media, list) else done[0])
                rm = getattr(method, "reply_markup", None)
                if rm is not None:
                    setattr(method, "reply_markup", _tr_markup(rm, lang))
                results = getattr(method, "results", None)
                if isinstance(results, list):
                    setattr(method, "results", [_tr_result(r, lang) for r in results])
                prices = getattr(method, "prices", None)
                if isinstance(prices, list):
                    setattr(method, "prices", [p.model_copy(update={"label": translate_text(p.label, lang)}) for p in prices])
        except Exception as exc:  # tarjima xatosi xabar yuborishni to'xtatmasin
            logger.debug("i18n: %s", exc)
        return await make_request(bot, method)
