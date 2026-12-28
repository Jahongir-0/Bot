"""Karta drop, daraja va birlashtirish sozlamalari."""
from __future__ import annotations

from typing import Optional

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from admin.filters import IsAdminFilter, has_admin_perm
from database.session import get_session
from services.card_level_service import CardLevelService
from services.gameplay_service import GameplayService
from utils.callback_data import AdminCb, AdmV2Cb
from utils.formatting import esc, header
from utils.tg_helpers import NotCommandFilter, edit_or_answer

router = Router(name="admin_card_rules")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())

SEC = "crules"


class AdminCardRulesStates(StatesGroup):
    waiting_val = State()


LEVEL_FIELDS = {
    "max_level": ("📈 Maksimal daraja", lambda v: f"{int(v)}"),
    "coin_cost_factor": ("🪙 Daraja narxi omili", lambda v: f"x{float(v):g}"),
    "dup_refund_percent": ("🔁 Maksimal darajada dublikat qaytimi", lambda v: f"{int(v)}%"),
    "bot_sell_level_bonus_pct": ("🤖 Botga sotish: daraja bonusi", lambda v: f"+{int(v)}% / lvl"),
    "stars_per_level": ("⭐ Stars narxi (har daraja)", lambda v: f"{int(v)} ⭐"),
    "stars_max_level": ("⭐ Stars bilan maksimal daraja", lambda v: f"{int(v)}"),
}

POWER_FIELDS = {
    "power_step": ("💪 Har darajadagi kuch o‘sishi", lambda v: f"+{int(float(v) * 100)}%"),
    "power_per_1000": ("💰 1000 coin uchun kuch", lambda v: f"{int(v)} kuch"),
    "power_max": ("🚀 Maksimal kuch (0 = cheklovsiz)", lambda v: f"{int(v):,}"),
    "power_event_pct": ("🎟 Event karta kuch foizi", lambda v: f"{int(v)}%"),
}


def _pct(mult: float) -> str:
    return "🚫 tushmaydi" if mult <= 0 else f"{mult * 100:g}%"


async def _perm(callback: CallbackQuery, admin_perms: Optional[set]) -> bool:
    if not has_admin_perm(callback.from_user, admin_perms, "ranks"):
        await callback.answer("⛔ Bu bo‘limga ruxsatingiz yo‘q.", show_alert=True)
        return False
    return True


async def _render_merge(target, owner: int, ranks: list[dict], cfg: dict) -> None:
    builder = InlineKeyboardBuilder()
    pairs = cfg.get("merge_pairs") if isinstance(cfg.get("merge_pairs"), dict) else {}
    sorted_ranks = sorted(ranks, key=lambda rank: int(rank.get("order", 99)))
    lines = [
        header("🔮 <b>KARTALARNI BIRLASHTIRISH</b>"),
        f"Holat: <b>{'🟢 Yoqilgan' if cfg['merge_enabled'] else '🔴 O‘chirilgan'}</b>",
        f"Kunlik limit: <b>{cfg['merge_daily_limit'] or 'Cheklovsiz'} ta</b>",
        f"Standart karta soni: <b>{cfg['merge_count']} ta</b>",
        "",
        "<b>Har bir rank o‘tishini alohida tahrirlang:</b>",
    ]
    builder.row(
        InlineKeyboardButton(
            text="🔴 O‘chirish" if cfg["merge_enabled"] else "🟢 Yoqish",
            callback_data=AdmV2Cb(owner_id=owner, sec=SEC, act="mtog").pack(),
        ),
        InlineKeyboardButton(
            text=f"📅 Kunlik: {cfg['merge_daily_limit'] or '∞'}",
            callback_data=AdmV2Cb(owner_id=owner, sec=SEC, act="ed", ext="merge_daily_limit").pack(),
        ),
    )
    builder.row(InlineKeyboardButton(
        text=f"🔢 Standart: {cfg['merge_count']} ta",
        callback_data=AdmV2Cb(owner_id=owner, sec=SEC, act="ed", ext="merge_count").pack(),
    ))
    for source, target_rank in zip(sorted_ranks, sorted_ranks[1:]):
        order = int(source.get("order", 0))
        enabled = bool(pairs.get(str(order), True))
        cost = int(cfg.get(f"merge_cost_{order}", cfg["merge_count"]))
        state = "🟢 ON" if enabled and cost > 0 else "🔴 OFF"
        shown = f"{cost} ta" if cost > 0 else "O‘chiq"
        lines.append(
            f"{source.get('emoji', '⭐')} {esc(source['name'])} → "
            f"{target_rank.get('emoji', '⭐')} {esc(target_rank['name'])}: "
            f"<b>{shown}</b> · {state}"
        )
        builder.row(
            InlineKeyboardButton(
                text=f"✏️ {source['name']} → {target_rank['name']}: {shown}"[:60],
                callback_data=AdmV2Cb(
                    owner_id=owner, sec=SEC, act="ed", tid=order, ext=f"merge_cost_{order}"
                ).pack(),
            ),
            InlineKeyboardButton(
                text=state,
                callback_data=AdmV2Cb(owner_id=owner, sec=SEC, act="pair", tid=order).pack(),
            ),
        )
    builder.row(
        InlineKeyboardButton(text="⬅️ Sozlamalar", callback_data=AdmV2Cb(owner_id=owner, sec=SEC, act="v").pack()),
        InlineKeyboardButton(text="⭐ Ranklar", callback_data=AdmV2Cb(owner_id=owner, sec="ranks", act="v").pack()),
    )
    await edit_or_answer(target, "\n".join(lines), reply_markup=builder.as_markup())


