import logging
import urllib.parse

from typing import Optional

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, ChatMemberUpdated, InlineKeyboardButton, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database.session import get_session
from keyboards.main_menu import back_home_kb, help_kb, main_menu_kb
from models.user import User
from services.community_service import CommunityService
from models.base import ensure_utc, utcnow
from services.drop_service import DropService
from services.group_policy_service import GroupPolicyService
from services.gameplay_service import GameplayService
from services.welcome_bonus_service import WelcomeBonusService, new_user_text
from services.ranking_service import RankingService
from services.settings_service import SettingsService
from services.user_service import UserService
from utils.callback_data import NavCb
from utils.constants import get_rank_name_by_order, get_rarity_meta, sync_runtime_ranks
from utils.formatting import LINE, esc, fmt_coins, format_card_block, header
from utils.tg_helpers import append_private_ad, edit_or_answer, is_admin_user, send_card_message

logger = logging.getLogger(__name__)
router = Router(name="start")

WELCOME_TEXT = "🎴 Anime kartalarini yig‘ing, almashing va reytingda birinchi bo‘ling!"

HELP_TEXT = (
    "❓ <b>QO‘LLANMA</b>\n\n"
    "Boshlash juda oson — 3 qadam:\n\n"
    "<b>1.</b> 🎁 <b>Bonus</b> oling — har kuni bepul coin va karta\n"
    "<b>2.</b> 🎴 <b>Karta</b> yig‘ing — guruhda personaj ismini toping\n"
    "<b>3.</b> 🏆 <b>Reytingda</b> yuqoriga chiqing\n\n"
    "👇 Batafsil ma’lumot uchun mavzuni tanlang:"
)

HELP_TOPICS = {
    "help_cards": (
        "🎴 <b>KARTA QANDAY OLINADI?</b>\n\n"
        "<b>1.</b> Botni guruhga qo‘shing\n"
        "<b>2.</b> Guruhda ismi yashirilgan karta rasmi chiqadi\n"
        "<b>3.</b> Rasmga <b>javob (reply)</b> qilib personaj ismini yozing\n\n"
        "⚡ Birinchi to‘g‘ri topgan kartani oladi!"
    ),
    "help_trade": (
        "🛒 <b>SAVDO QANDAY QILINADI?</b>\n\n"
        "🛒 <b>Market</b> — boshqa o‘yinchilardan sotib oling yoki soting\n"
        "🏛 <b>Bot do‘koni</b> — kartani botga soting\n"
        "🔨 <b>Auksion</b> — eng yuqori narx bergan yutadi\n"
        "🤝 <b>Almashish</b> — kartaga karta almashing\n"
        "🎁 <b>Sovg‘a</b> — do‘stingizga karta yoki coin yuboring"
    ),
    "help_coins": (
        "🪙 <b>COIN QANDAY TOPILADI?</b>\n\n"
        "🎁 <b>Bonus</b> — har kuni kiring\n"
        "💰 <b>Daromad</b> — kartalaringiz coin ishlab beradi\n"
        "📋 <b>Vazifalar</b> — bajaring va mukofot oling\n"
        "🎮 <b>O‘yinlar</b> — omadingizni sinang\n"
        "👥 <b>Do‘stlar</b> — taklif qiling va bonus oling"
    ),
    "help_cmd": (
        "⌨️ <b>TEZKOR BUYRUQLAR</b>\n\n"
        "/menu — bosh menyu\n"
        "/me — profil\n"
        "/cards — kartalarim\n"
        "/daily — kunlik bonus\n"
        "/income — passiv daromad\n"
        "/game — o‘yinlar\n"
        "/battle — karta jangi\n"
        "/savdo — savdo markazi\n"
        "/search — qidiruv\n"
        "/sendcoin — coin yuborish\n"
        "/top — reyting\n"
        "/lang — tilni almashtirish"
    ),
}


def _home_text(db_user: User, welcome: str = WELCOME_TEXT) -> str:
    xp = int(db_user.xp or 0) % 250  # har 250 XP = 1 daraja
    filled = xp // 25
    bar = "▰" * filled + "▱" * (10 - filled)
    return (
        "🏠 <b>BOSH MENU</b>\n"
        f"{LINE}\n"
        f"👋 <b>{esc(db_user.display_name)}</b>\n\n"
        f"<blockquote>🪙 Coin: <b>{fmt_coins(db_user.coins)}</b>\n"
        f"🎴 Kartalar: <b>{db_user.total_cards}</b>\n"
        f"🔥 Seriya: <b>{int(db_user.daily_streak or 0)}</b>\n"
        f"⚡ Daraja: <b>{db_user.level}</b>\n"
        f"{bar} <b>{xp}/250</b> XP</blockquote>\n"
        f"{welcome}\n\n"
        "👇 <b>Bo‘limni tanlang:</b>"
    )


