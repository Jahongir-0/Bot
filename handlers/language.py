"""Til tanlash: /lang buyrug'i va Sozlamalardagi «🌐 Til» tugmasi. Shaxsiy chatda — foydalanuvchi tili, guruhda — guruh tili."""
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import update

from database.session import get_session
from middlewares.i18n_mw import LANG_CACHE, set_group_lang
from models.user import User
from utils.callback_data import LangCb, NavCb
from utils.i18n import LANG_LABELS, SUPPORTED_LANGS
from utils.tg_helpers import edit_or_answer, is_super_admin
from utils.translator import set_current_lang

router = Router(name="language")

_TITLE = "🌐 Tilni tanlang / Choose language / Выберите язык"
_DONE = {
    "uz": "✅ Til o‘zgartirildi: O‘zbekcha",
    "en": "✅ Language changed: English",
    "ru": "✅ Язык изменён: Русский",
}
_HOME = {"uz": "🏠 Bosh menu", "en": "🏠 Main menu", "ru": "🏠 Главное меню"}


def _kb(owner: int, current: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for code in SUPPORTED_LANGS:
        mark = "✅ " if code == current else ""
        b.row(InlineKeyboardButton(text=f"{mark}{LANG_LABELS[code]}", callback_data=LangCb(owner_id=owner, lang=code).pack()))
    b.row(InlineKeyboardButton(text=_HOME.get(current, _HOME["uz"]), callback_data=NavCb(owner_id=owner, target="home").pack()))
    return b.as_markup()


async def _show(target, owner: int, current: str) -> None:
    await edit_or_answer(target, _TITLE, reply_markup=_kb(owner, current))


@router.message(Command("lang", "til", "language"))
async def cmd_lang(message: Message, db_user: User) -> None:
    await _show(message, message.from_user.id, getattr(db_user, "language", "uz") or "uz")


@router.callback_query(NavCb.filter(F.target == "lang_menu"))
async def cb_lang_menu(callback: CallbackQuery, db_user: User) -> None:
    await _show(callback, callback.from_user.id, getattr(db_user, "language", "uz") or "uz")


@router.callback_query(LangCb.filter())
async def cb_lang_set(callback: CallbackQuery, callback_data: LangCb, db_user: User) -> None:
    lang = callback_data.lang if callback_data.lang in SUPPORTED_LANGS else "uz"
    chat = callback.message.chat if callback.message else None
    if chat is not None and chat.type in ("group", "supergroup"):
        # Guruh tilini faqat guruh adminlari yoki bot adminlari o'zgartira oladi
        ok = is_super_admin(callback.from_user)
        if not ok:
            try:
                m = await callback.bot.get_chat_member(chat.id, callback.from_user.id)
                ok = m.status in ("creator", "administrator")
            except Exception:
                ok = False
        if not ok:
            await callback.answer("⛔ Faqat guruh adminlari tilni o‘zgartira oladi.", show_alert=True)
            return
        await set_group_lang(chat.id, lang)
        await edit_or_answer(callback, _DONE[lang] + {"uz": " (guruh)", "en": " (group)", "ru": " (группа)"}[lang])
        return
    async with get_session() as session:
        await session.execute(update(User).where(User.id == db_user.id).values(language=lang))
        await session.commit()
    LANG_CACHE[callback.from_user.id] = lang
    set_current_lang(lang)
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text=_HOME[lang], callback_data=NavCb(owner_id=callback.from_user.id, target="home").pack()))
    b.row(InlineKeyboardButton(text="🌐 " + LANG_LABELS[lang], callback_data=NavCb(owner_id=callback.from_user.id, target="lang_menu").pack()))
    await edit_or_answer(callback, _DONE[lang], reply_markup=b.as_markup())