async def _render(target, owner: int, mode: str = "") -> None:
    async with get_session() as session:
        ranks = await GameplayService.get_rank_definitions(session)
        cfg = await CardLevelService.get_config(session)
        mults = await CardLevelService.get_drop_mults(session)

    if mode == "merge":
        await _render_merge(target, owner, ranks, cfg)
        return

    builder = InlineKeyboardBuilder()
    if mode in {"drop", "level", "power"}:
        lines = [header("⚙️ <b>KARTA SOZLAMALARI</b>")]
        if mode == "drop":
            lines.append("<b>Rank bo‘yicha tushish ko‘paytiruvchisi</b>")
            for rank in ranks:
                order = int(rank.get("order", 0))
                mult = CardLevelService.mult_for(mults, order)
                lines.append(f"{rank.get('emoji', '⭐')} {esc(rank['name'])} — <b>{_pct(mult)}</b>")
                builder.row(InlineKeyboardButton(
                    text=f"✏️ {rank.get('emoji', '⭐')} {rank['name']}: {_pct(mult)}"[:60],
                    callback_data=AdmV2Cb(owner_id=owner, sec=SEC, act="med", tid=order).pack(),
                ))
        else:
            fields = LEVEL_FIELDS if mode == "level" else POWER_FIELDS
            for key, (label, formatter) in fields.items():
                lines.append(f"{label}: <b>{formatter(cfg[key])}</b>")
                builder.row(InlineKeyboardButton(
                    text=f"✏️ {label}: {formatter(cfg[key])}"[:60],
                    callback_data=AdmV2Cb(owner_id=owner, sec=SEC, act="ed", ext=key).pack(),
                ))
        builder.row(InlineKeyboardButton(
            text="⬅️ Barcha sozlamalar",
            callback_data=AdmV2Cb(owner_id=owner, sec=SEC, act="v").pack(),
        ))
        await edit_or_answer(target, "\n".join(lines), reply_markup=builder.as_markup())
        return

    builder.row(
        InlineKeyboardButton(
            text="🔮 Birlashtirish",
            callback_data=AdmV2Cb(owner_id=owner, sec=SEC, act="v", ext="merge").pack(),
        ),
        InlineKeyboardButton(
            text="🎲 Rank bo‘yicha tushish",
            callback_data=AdmV2Cb(owner_id=owner, sec=SEC, act="v", ext="drop").pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="📈 Daraja va narx",
            callback_data=AdmV2Cb(owner_id=owner, sec=SEC, act="v", ext="level").pack(),
        ),
        InlineKeyboardButton(
            text="💪 Kuch",
            callback_data=AdmV2Cb(owner_id=owner, sec=SEC, act="v", ext="power").pack(),
        ),
    )
    builder.row(InlineKeyboardButton(
        text="⭐ Ranklarni boshqarish",
        callback_data=AdmV2Cb(owner_id=owner, sec="ranks", act="v").pack(),
    ))
    builder.row(InlineKeyboardButton(
        text="🛡 Admin Panel",
        callback_data=AdminCb(owner_id=owner, section="home").pack(),
    ))
    await edit_or_answer(
        target,
        header("🎯 <b>KARTA SOZLAMALARI</b>") + "\n\n"
        "Kerakli bo‘limni tanlang. Har biri alohida va tushunarli tuzilgan.",
        reply_markup=builder.as_markup(),
    )