async def _load_home_context(db_user: User) -> tuple[User, str]:
    """Bosh menyu uchun yangi foydalanuvchi ma'lumoti va salomlashuv matni."""
    welcome_txt = WELCOME_TEXT
    fresh_user = db_user
    async with get_session() as session:
        sync_runtime_ranks(await GameplayService.get_rank_definitions(session))
        custom_w = await SettingsService.get_value(session, "welcome_text", WELCOME_TEXT)
        if custom_w:
            welcome_txt = str(custom_w)
        fresh = await session.get(User, db_user.id)
        if fresh is not None:
            fresh_user = fresh
            # Tirik holat qatori: foydalanuvchini qaytib kelishga undaydi (yig'ishga tayyor coin, qolgan janglar)
            try:
                from services.battle_service import BattleService
                from services.passive_income_service import PassiveIncomeService

                extras = []
                pinfo = await PassiveIncomeService.status(session, fresh)
                if pinfo["cfg"]["enabled"] and pinfo["pending"] > 0:
                    extras.append(f"💰 Yig‘ishga tayyor: <b>{fmt_coins(pinfo['pending'])}</b> 🪙 (/income)")
                bcfg = await BattleService.get_config(session)
                if bcfg["enabled"]:
                    left = max(0, bcfg["daily_limit"] - BattleService.state(fresh)["fights"])
                    if left > 0:
                        extras.append(f"⚔️ Bugun yana <b>{left}</b> ta jang qila olasiz (/battle)")
                await session.commit()
                if extras:
                    welcome_txt = welcome_txt + "\n\n" + "\n".join(extras)
            except Exception:
                logger.debug("Bosh menyu holat qatori olinmadi", exc_info=True)
    return fresh_user, welcome_txt


async def _show_referral(target, tg_id: int, db_user: User) -> None:
    bot = target.bot
    me = await bot.get_me()
    bot_username = me.username or ""
    ref_link = f"https://t.me/{bot_username}?start=ref_{tg_id}" if bot_username else f"/start ref_{tg_id}"

    async with get_session() as session:
        sync_runtime_ranks(await GameplayService.get_rank_definitions(session))
        fresh_user = await session.get(User, db_user.id)
        ref_cfg = await SettingsService.get_referral_config(session)
        gcfg = await SettingsService.get_group_reward_config(session)

    ref_count = int(fresh_user.referral_count if fresh_user else db_user.referral_count or 0)
    r3_name = get_rank_name_by_order(3, "Epic")
    r3_meta = get_rarity_meta(r3_name)
    if not gcfg["enabled"]:
        group_reward_line = "• Hozircha mukofot berilmaydi\n"
    else:
        amount = (
            f"a’zolar soni × <b>{fmt_coins(gcfg['per_member_coins'])}</b> 🪙 (masalan, 100 a’zo = {fmt_coins(100 * gcfg['per_member_coins'])} 🪙)"
            if gcfg["per_member"]
            else f"<b>+{fmt_coins(gcfg['flat_coins'])}</b> 🪙"
        )
        card_part = f" + {r3_meta.emoji} eksklyuziv <b>{esc(r3_name)} karta</b>" if gcfg["give_epic_card"] else ""
        group_reward_line = f"• {amount}{card_part}\n"
    text = (
        f"{header('👥 <b>DO‘STLAR VA MUKOFOTLAR</b>')}\n"
        f"👥 Taklif qilgan do‘stlaringiz: <b>{ref_count}</b> ta\n\n"
        "🎁 <b>Do‘st taklif qilsangiz</b>\n"
        f"• Siz: <b>+{fmt_coins(ref_cfg['inviter_coins'])}</b> 🪙\n"
        f"• Do‘stingiz: <b>+{fmt_coins(ref_cfg['invitee_coins'])}</b> 🪙\n"
        "<i>(Faqat botga birinchi marta kirgan do‘stlar uchun)</i>\n\n"
        "🏰 <b>Botni guruhga qo‘shsangiz</b>\n"
        f"{group_reward_line}"
        f"<i>Guruhda kamida {gcfg['min_members']} ta haqiqiy a’zo bo‘lishi kerak (botlar hisoblanmaydi).</i>\n\n"
        f"🔗 <b>Sizning havolangiz</b> (bosib nusxalang):\n<code>{esc(ref_link)}</code>"
    )
    builder = InlineKeyboardBuilder()
    if bot_username:
        share_text = urllib.parse.quote(
            "🎴 Anime Card Collection V2 botiga qo‘shiling! Noyob kartalar yig‘ing va bonus coin oling:"
        )
        share_url = f"https://t.me/share/url?url={urllib.parse.quote(ref_link)}&text={share_text}"
        builder.row(InlineKeyboardButton(text="📤 DO‘STLARGA YUBORISH", url=share_url))
        builder.row(
            InlineKeyboardButton(
                text="➕ BOTNI GURUHGA QO‘SHISH",
                url=f"https://t.me/{bot_username}?startgroup=true",
            )
        )
    builder.row(
        InlineKeyboardButton(text="🏠 BOSH MENU", callback_data=NavCb(owner_id=tg_id, target="home").pack()),
    )
    await edit_or_answer(target, text, reply_markup=builder.as_markup())


