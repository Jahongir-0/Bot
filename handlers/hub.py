"""Bosh menyudagi markaz sahifalari: Savdo markazi va O‘yinlar markazi."""
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from database.session import get_session
from keyboards.main_menu import games_hub_kb, savdo_hub_kb
from services.gameplay_service import GameplayService
from utils.page_picker import picker_grid
from utils.callback_data import NavCb
from utils.game_catalog import ADMIN_GAMES
from utils.tg_helpers import edit_or_answer

router = Router(name="hub")

SAVDO_TEXT = (
    "🛒 <b>SAVDO MARKAZI</b>\n\n"
    "🛒 <b>Market</b> — sotib olish va sotish\n"
    "🏛 <b>Bot do‘koni</b> — botga sotish yoki botdan olish\n"
    "🔨 <b>Auksion</b> — eng yuqori narx yutadi\n"
    "🎯 <b>Event</b> — cheklangan maxsus kartalar\n"
    "🤝 <b>Almashish</b> — kartaga karta\n"
    "🎁 <b>Sovg‘a</b> — karta yoki coin yuborish\n"
    "📩 <b>Takliflar</b> — kelgan va yuborgan takliflaringiz (adashgan bo‘lsa bekor qilish mumkin)\n\n"
    "💡 <i>Kartangizni sotish uchun: 🎴 Kartalarim bo‘limiga kiring.</i>"
)


def _games_flags(cfg: dict) -> tuple[bool, bool]:
    """(mini o‘yinlardan kamida bittasi yoqilganmi, paketlar yoqilganmi)"""
    has_games = any(bool(cfg.get(g["toggle"], True)) for g in ADMIN_GAMES if g["key"] != "pack")
    has_pack = bool(cfg.get("pack_enabled", True)) and int(cfg.get("pack_daily_limit", 1)) > 0
    return has_games, has_pack


def games_hub_text(has_games: bool, has_pack: bool) -> str:
    lines = ["🎮 <b>O‘YINLAR MARKAZI</b>", "", "O‘ynang va coin yutib oling!", ""]
    if has_games:
        lines.append("🎲 <b>Mini o‘yinlar</b> — slot, dart, sandiq va boshqalar")
    lines += [
        "🧠 <b>Viktorina</b> — savolga javob bering",
        "⚔️ <b>Jang</b> — kartalaringiz bilan duel",
        "🧩 <b>Puzzle</b> — karta bo‘laklarini yig‘ing",
        "📋 <b>Vazifalar</b> — bajaring va mukofot oling",
    ]
    if has_pack:
        lines.append("🎁 <b>Paketlar</b> — tasodifiy karta oching")
    return "\n".join(lines)


@router.callback_query(NavCb.filter(F.target == "savdo"))
async def cb_savdo_hub(callback: CallbackQuery) -> None:
    await edit_or_answer(callback, SAVDO_TEXT, reply_markup=savdo_hub_kb(callback.from_user.id))


@router.message(Command("savdo", "shop"))
async def cmd_savdo_hub(message: Message) -> None:
    await message.answer(SAVDO_TEXT, reply_markup=savdo_hub_kb(message.from_user.id))


@router.callback_query(NavCb.filter(F.target == "grp_play"))
async def cb_games_hub(callback: CallbackQuery) -> None:
    async with get_session() as session:
        cfg = await GameplayService.get_game_config(session)
    has_games, has_pack = _games_flags(cfg)
    await edit_or_answer(
        callback,
        games_hub_text(has_games, has_pack),
        reply_markup=games_hub_kb(callback.from_user.id, has_games, has_pack),
    )


@router.callback_query(F.data == "noop")
async def cb_noop(callback: CallbackQuery) -> None:
    """Sahifa raqami kabi ma'lumot tugmalari: «yuklanmoqda» belgisi osilib qolmasin."""
    await callback.answer()


@router.callback_query(F.data.startswith("pg:"))
async def cb_page_picker(callback: CallbackQuery) -> None:
    """«3/12» bosildi: xabar matni o'zgarmaydi, faqat tugmalar o'rniga sahifa raqamlari chiqadi."""
    try:
        _prefix, owner, page, pages, field = callback.data.split(":")
        grid = picker_grid(callback.message.reply_markup, int(owner), int(page), int(pages), int(field))
    except (ValueError, AttributeError):
        grid = None
    if grid is None:
        await callback.answer("Ro‘yxatni qaytadan oching.", show_alert=True)
        return
    await callback.answer("Sahifani tanlang")
    await callback.message.edit_reply_markup(reply_markup=grid)