@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act == "v")))
async def cb_rules_home(
    callback: CallbackQuery,
    callback_data: AdmV2Cb,
    state: FSMContext,
    admin_perms: Optional[set] = None,
) -> None:
    await state.clear()
    if await _perm(callback, admin_perms):
        await _render(callback, callback.from_user.id, callback_data.ext)


@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act == "med")))
async def cb_rules_mult(
    callback: CallbackQuery,
    callback_data: AdmV2Cb,
    state: FSMContext,
    admin_perms: Optional[set] = None,
) -> None:
    if not await _perm(callback, admin_perms):
        return
    await state.set_state(AdminCardRulesStates.waiting_val)
    await state.update_data(
        owner_tg_id=callback.from_user.id,
        cr_field="rank_drop_mult",
        cr_order=callback_data.tid,
        cr_mode="drop",
    )
    await edit_or_answer(
        callback,
        "🎲 Bu rankning tushish ko‘paytiruvchisini foiz bilan yozing:\n\n"
        "<code>0</code> — umuman tushmaydi\n<code>5</code> — 5%\n<code>100</code> — 100%",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="❌ Bekor",
                callback_data=AdmV2Cb(owner_id=callback.from_user.id, sec=SEC, act="v", ext="drop").pack(),
            )
        ]]),
    )


@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & F.act.in_({"mtog", "pair"})))
async def cb_rules_merge_toggle(
    callback: CallbackQuery, callback_data: AdmV2Cb, admin_perms: Optional[set] = None
) -> None:
    if not await _perm(callback, admin_perms):
        return
    async with get_session() as session:
        cfg = await CardLevelService.get_config(session)
        if callback_data.act == "mtog":
            await CardLevelService.set_config_value(session, "merge_enabled", not cfg["merge_enabled"])
        else:
            pairs = dict(cfg.get("merge_pairs") or {})
            key = str(callback_data.tid)
            pairs[key] = not bool(pairs.get(key, True))
            await CardLevelService.set_config_value(session, "merge_pairs", pairs)
        await session.commit()
    await _render(callback, callback.from_user.id, "merge")


@router.callback_query(AdmV2Cb.filter((F.sec == SEC) & (F.act == "ed")))
async def cb_rules_edit_prompt(
    callback: CallbackQuery,
    callback_data: AdmV2Cb,
    state: FSMContext,
    admin_perms: Optional[set] = None,
) -> None:
    if not await _perm(callback, admin_perms):
        return
    key = callback_data.ext
    prompts = {
        "coin_cost_factor": "🪙 Daraja ko‘tarish narxi omilini yozing (masalan: 0.5, 1.0, 1.5):",
        "stars_per_level": "⭐ Har bir daraja uchun Stars narxini yozing:",
        "bot_sell_level_bonus_pct": "🤖 Daraja boshiga bonus foizini yozing (0–100):",
        "max_level": "📈 Maksimal karta darajasini yozing (2–50):",
        "dup_refund_percent": "🔁 Maksimal darajada dublikat qaytim foizini yozing (0–100):",
        "stars_max_level": "⭐ Stars bilan maksimal darajani yozing (1–50):",
        "power_step": "💪 Har darajadagi kuch o‘sish foizini yozing (0–300, masalan: 15):",
        "power_per_1000": "💰 Har 1000 coin rank qiymati uchun necha kuch qo‘shilsin? (1–1000)",
        "power_max": "🚀 Maksimal kuchni yozing (0 = cheklovsiz, eng ko‘pi 1 milliard):",
        "power_event_pct": "🎟 Event karta kuchi oddiy formuladan necha foiz bo‘lsin? (1–300)",
        "merge_daily_limit": "📅 Kuniga nechta birlashtirish bo‘lsin?\n\n5 — kuniga 5 ta\n0 — cheklovsiz",
        "merge_count": "🔢 Birlashtirish uchun standart nechta karta kerak? (2–20)",
    }
    if key.startswith("merge_cost_"):
        prompts[key] = "🔮 Bu rank o‘tishi uchun nechta karta kerak?\n\n5 — 5 ta karta\n0 — o‘tishni o‘chirish"
    if key not in prompts:
        await callback.answer("Noma’lum maydon", show_alert=True)
        return
    mode = "merge" if key.startswith("merge_") else ("power" if key in POWER_FIELDS else "level")
    await state.set_state(AdminCardRulesStates.waiting_val)
    await state.update_data(owner_tg_id=callback.from_user.id, cr_field=key, cr_mode=mode)
    cancel = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="❌ Bekor",
            callback_data=AdmV2Cb(owner_id=callback.from_user.id, sec=SEC, act="v", ext=mode).pack(),
        )
    ]])
    await edit_or_answer(callback, prompts[key], reply_markup=cancel)