@router.message(CommandStart())
@router.message(Command("menu"))
async def cmd_start(
    message: Message,
    state: FSMContext,
    db_user: User,
    command: CommandObject | None = None,
    is_bot_admin: bool = False,
) -> None:
    await state.clear()
    ref_notice = ""
    args = (command.args or "").strip() if command else ""
    if args.startswith("src_"):
        # Manba statistikasi: yangi foydalanuvchi qaysi havola (kanal posti, reklama...) orqali kelgani
        from services.hub_service import HubService

        async with get_session() as _ss:
            u = await _ss.get(User, db_user.id)
            if u is not None and HubService.record_source(u, args[4:]):
                await _ss.commit()
        args = ""
    if args.startswith("uc_") and args[3:].isdigit():
        # Inline natijadagi tugma: karta ko'rinishi (egasi uchun — o'z tugmalari, boshqalar uchun — taklif/sotib olish/istak)
        from handlers.search import send_user_card_view

        await send_user_card_view(message.bot, message.chat.id, message.from_user.id, db_user, int(args[3:]))
        return
    if args.startswith("quiz_") and args[5:].isdigit():
        from handlers.quiz import show_quiz_intro

        await show_quiz_intro(message, message.from_user.id, int(args[5:]), db_user.id)
        return
    fresh_user, welcome_txt = await _load_home_context(db_user)
    async with get_session() as session:
        fresh = await session.get(User, db_user.id)
        if fresh is not None:
            fresh_user = fresh
            if isinstance(fresh.stats, dict) and fresh.stats.get("welcome_notice"):
                notice = fresh.stats["welcome_notice"]
                amount = notice if (isinstance(notice, int) and not isinstance(notice, bool)) else await WelcomeBonusService.get_amount(session)
                fresh.stats = {k: v for k, v in fresh.stats.items() if k != "welcome_notice"}
                await session.commit()
                if amount > 0:
                    ref_notice = new_user_text(amount)
        if args.startswith("ref_") and args[4:].isdigit():
            referrer_tg_id = int(args[4:])
            res = await UserService.apply_referral(session, fresh_user, referrer_tg_id)
            if res is not None:
                await session.commit()
                fresh_user = await session.get(User, db_user.id) or fresh_user
                referrer, inviter_coins, invitee_coins = res
                ref_notice += (
                    f"🎉 <b>{esc(referrer.display_name)}</b> taklifi bilan keldingiz! "
                    f"Sizga <b>+{fmt_coins(invitee_coins)} 🪙</b> bonus berildi!\n\n"
                )
                try:
                    await message.bot.send_message(
                        referrer.telegram_id,
                        f"🤝 <b>{esc(db_user.display_name)}</b> sizning referal havolangiz orqali botga qo‘shildi!\n"
                        f"🪙 Mukofot: <b>+{fmt_coins(inviter_coins)} coins</b>!",
                    )
                except Exception:
                    pass
            # Referal qo'llanmagan bo'lsa hech narsa yozilmagan: rollback() qilinmaydi, chunki u sessiyadagi
            # fresh_user ni "eskirgan" qiladi va sessiya yopilgach DetachedInstanceError chiqadi.
        elif args.startswith("ad_") and args[3:].isdigit():
            clicked_ad = await CommunityService.record_ad_click(session, int(args[3:]))
            if clicked_ad is not None:
                await session.commit()
                if clicked_ad.button_url:
                    ad_kb = InlineKeyboardBuilder()
                    ad_kb.row(
                        InlineKeyboardButton(
                            text=f"🔗 {clicked_ad.button_text or 'Havolaga o‘tish'}",
                            url=clicked_ad.button_url,
                        )
                    )
                    await message.answer(
                        f"📢 <b>REKLAMA HAVOLASI</b>\n\n{esc(clicked_ad.text)}\n\n👇 Kirish uchun tugmani bosing:",
                        reply_markup=ad_kb.as_markup(),
                    )

    is_admin = is_bot_admin or is_admin_user(message.from_user)
    text = f"{ref_notice}{_home_text(fresh_user, welcome_txt)}"
    text = await append_private_ad(text, message.bot, fresh_user)
    await message.answer(
        text,
        reply_markup=main_menu_kb(message.from_user.id, is_admin=is_admin),
    )


