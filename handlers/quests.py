"""Vazifalar: bo'limlarga ajratilgan (Kunlik · Haftalik · Obuna bonuslari · Asosiy yutuqlar)."""
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, ChatJoinRequest, InlineKeyboardButton, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database.session import get_session
from models.user import User
from services.bonus_sub_service import BonusSubService, channel_url, kind_label
from services.daily_quest_service import DailyQuestService
from services.quest_service import QuestService
from utils.callback_data import BonusSubCb, NavCb, QuestCb, SupCb
from utils.formatting import esc, fmt_coins, header
from utils.tg_helpers import edit_or_answer

router = Router(name="quests")


def _bar(cur: int, target: int, width: int = 8) -> str:
    target = max(1, target)
    filled = min(width, int(cur / target * width))
    return "▰" * filled + "▱" * (width - filled)


def _qcb(owner: int, action: str) -> str:
    return QuestCb(owner_id=owner, action=action).pack()


def _footer(b: InlineKeyboardBuilder, owner: int, back_to_menu: bool = True) -> None:
    row = []
    if back_to_menu:
        row.append(InlineKeyboardButton(text="⬅️ VAZIFALAR", callback_data=_qcb(owner, "view")))
    row.append(InlineKeyboardButton(text="🏠 BOSH MENU", callback_data=NavCb(owner_id=owner, target="home").pack()))
    b.row(*row)


# ------------------------------------------------------------------ bosh menyu
async def _show_menu(target, owner: int, db_user: User) -> None:
    async with get_session() as session:
        user = await session.get(User, db_user.id) or db_user
        d_items, d_all, d_bonus_taken, _ = await DailyQuestService.get(session, user, "d")
        w_items, w_all, w_bonus_taken, _ = await DailyQuestService.get(session, user, "w")
        main_items = await QuestService.get_user_quests(session, user)
        bot = getattr(target, "bot", None)
        subs = await BonusSubService.available(session, bot, int(user.telegram_id)) if bot else []
        await session.commit()

    def ready(items, all_done, bonus_taken) -> bool:
        return any(i.completed and not i.claimed for i in items) or (all_done and not bonus_taken)

    d_done = sum(1 for i in d_items if i.claimed)
    w_done = sum(1 for i in w_items if i.claimed)
    m_done = sum(1 for i in main_items if i.claimed)
    sub_coins = sum(int(c.bonus_coins) for c in subs)
    lines = [
        header("📋 <b>VAZIFALAR</b>"),
        "Bo‘limni tanlang — har biri alohida mukofot beradi:\n",
        f"📅 <b>Kunlik</b> — {d_done}/{len(d_items)} bajarildi (har kuni yangilanadi)",
        f"🗓 <b>Haftalik</b> — {w_done}/{len(w_items)} bajarildi (dushanba yangilanadi)",
        f"⭐ <b>Obuna bonuslari</b> — " + (f"{len(subs)} ta mavjud · jami <b>+{fmt_coins(sub_coins)} 🪙</b>" if subs else "hozircha yangi yo‘q"),
        f"🏆 <b>Asosiy yutuqlar</b> — {m_done}/{len(main_items)} bajarildi",
    ]
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text=("🔴 " if ready(d_items, d_all, d_bonus_taken) else "") + "📅 Kunlik vazifalar", callback_data=_qcb(owner, "daily")))
    b.row(InlineKeyboardButton(text=("🔴 " if ready(w_items, w_all, w_bonus_taken) else "") + "🗓 Haftalik vazifalar", callback_data=_qcb(owner, "weekly")))
    b.row(InlineKeyboardButton(text=("🔴 " if subs else "") + f"⭐ Obuna bonuslari{f' ({len(subs)})' if subs else ''}", callback_data=_qcb(owner, "subs")))
    b.row(InlineKeyboardButton(text=("🔴 " if any(i.completed and not i.claimed for i in main_items) else "") + "🏆 Asosiy yutuqlar", callback_data=_qcb(owner, "main")))
    b.row(
        InlineKeyboardButton(text="⬅️ O‘YINLAR", callback_data=NavCb(owner_id=owner, target="grp_play").pack()),
        InlineKeyboardButton(text="🏠 BOSH MENU", callback_data=NavCb(owner_id=owner, target="home").pack()),
    )
    await edit_or_answer(target, "\n".join(lines), reply_markup=b.as_markup())