@router.message(AdminCardRulesStates.waiting_val, NotCommandFilter())
async def fsm_rules_val(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return
    key = str(data.get("cr_field") or "")
    raw = (message.text or "").strip().replace(",", ".").replace(" ", "")
    try:
        if key == "coin_cost_factor":
            value = float(raw)
            if not 0.05 <= value <= 20:
                raise ValueError("0.05 dan 20 gacha qiymat kiriting.")
        elif key == "stars_per_level":
            value = int(float(raw))
            if not 1 <= value <= 10_000:
                raise ValueError("1 dan 10,000 gacha butun son kiriting.")
        elif key in {"bot_sell_level_bonus_pct", "dup_refund_percent"}:
            value = int(raw)
            if not 0 <= value <= 100:
                raise ValueError("0 dan 100 gacha foiz kiriting.")
        elif key in {"max_level", "stars_max_level"}:
            value = int(raw)
            lower = 2 if key == "max_level" else 1
            if not lower <= value <= 50:
                raise ValueError(f"{lower} dan 50 gacha butun son kiriting.")
        elif key == "power_step":
            percent = float(raw)
            if not 0 <= percent <= 300:
                raise ValueError("0 dan 300 gacha foiz kiriting.")
            value = percent / 100
        elif key == "rank_drop_mult":
            value = float(raw)
            if not 0 <= value <= 500:
                raise ValueError("0 dan 500 gacha foiz kiriting.")
        elif key == "power_per_1000":
            value = int(raw)
            if not 1 <= value <= 1000:
                raise ValueError("1 dan 1000 gacha butun son kiriting.")
        elif key == "power_max":
            value = int(raw)
            if not 0 <= value <= 1_000_000_000:
                raise ValueError("0 dan 1,000,000,000 gacha butun son kiriting.")
        elif key == "power_event_pct":
            value = int(raw)
            if not 1 <= value <= 300:
                raise ValueError("1 dan 300 gacha butun son kiriting.")
        elif key == "merge_daily_limit":
            value = int(raw)
            if not 0 <= value <= 50:
                raise ValueError("0 dan 50 gacha butun son kiriting.")
        elif key == "merge_count" or key.startswith("merge_cost_"):
            value = int(raw)
            if key == "merge_count" and not 2 <= value <= 20:
                raise ValueError("2 dan 20 gacha butun son kiriting.")
            if key.startswith("merge_cost_") and not 0 <= value <= 20:
                raise ValueError("0 dan 20 gacha butun son kiriting.")
        else:
            await state.clear()
            return
    except ValueError as exc:
        await message.answer(f"⚠️ {esc(str(exc))}")
        return
    await state.clear()
    async with get_session() as session:
        if key == "rank_drop_mult":
            await CardLevelService.set_drop_mult(session, int(data.get("cr_order") or 0), value / 100)
        else:
            await CardLevelService.set_config_value(session, key, value)
        await session.commit()
    await _render(message, message.from_user.id, str(data.get("cr_mode") or ""))