@router.message(Command("ref", "referral"))
async def cmd_referral(message: Message, db_user: User) -> None:
    await _show_referral(message, message.from_user.id, db_user)


@router.callback_query(NavCb.filter(F.target == "referral"))
async def cb_referral(callback: CallbackQuery, db_user: User) -> None:
    await _show_referral(callback, callback.from_user.id, db_user)


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext) -> None:
    current = await state.get_state()
    await state.clear()
    await message.answer("❌ Amal bekor qilindi." if current else "Bekor qilinadigan amal yo‘q.")


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(HELP_TEXT, reply_markup=help_kb(message.from_user.id))


@router.callback_query(NavCb.filter(F.target == "home"))
async def cb_home(
    callback: CallbackQuery,
    state: FSMContext,
    db_user: User,
    is_bot_admin: bool = False,
) -> None:
    await state.clear()
    fresh_user, welcome_txt = await _load_home_context(db_user)
    is_admin = is_bot_admin or is_admin_user(callback.from_user)
    home_txt = await append_private_ad(_home_text(fresh_user, welcome_txt), callback.bot, fresh_user)
    await edit_or_answer(
        callback,
        home_txt,
        reply_markup=main_menu_kb(callback.from_user.id, is_admin=is_admin),
    )


@router.callback_query(NavCb.filter(F.target.in_({"grp_trade", "grp_vip"})))
async def cb_old_group_menu(callback: CallbackQuery, db_user: User, is_bot_admin: bool = False) -> None:
    """Eski xabarlardagi tugmalar uchun: bosh menyuga qaytaradi."""
    is_admin = is_bot_admin or is_admin_user(callback.from_user)
    await edit_or_answer(
        callback,
        _home_text(db_user),
        reply_markup=main_menu_kb(callback.from_user.id, is_admin=is_admin),
    )


@router.callback_query(NavCb.filter(F.target == "help"))
async def cb_help(callback: CallbackQuery) -> None:
    await edit_or_answer(callback, HELP_TEXT, reply_markup=help_kb(callback.from_user.id))


@router.callback_query(NavCb.filter(F.target.in_(set(HELP_TOPICS))))
async def cb_help_topic(callback: CallbackQuery, callback_data: NavCb) -> None:
    await edit_or_answer(
        callback,
        HELP_TOPICS[callback_data.target],
        reply_markup=back_home_kb(callback.from_user.id, back_target="help"),
    )


ADMIN_HOWTO = (
    "📌 <b>Botni qanday admin qilasiz?</b>\n"
    "Guruh sozlamalari → <b>Administratorlar</b> → <b>Administrator qo‘shish</b> → botni tanlang → tasdiqlang."
)