# ------------------------------------------------------------------ kunlik / haftalik
async def _show_periodic(target, owner: int, db_user: User, kind: str) -> None:
    async with get_session() as session:
        user = await session.get(User, db_user.id) or db_user
        items, all_done, bonus_taken, bonus = await DailyQuestService.get(session, user, kind)
    title = "📅 <b>KUNLIK VAZIFALAR</b>" if kind == "d" else "🗓 <b>HAFTALIK VAZIFALAR</b>"
    claimable = sum(i.reward for i in items if i.completed and not i.claimed) + (bonus if all_done and not bonus_taken else 0)
    lines = [header(title)]
    for i in items:
        mark = "✅" if i.claimed else ("🎁" if i.completed else "▫️")
        lines.append(f"{mark} <b>{esc(i.title)}</b> — 🪙 {fmt_coins(i.reward)}")
        if not i.claimed:
            lines.append(f"   <code>{_bar(i.current, i.target)}</code> {i.current}/{i.target} · <i>{esc(i.desc)}</i>")
    lines.append(f"\n🎉 <b>Hammasini bajarsangiz</b> qo‘shimcha: <b>+{fmt_coins(bonus)} 🪙</b>" + (" ✅ olingan" if bonus_taken else ""))
    b = InlineKeyboardBuilder()
    if claimable > 0:
        b.row(InlineKeyboardButton(text=f"🎁 MUKOFOTNI OLISH (+{fmt_coins(claimable)} 🪙)", callback_data=_qcb(owner, "claim_d" if kind == "d" else "claim_w")))
    _footer(b, owner)
    await edit_or_answer(target, "\n".join(lines), reply_markup=b.as_markup())


# ------------------------------------------------------------------ asosiy yutuqlar (avvalgi vazifalar)
async def _show_main(target, owner: int, db_user: User) -> None:
    async with get_session() as session:
        fresh = await session.get(User, db_user.id)
        items = await QuestService.get_user_quests(session, fresh or db_user)

    ready = [q for q in items if q.completed and not q.claimed]
    todo = [q for q in items if not q.completed]
    done = [q for q in items if q.claimed]
    claimable_coins = sum(q.reward for q in ready)

    lines = [header("🏆 <b>ASOSIY YUTUQLAR</b>"), f"✅ Bajarilgan: <b>{len(done)}</b> / {len(items)}"]
    if ready:
        lines += ["", "🎁 <b>Mukofotni olishga tayyor</b>"]
        lines += [f"• {esc(q.title)} — <b>+{fmt_coins(q.reward)} 🪙</b>" for q in ready]
    if todo:
        lines += ["", "⏳ <b>Jarayonda</b>"]
        for q in todo:
            lines.append(f"{esc(q.title)}\n<code>{_bar(q.current, q.target)}</code> {q.current}/{q.target} · 🪙 {fmt_coins(q.reward)}")
            lines.append(f"<i>{esc(q.desc)}</i>")
    if done:
        lines += ["", "✅ <b>Tugatilgan</b>"]
        lines += [f"• {esc(q.title)}" for q in done]

    b = InlineKeyboardBuilder()
    if claimable_coins > 0:
        b.row(InlineKeyboardButton(text=f"🎁 MUKOFOTLARNI OLISH (+{fmt_coins(claimable_coins)} 🪙)", callback_data=_qcb(owner, "claim_all")))
    _footer(b, owner)
    await edit_or_answer(target, "\n".join(lines), reply_markup=b.as_markup())


# ------------------------------------------------------------------ obuna bonuslari
async def _show_subs(target, owner: int, db_user: User) -> None:
    async with get_session() as session:
        user = await session.get(User, db_user.id) or db_user
        subs = await BonusSubService.available(session, target.bot, int(user.telegram_id))
        await session.commit()
    lines = [
        header("⭐ <b>OBUNA BONUSLARI</b>"),
        "Kanal yoki guruhga obuna bo‘ling va <b>bir martalik coin</b> oling.",
        "Olingan bonuslar bu ro‘yxatdan o‘chadi, chiqib qayta kirsangiz coin qayta berilmaydi.\n",
    ]
    b = InlineKeyboardBuilder()
    if not subs:
        lines.append("📭 Hozircha yangi obuna bonusi yo‘q. Tez orada yangilari qo‘shiladi!")
    for ch in subs:
        b.row(InlineKeyboardButton(text=f"{kind_label(ch).split()[0]} {ch.title[:28]} · +{fmt_coins(ch.bonus_coins)} 🪙", callback_data=BonusSubCb(owner_id=owner, act="det", c=ch.id).pack()))
    lines.append("\n📣 <i>Siz ham o‘z kanalingiz yoki guruhingizni shu yerga qo‘shmoqchimisiz? «💬 Aloqa» bo‘limi orqali adminga yozing.</i>")
    b.row(InlineKeyboardButton(text="💬 Aloqa (reklama uchun)", callback_data=SupCb(owner_id=owner, act="v").pack()))
    _footer(b, owner)
    await edit_or_answer(target, "\n".join(lines), reply_markup=b.as_markup())


