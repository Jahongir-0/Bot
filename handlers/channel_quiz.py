"""Kanal viktorinasi: kanal postining izohlarida (muhokama guruhida) birinchi to'g'ri javob bergan yutadi."""
from __future__ import annotations

import logging
import re

from aiogram import F, Router
try:  # aiogram 3.x: SkipHandler joylashuvi versiyaga qarab farq qiladi
    from aiogram.dispatcher.event.bases import SkipHandler
except ImportError:  # pragma: no cover
    from aiogram.exceptions import SkipHandler  # type: ignore
from aiogram.types import Message

from database.session import get_session
from models.user import User
from services.channel_quiz_service import ChannelQuizService
from utils.fair_claim import claim_window
from services.hub_service import HubService
from services.user_service import UserService
from utils.formatting import esc, fmt_coins

logger = logging.getLogger(__name__)
router = Router(name="channel_quiz")


def _norm(t: str) -> str:
    return re.sub(r"[^\w\s]", "", (t or "").lower(), flags=re.UNICODE).strip()


def _origin(reply: Message):
    """Kanaldan avtomatik ko'chirilgan post: (kanal_id, post_id) yoki None."""
    fo = getattr(reply, "forward_origin", None)
    if fo is not None and getattr(fo, "type", "") == "channel":
        return fo.chat.id, fo.message_id
    fc, fm = getattr(reply, "forward_from_chat", None), getattr(reply, "forward_from_message_id", None)
    if fc is not None and fm:
        return fc.id, fm
    return None


@router.message(F.chat.type.in_({"group", "supergroup"}), F.text, F.reply_to_message.is_automatic_forward.is_(True))
async def on_comment(message: Message, db_user: User) -> None:
    org = _origin(message.reply_to_message)
    if org is None:
        raise SkipHandler()
    key = f"{org[0]}:{org[1]}"
    guess = message.text or ""

    state = ChannelQuizService.quick_state(key)          # xotiradan: bazasiz va bir zumda
    if state == "closed":
        return                                           # savol yopilgan — jim
    if state is None and not await ChannelQuizService.is_legacy_key(key):
        raise SkipHandler()                              # viktorina posti emas — oddiy izoh

    if state == "open":
        if not ChannelQuizService.quick_match(key, guess):
            return                                       # noto'g'ri javob: bazaga umuman tegmaydi
        # Deyarli bir vaqtda yozganlar orasidan eng birinchi yozgan (xabar ID si eng kichigi) yutadi
        ranked = await claim_window.join(("cq", key), message.message_id, (message, db_user))
        if ranked is None:
            return
        win_msg, win_user = ranked[0][1]
        result = await ChannelQuizService.handle_comment(key, win_msg.text or "", win_user)
        if result is not None and result.get("correct"):
            reward = int(result["reward"])
            streak = int(result.get("streak", 1))
            bonus = f"\n🔥 {streak} ketma-ket g‘alaba! Bonus: <b>+{int(result.get('bonus_pct', 0))}%</b>" if streak > 1 else ""
            try:
                await win_msg.reply(f"✅ <b>To‘g‘ri!</b> +{fmt_coins(reward)} 🪙 berildi{bonus}")
            except Exception as exc:
                logger.debug("Viktorina g'olibiga javob yuborilmadi: %s", exc)
            try:
                text = (
                    f"{result['post_text']}\n\n"
                    f"✅ <b>Yakunlandi!</b> G‘olib: <b>{esc(win_user.display_name)}</b> · "
                    f"javob: <b>{esc(result['answer'])}</b>"
                )
                for post in result["posts"]:
                    if result.get("photo"):
                        await message.bot.edit_message_caption(chat_id=int(post["chat"]), message_id=int(post["msg"]), caption=text[:1020])
                    else:
                        await message.bot.edit_message_text(chat_id=int(post["chat"]), message_id=int(post["msg"]), text=text[:4000])
            except Exception as exc:
                logger.debug("Kanal viktorina posti yangilanmadi: %s", exc)
        return

    # Eski bitta-savollik cfg["quizzes"] mantig'i uchun orqaga moslik.
    guess = _norm(guess)
    async with get_session() as session:
        cfg = await HubService.get_config(session)
        quiz = cfg["quizzes"].get(key)
        if not quiz or quiz.get("status") != "open":
            raise SkipHandler()
        if guess not in quiz["answers"]:
            return  # noto'g'ri javob: jim (izoh sifatida qoladi)
        quiz["status"] = "closed"
        quiz["winner"] = db_user.telegram_id
        cfg["quizzes"][key] = quiz
        await HubService.save_config(session, cfg)
        reward = int(quiz["reward"])
        await UserService.credit_coins(session, db_user.id, reward, "quest_reward", "Kanal viktorinasi g‘alabasi", meta={"quiz": key})
        await session.commit()
    try:
        await message.reply(
            f"🏆 <b>{esc(db_user.display_name)}</b> birinchi bo‘lib to‘g‘ri javob berdi!\n🪙 Mukofot: <b>+{fmt_coins(reward)}</b>"
        )
    except Exception:
        pass
    # Kanal postini yangilaymiz: g'olib va javob ko'rsatiladi
    try:
        text = f"{quiz['text']}\n\n✅ <b>Yakunlandi!</b> G‘olib: <b>{esc(db_user.display_name)}</b> · javob: <b>{esc(quiz['answers'][0])}</b>"
        if quiz.get("photo"):
            await message.bot.edit_message_caption(chat_id=org[0], message_id=org[1], caption=text[:1020])
        else:
            await message.bot.edit_message_text(chat_id=org[0], message_id=org[1], text=text[:4000])
    except Exception as exc:
        logger.debug("Kanal viktorina posti yangilanmadi: %s", exc)