def _small_group_warning(real: Optional[int], drop_min: int, reward_min: int) -> str:
    """Guruhda a'zo kam bo'lsa ogohlantirish (karta tushmaydi, mukofot yo'q, ban xavfi)."""
    if real is None:
        return ""
    need = max(int(drop_min or 0), int(reward_min or 0))
    if need <= 0 or real >= need:
        return ""
    lines = [
        "\n🚨 <b>DIQQAT: guruhda a’zolar kam!</b>",
        f"👥 Hozirgi haqiqiy a’zolar: <b>{real}</b> · talab: kamida <b>{need}</b>.",
    ]
    if drop_min and real < drop_min:
        lines.append(f"🎴 {drop_min} tadan kam a’zoli guruhga <b>karta tashlanmaydi</b>.")
    if reward_min and real < reward_min:
        lines.append(f"🪙 {reward_min} tadan kam a’zoli guruh uchun <b>mukofot (coin) berilmaydi</b>.")
    lines.append(
        "⛔ 1 ta yoki juda kam obunachili (soxta/shaxsiy) guruhlarga botni qo‘shib mukofot olishga urinish — "
        "<b>foydalanuvchining bloklanishiga</b> sabab bo‘lishi mumkin."
    )
    return "\n".join(lines)


def _need_admin_text(group_title: str, for_group: bool) -> str:
    who = "Guruh a’zolari, iltimos," if for_group else "Siz"
    return (
        f"⚠️ <b>Botni ADMIN qiling!</b>\n\n"
        f"🎴 Bot <b>{esc(group_title)}</b> guruhiga qo‘shildi, lekin hozircha <b>admin emas</b>.\n"
        f"{who} botni <b>admin qilmaguningizcha</b> botni qo‘shgan foydalanuvchiga "
        f"<b>mukofot (coin) berilmaydi</b> va bot guruhdagi xabarlarni to‘liq ko‘ra olmaydi "
        f"(karta topish, drop va reyting to‘g‘ri ishlashi uchun admin huquqi kerak).\n\n"
        f"{ADMIN_HOWTO}\n\n"
        f"✅ Bot admin bo‘lishi bilan mukofot avtomatik beriladi."
    )


MIN_GROUP_MEMBERS = 10  # guruhda kamida shuncha (botlarsiz) a'zo bo'lishi shart (sozlama: min_group_members)