@router.callback_query(BonusSubCb.filter(F.act == "det"))
async def cb_sub_detail(callback: CallbackQuery, callback_data: BonusSubCb, db_user: User) -> None:
    owner = callback.from_user.id
    async with get_session() as session:
        from models.v2_features import ForcedChannel

        ch = await session.get(ForcedChannel, callback_data.c)
        if ch is None or ch.purpose != "bonus" or not ch.is_active:
            await callback.answer("Bu bonus endi mavjud emas.", show_alert=True)
            return
        if ch.channel_type == "external":
            await BonusSubService.mark_opened(session, owner, ch)
        await session.commit()
    url = channel_url(ch)
    steps = {
        "external": "1) «🔗 Ochish» tugmasi orqali o‘ting va obuna bo‘ling\n2) 20 soniyadan keyin «✅ Tekshirish» ni bosing",
        "join_request": "1) «🔗 Ochish» orqali kanalga <b>qo‘shilish so‘rovi</b>ni yuboring\n2) «✅ Tekshirish» ni bosing",
    }.get(ch.channel_type, "1) «🔗 Ochish» orqali obuna bo‘ling\n2) «✅ Tekshirish» ni bosing — coin darhol tushadi")
    text = (
        f"{kind_label(ch)}\n<b>{esc(ch.title)}</b>\n━━━━━━━━━━━━━━━\n"
        f"🎁 Mukofot: <b>+{fmt_coins(ch.bonus_coins)} 🪙</b> (bir marta)\n\n{steps}"
    )
    b = InlineKeyboardBuilder()
    if url:
        b.row(InlineKeyboardButton(text="🔗 Ochish", url=url))
    b.row(InlineKeyboardButton(text="✅ Tekshirish va coin olish", callback_data=BonusSubCb(owner_id=owner, act="claim", c=ch.id).pack()))
    b.row(InlineKeyboardButton(text="⬅️ Orqaga", callback_data=_qcb(owner, "subs")))
    await edit_or_answer(callback, text, reply_markup=b.as_markup())


@router.callback_query(BonusSubCb.filter(F.act == "claim"))
async def cb_sub_claim(callback: CallbackQuery, callback_data: BonusSubCb, db_user: User) -> None:
    async with get_session() as session:
        user = await session.get(User, db_user.id)
        ok, msg, coins = await BonusSubService.claim(session, callback.bot, user, callback_data.c)
        if ok:
            await session.commit()
        else:
            await session.rollback()
    await callback.answer(msg, show_alert=True)
    if ok:
        await _show_subs(callback, callback.from_user.id, db_user)


@router.chat_join_request()
async def on_join_request(event: ChatJoinRequest) -> None:
    """«Zayafkali» bonus kanallarga so'rov yuborganlarni eslab qoladi (keyin coin olish mumkin)."""
    try:
        async with get_session() as session:
            await BonusSubService.mark_join_request(session, event.from_user.id, event.chat.id)
            await session.commit()
    except Exception:
        pass


# ------------------------------------------------------------------ marshrutlar
@router.message(Command("quests", "vazifalar"))
async def cmd_quests(message: Message, db_user: User) -> None:
    await _show_menu(message, message.from_user.id, db_user)


@router.callback_query(NavCb.filter(F.target == "quests"))
@router.callback_query(QuestCb.filter(F.action == "view"))
async def cb_quests_view(callback: CallbackQuery, db_user: User) -> None:
    await _show_menu(callback, callback.from_user.id, db_user)


@router.callback_query(QuestCb.filter(F.action == "daily"))
async def cb_quests_daily(callback: CallbackQuery, db_user: User) -> None:
    await _show_periodic(callback, callback.from_user.id, db_user, "d")


@router.callback_query(QuestCb.filter(F.action == "weekly"))
async def cb_quests_weekly(callback: CallbackQuery, db_user: User) -> None:
    await _show_periodic(callback, callback.from_user.id, db_user, "w")


@router.callback_query(QuestCb.filter(F.action == "main"))
async def cb_quests_main(callback: CallbackQuery, db_user: User) -> None:
    await _show_main(callback, callback.from_user.id, db_user)


@router.callback_query(QuestCb.filter(F.action == "subs"))
async def cb_quests_subs(callback: CallbackQuery, db_user: User) -> None:
    await _show_subs(callback, callback.from_user.id, db_user)


@router.callback_query(QuestCb.filter(F.action.in_({"claim_d", "claim_w"})))
async def cb_quests_claim_periodic(callback: CallbackQuery, callback_data: QuestCb, db_user: User) -> None:
    kind = "d" if callback_data.action == "claim_d" else "w"
    async with get_session() as session:
        coins, n = await DailyQuestService.claim(session, db_user.id, kind)
        if coins > 0:
            await session.commit()
        else:
            await session.rollback()
    if coins <= 0:
        await callback.answer("Hozircha olishga tayyor mukofot yo‘q.", show_alert=True)
    else:
        await callback.answer(f"🎉 +{fmt_coins(coins)} 🪙 oldingiz!", show_alert=True)
    await _show_periodic(callback, callback.from_user.id, db_user, kind)


@router.callback_query(QuestCb.filter(F.action == "claim_all"))
async def cb_quests_claim_all(callback: CallbackQuery, db_user: User) -> None:
    async with get_session() as session:
        coins, titles = await QuestService.claim_all_quests(session, db_user.id)
        if coins > 0:
            await session.commit()
        else:
            await session.rollback()
    if coins <= 0:
        await callback.answer("Hozircha olishga tayyor vazifa mukofoti yo‘q.", show_alert=True)
    else:
        await callback.answer(f"🎉 {len(titles)} ta vazifa uchun +{fmt_coins(coins)} 🪙 oldingiz!", show_alert=True)
    await _show_main(callback, callback.from_user.id, db_user)