@router.my_chat_member()
async def on_bot_added_to_group(event: ChatMemberUpdated) -> None:
    if event.chat.type not in ("group", "supergroup"):
        return
    old_status = event.old_chat_member.status
    new_status = event.new_chat_member.status
    # Yozish huquqi cheklansa — vaqtincha jim rejim; huquq qaytsa — darhol qayta ishga tushadi
    try:
        from utils.chat_guard import mute_chat, unmute_chat

        if new_status == "restricted" and not getattr(event.new_chat_member, "can_send_messages", True):
            mute_chat(event.chat.id, seconds=24 * 3600)
            logger.warning("Bot guruhda cheklandi (yozish mumkin emas): %s", event.chat.id)
            return
        if new_status in ("member", "administrator", "restricted"):
            unmute_chat(event.chat.id)
    except Exception:  # pragma: no cover
        pass
    just_added = new_status in ("member", "administrator") and old_status not in ("member", "administrator")
    became_admin = new_status == "administrator" and old_status != "administrator"
    reward_result = None
    decision = None
    stats = None
    already_rewarded = False
    adder_tg_id = None  # mukofot oluvchining Telegram ID si (botni qo'shgan kishi)
    adder_name = None
    adder_username = None
    small_warning = ""
    suspicion = None
    held_for_review = False
    group_title = event.chat.title or "Anime Group"

    async with get_session() as session:
        actor_user = None  # shu hodisani qilgan kishi (qo'shgan yoki admin qilgan)
        if event.from_user and not event.from_user.is_bot:
            actor_user = await UserService.upsert_user(
                session=session,
                telegram_id=event.from_user.id,
                username=event.from_user.username,
                first_name=event.from_user.first_name or "Collector",
            )

        group = await UserService.upsert_group_and_member(
            session=session,
            telegram_chat_id=event.chat.id,
            title=group_title,
            username=event.chat.username,
            user_id=actor_user.id if actor_user is not None else None,
        )
        if just_added:
            # 1) Bloklangan guruhni qayta qo'shib bo'lmaydi; 2) kamida MIN_GROUP_MEMBERS ta (botlarsiz) a'zo kerak
            gate_text = None
            if group.is_banned and (group.ban_until is None or ensure_utc(group.ban_until) > utcnow()):
                gate_text = (
                    "⛔ <b>Bu guruh bot administratsiyasi tomonidan bloklangan</b>, shuning uchun bot bu yerda ishlamaydi.\n"
                    f"📌 Sabab: {esc(group.ban_reason or 'ko‘rsatilmagan')}"
                )
            else:
                min_members = int(await SettingsService.get_value(session, "min_group_members", MIN_GROUP_MEMBERS) or MIN_GROUP_MEMBERS)
                gate_stats = await GroupPolicyService.fetch_member_stats(event.bot, event.chat.id)
                if gate_stats is not None and gate_stats.real < min_members:
                    gate_text = (
                        f"⚠️ Botni qo‘shish uchun guruhda kamida <b>{min_members} ta</b> a’zo bo‘lishi kerak "
                        f"(hozir: <b>{gate_stats.real}</b>).\nA’zolar soni yetarli bo‘lgach, botni qayta qo‘shing."
                    )
            if gate_text is not None:
                group.is_active = False
                group.bot_status = "left"
                group.left_at = utcnow()
                group.status_reason = "Qo‘shish rad etildi (bloklangan yoki a’zolar kam)"
                await session.commit()
                try:
                    await event.bot.send_message(event.chat.id, gate_text)
                except Exception:
                    pass
                try:
                    await event.bot.leave_chat(event.chat.id)
                except Exception:
                    pass
                return
        if new_status in ("member", "administrator"):
            group.is_active = True
            group.bot_status = "active"
            group.left_at = None
            group.status_reason = None
            # Haqiqiy (botlarsiz) a'zolar soni
            stats = await GroupPolicyService.fetch_member_stats(event.bot, event.chat.id)
            if stats is not None:
                group.member_count = stats.real
                group.member_count_updated_at = utcnow()
            await DropService.ensure_daily_schedule_for_group(session, group)

            if just_added and actor_user is not None and group.added_by_user_id is None:
                group.added_by_user_id = actor_user.id  # kim qo'shgani admin kartochkasida ko'rinadi

            if just_added or became_admin:
                _rules = await SettingsService.get_drop_rules(session)
                _gcfg = await SettingsService.get_group_reward_config(session)
                small_warning = _small_group_warning(
                    stats.real if stats is not None else None,
                    int(_rules.get("min_members", 0) or 0),
                    int(_gcfg.get("min_members", 0) or 0),
                )

            # Mukofot oluvchi: botni qo'shgan kishi (bo'lmasa admin qilgan kishi)
            reward_user = None
            if group.added_by_user_id is not None:
                reward_user = await session.get(User, group.added_by_user_id)
            if reward_user is None:
                reward_user = actor_user
            if reward_user is not None:
                adder_tg_id = reward_user.telegram_id
                adder_name = reward_user.first_name
                adder_username = reward_user.username

            suspicion = None
            if just_added or became_admin:
                from services.fraud_guard_service import FraudGuardService

                suspicion = await FraudGuardService.assess_group(
                    session, group, stats, reward_user, group_title, max(int(_rules.get("min_members", 0) or 0), int(_gcfg.get("min_members", 0) or 0))
                )

            if became_admin:
                # MUKOFOT faqat bot ADMIN bo'lgandan keyin beriladi
                already_rewarded = bool(group.add_reward_claimed)
                if suspicion and suspicion["suspicious"] and not already_rewarded:
                    # Shubhali (nakrutka bo'lishi mumkin) guruh: mukofot avtomatik berilmaydi, admin tasdiqlaydi
                    await FraudGuardService.set_flag(
                        session, group.id, status="pending", score=suspicion["score"], reasons=suspicion["reasons"],
                        at=utcnow().isoformat(), adder_tg=adder_tg_id, title=group_title,
                    )
                    held_for_review = True
                elif reward_user is not None and not already_rewarded:
                    decision = await GroupPolicyService.decide_reward(session, stats.real if stats else None)
                    if decision.eligible:
                        reward_result = await UserService.reward_group_adder(
                            session,
                            group,
                            reward_user,
                            coins=decision.coins,
                            give_epic_card=decision.give_epic_card,
                        )

            if just_added or became_admin:
                # Adminlarga: kim, qachon, qaysi guruhga qo'shdi / admin qildi
                try:
                    await GroupPolicyService.notify_admins_bot_added(
                        event.bot,
                        session,
                        group=group,
                        chat_title=group_title,
                        chat_username=event.chat.username,
                        adder_tg_id=adder_tg_id,
                        adder_name=adder_name or (event.from_user.full_name if event.from_user else None),
                        adder_username=adder_username or (event.from_user.username if event.from_user else None),
                        stats=stats,
                        decision=decision,
                        already_rewarded=already_rewarded,
                        phase="admin" if new_status == "administrator" else "added",
                        just_added=just_added,
                        suspicion=suspicion,
                    )
                except Exception:
                    logger.exception("Adminlarga guruh xabari yuborilmadi")
            RankingService.invalidate_cache()
        elif new_status in ("left", "kicked"):
            group.is_active = False
            group.bot_status = "kicked" if new_status == "kicked" else "left"
            group.left_at = utcnow()
            actor = event.from_user.full_name if event.from_user else "noma'lum"
            group.status_reason = (
                f"Bot guruhdan chiqarildi ({actor})"
                if new_status == "kicked"
                else f"Bot guruhdan chiqdi ({actor})"
            )[:255]
            RankingService.invalidate_cache()
        await session.commit()

    # ---------------------------------------------------------------- guruhga xabar
    if just_added and new_status != "administrator":
        # Bot oddiy a'zo sifatida qo'shildi: ADMIN qilish kerakligini tushuntiramiz
        try:
            await event.bot.send_message(
                event.chat.id,
                f"🎴 <b>Anime Card Collection</b> boti <b>{esc(group_title)}</b> guruhiga qo‘shildi!\n\n"
                + _need_admin_text(group_title, for_group=True)
                + small_warning,
            )
        except Exception:
            pass
        if adder_tg_id:
            try:
                await event.bot.send_message(adder_tg_id, _need_admin_text(group_title, for_group=False) + small_warning)
            except Exception:
                pass
        return

    if became_admin:
        welcome_lines = [
            f"🎴 <b>Anime Card Collection</b> boti <b>{esc(group_title)}</b> guruhida endi <b>admin</b>! ✅",
            "Har kuni tasodifiy vaqtlarda anime kartalari tashlanadi. Karta xabariga <b>REPLY</b> qilib personaj ismini yozing — birinchi to‘g‘ri topgan kartani oladi!",
            "🏆 Guruh reytingi: /top | 🎯 Eventlar: /event",
        ]
        if reward_result is not None and adder_tg_id:
            coins, epic_card = reward_result
            if epic_card:
                ec_meta = get_rarity_meta(epic_card.rarity)
                extra = f" + {ec_meta.emoji} <b>{esc(epic_card.character_name)}</b> ({esc(ec_meta.name)})"
            else:
                extra = ""
            members_note = f" ({stats.real} ta a‘zo uchun)" if stats is not None else ""
            who_name = adder_name or "Foydalanuvchi"
            welcome_lines.append(
                f"\n🎁 <b>{esc(who_name)}</b> botni qo‘shib admin qilgani uchun "
                f"<b>+{fmt_coins(coins)} 🪙</b>{members_note}{extra} mukofot oldi!"
            )
        elif held_for_review:
            welcome_lines.append("\n🔎 Guruh tekshiruvdan o‘tmoqda — mukofot admin tasdiqlagandan keyin beriladi.")
        elif decision is not None and not decision.eligible and decision.reason:
            welcome_lines.append(f"\nℹ️ {esc(decision.reason)} Shunda botni qo‘shgan kishi mukofot oladi.")
        elif already_rewarded:
            welcome_lines.append("\nℹ️ Bu guruh uchun qo‘shish mukofoti avval berilgan.")
        if small_warning:
            welcome_lines.append(small_warning)
        try:
            await event.bot.send_message(event.chat.id, "\n".join(welcome_lines))
        except Exception:
            pass

        if reward_result is not None and adder_tg_id:
            coins, epic_card = reward_result
            pm_text = (
                f"🏰 Botni <b>{esc(group_title)}</b> guruhiga qo‘shib, <b>admin</b> qilganingiz uchun mukofot oldingiz!\n\n"
                f"🪙 Coin: <b>+{fmt_coins(coins)}</b>"
            )
            try:
                if epic_card is not None:
                    ec_meta = get_rarity_meta(epic_card.rarity)
                    pm_text += (
                        f"\n{ec_meta.emoji} Eksklyuziv {esc(ec_meta.name)} karta (guruhlarga tashlanmaydi):\n\n"
                        f"{format_card_block(epic_card)}"
                    )
                    await send_card_message(event.bot, adder_tg_id, epic_card, pm_text)
                else:
                    await event.bot.send_message(adder_tg_id, pm_text)
            except Exception:
                pass
