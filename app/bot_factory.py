import logging

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError, TelegramRetryAfter
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.redis import RedisStorage
from aiogram.types import ErrorEvent
from aiogram import BaseMiddleware
from aiogram.types import Message

from config.settings import Settings
from database.redis_client import LockManager
from handlers import register_all_routers
from middlewares import CallbackSecurityMiddleware, GlobalAuthAndBanMiddleware
from utils.chat_guard import NO_RIGHTS_HELP, handle_chat_access_error, is_muted, tell_user_privately
from utils.tg_helpers import note_flood, send_error_alert_to_super_admins

logger = logging.getLogger(__name__)


class MutedChatMiddleware(BaseMiddleware):
    """Botda yozish huquqi yo'q guruhlarda buyruqlarni jim o'tkazib yuboradi (xato spami bo'lmasin)."""

    async def __call__(self, handler, event: Message, data):
        try:
            if (
                isinstance(event, Message)
                and event.chat.type in ("group", "supergroup")
                and (event.text or "").startswith("/")
                and is_muted(event.chat.id)
            ):
                return None
        except Exception:  # pragma: no cover
            pass
        return await handler(event, data)


def create_bot(settings: Settings) -> Bot:
    if not settings.bot_token:
        raise RuntimeError(
            "BOT_TOKEN is not set! Please configure BOT_TOKEN in your .env file."
        )
    session = None
    try:  # tarmoq chidamliligi: timeout + mustahkam ulanish sozlamalari
        from aiogram.client.session.aiohttp import AiohttpSession

        from middlewares.net_resilience import harden_session

        session = AiohttpSession(timeout=60)
        harden_session(session)
    except Exception as exc:  # pragma: no cover
        logger.warning("Maxsus HTTP session yaratilmadi: %s", exc)
        session = None
    bot_kwargs = {"session": session} if session is not None else {}
    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        **bot_kwargs,
    )
    try:  # til: chiqish matnlari foydalanuvchi tiliga o'giriladi
        from middlewares.i18n_mw import I18nRequestMiddleware
        from utils.translator import load_dictionaries

        if settings.i18n_enabled:
            load_dictionaries()
            bot.session.middleware(I18nRequestMiddleware())
    except Exception as exc:  # pragma: no cover
        logger.warning("Til middleware ulanmadi: %s", exc)
    try:  # guruhda @username yozilganda odamlarga bildirishnoma (ping) bormasin
        from middlewares.mention_guard import GroupMentionGuardMiddleware

        bot.session.middleware(GroupMentionGuardMiddleware())
    except Exception as exc:  # pragma: no cover
        logger.warning("Mention guard ulanmadi: %s", exc)
    try:  # vaqtinchalik tarmoq uzilishlarida so'rovni qayta yuborish (eng tashqi middleware)
        from middlewares.net_resilience import RETRY_AVAILABLE, NetworkRetryRequestMiddleware

        if RETRY_AVAILABLE and NetworkRetryRequestMiddleware is not None:
            bot.session.middleware(NetworkRetryRequestMiddleware())
    except Exception as exc:  # pragma: no cover
        logger.warning("Network retry middleware ulanmadi: %s", exc)
    try:  # guruh tozalash: muvaffaqiyatsiz bo'lsa bot baribir ishlayveradi
        from middlewares.group_cleanup import AVAILABLE, GroupCleanupRequestMiddleware

        if AVAILABLE and GroupCleanupRequestMiddleware is not None:
            bot.session.middleware(GroupCleanupRequestMiddleware())
    except Exception as exc:  # pragma: no cover
        logger.warning("Group cleanup request middleware ulanmadi: %s", exc)
    from middlewares.page_picker_mw import PagePickerRequestMiddleware

    bot.session.middleware(PagePickerRequestMiddleware())
    from middlewares.screen_style_mw import ScreenStyleRequestMiddleware

    bot.session.middleware(ScreenStyleRequestMiddleware())
    from middlewares.admin_buttons_mw import AdminButtonsRequestMiddleware

    bot.session.middleware(AdminButtonsRequestMiddleware())
    try:  # premium emoji: xato bo'lsa bot oddiy emoji bilan ishlayveradi
        from middlewares.premium_emoji import PremiumEmojiRequestMiddleware

        bot.session.middleware(PremiumEmojiRequestMiddleware())
    except Exception as exc:  # pragma: no cover
        logger.warning("Premium emoji middleware ulanmadi: %s", exc)
    return bot


def create_dispatcher(lock_manager: LockManager) -> Dispatcher:
    if lock_manager.redis is not None:
        storage = RedisStorage(redis=lock_manager.redis)
        logger.info("Using RedisStorage for FSM states.")
    else:
        storage = MemoryStorage()
        logger.info("Using MemoryStorage for FSM states.")

    dp = Dispatcher(storage=storage)

    # Tezlik monitoringi: sekin yangilanish va sekin SQL so'rovlar logga yoziladi (/tezlik)
    try:
        from database import query_monitor
        from database.session import engine as _engine
        from middlewares.perf_monitor import PerfMonitorMiddleware

        query_monitor.install(_engine)
        dp.update.outer_middleware(PerfMonitorMiddleware())
    except Exception as exc:  # pragma: no cover
        logger.warning("Tezlik monitoringi ulanmadi: %s", exc)

    # Register global security and user-sync middlewares
    auth_mw = GlobalAuthAndBanMiddleware()
    cb_guard = CallbackSecurityMiddleware()

    from middlewares.net_resilience import InaccessibleMessageMiddleware

    from middlewares.i18n_mw import InlineLangMiddleware

    dp.inline_query.outer_middleware(InlineLangMiddleware())
    dp.callback_query.outer_middleware(InaccessibleMessageMiddleware())
    dp.message.outer_middleware(MutedChatMiddleware())
    dp.message.outer_middleware(auth_mw)
    try:
        from middlewares.group_cleanup import AVAILABLE as _CLEAN_OK, GroupCleanupMiddleware

        if _CLEAN_OK:
            dp.message.outer_middleware(GroupCleanupMiddleware())
    except Exception as exc:  # pragma: no cover
        logger.warning("Group cleanup middleware ulanmadi: %s", exc)
    dp.callback_query.outer_middleware(auth_mw)
    from middlewares.nav_stack_mw import NavStackMiddleware

    _nav_mw = NavStackMiddleware()
    dp.callback_query.outer_middleware(_nav_mw)
    from admin.permissions_mw import AdminFunctionPermMiddleware

    dp.callback_query.outer_middleware(AdminFunctionPermMiddleware())
    dp.message.outer_middleware(_nav_mw)
    dp.pre_checkout_query.outer_middleware(auth_mw)
    dp.callback_query.middleware(cb_guard)

    @dp.errors()
    async def _global_error_handler(event: ErrorEvent) -> bool:
        exc = event.exception
        upd = event.update
        # Zararsiz, kutilgan xatolar: adminga BOT ERROR yubormaymiz
        if isinstance(exc, TelegramRetryAfter):
            cq = upd.callback_query
            chat = cq.message.chat.id if (cq and cq.message) else (upd.message.chat.id if upd.message else None)
            note_flood(chat, exc.retry_after)
            logger.warning("Flood control (chat %s): %s soniya kutish", chat, exc.retry_after)
            if cq is not None:
                try:
                    await cq.answer(f"⏳ Juda tez! {int(exc.retry_after)} soniyadan keyin qayta urining.", show_alert=False)
                except Exception:
                    pass
            return True
        if isinstance(exc, TelegramBadRequest) and any(
            t in str(exc).lower() for t in ("query is too old", "message is not modified", "message to edit not found", "message can't be edited")
        ):
            logger.info("Zararsiz Telegram xatosi: %s", exc)
            return True
        if isinstance(exc, TelegramNetworkError):
            # Vaqtinchalik tarmoq uzilishi (retry ham yordam bermadi): har xatoga alohida alert yubormaymiz
            from middlewares.net_resilience import register_network_error

            logger.warning("Telegram tarmoq xatosi: %s", exc)
            if upd.callback_query is not None:
                try:
                    await upd.callback_query.answer("📡 Aloqa vaqtincha uzildi, 2-3 soniyadan keyin qayta bosing.", show_alert=False)
                except Exception:
                    pass
            cnt = register_network_error()
            if cnt and event.update.bot is not None:
                from services.admin_staff_service import AdminNotifier

                await AdminNotifier.send(
                    event.update.bot, "network",
                    f"📡 <b>Telegram bilan aloqa uzilishlari</b>\nSo‘nggi 15 daqiqada {cnt} ta tarmoq xatosi bo‘ldi "
                    "(api.telegram.org bilan ulanish uzildi). Bot avtomatik qayta urindi. "
                    "Agar tez-tez takrorlansa, hosting tarmog‘ini tekshiring.",
                )
            return True
        if isinstance(exc, AttributeError) and "InaccessibleMessage" in str(exc):
            logger.warning("Eski xabar tugmasi bosildi: %s", exc)
            if upd.callback_query is not None:
                try:
                    await upd.callback_query.answer("⌛ Bu tugma eskirgan. /menu ni bosing.", show_alert=True)
                except Exception:
                    pass
            return True
        # Guruhdan haydalgan / yozish huquqi yo'q: adminlarga spam yubormaymiz, holatni bazaga yozamiz
        if isinstance(exc, (TelegramForbiddenError, TelegramBadRequest)):
            _cid = None
            _uid = None
            if upd.message:
                _cid = upd.message.chat.id
                _uid = upd.message.from_user.id if upd.message.from_user else None
            elif upd.callback_query and upd.callback_query.message:
                _cid = upd.callback_query.message.chat.id
                _uid = upd.callback_query.from_user.id
            access = await handle_chat_access_error(exc, _cid)
            if access is not None:
                if upd.callback_query is not None:
                    try:
                        await upd.callback_query.answer(
                            "⚠️ Botda bu guruhga yozish huquqi yo‘q. Guruh adminiga bot huquqlarini berishni ayting."
                            if access == "no_rights"
                            else "⚠️ Bot bu guruhdan chiqarilgan.",
                            show_alert=True,
                        )
                    except Exception:
                        pass
                elif access == "no_rights" and event.update.bot is not None:
                    await tell_user_privately(event.update.bot, _uid, NO_RIGHTS_HELP)
                return True
        logger.exception("Unhandled update error: %s", event.exception)
        tg_user = None
        chat_id = None
        action = None
        if upd.message:
            tg_user = upd.message.from_user
            chat_id = upd.message.chat.id
            action = (upd.message.text or "")[:80]
        elif upd.callback_query:
            tg_user = upd.callback_query.from_user
            chat_id = upd.callback_query.message.chat.id if upd.callback_query.message else None
            action = upd.callback_query.data
        bot = event.update.bot
        if bot is not None:
            await send_error_alert_to_super_admins(
                bot,
                module_name="dispatcher",
                exc=event.exception,
                user_tg_id=tg_user.id if tg_user else None,
                chat_id=chat_id,
                action=action,
            )
            try:
                if upd.callback_query is not None:
                    await upd.callback_query.answer(
                        "⚠️ Kutilmagan texnik xatolik yuz berdi. Muammo adminga yuborildi.",
                        show_alert=True,
                    )
                elif upd.message is not None and upd.message.chat.type == "private":
                    await upd.message.answer(
                        "⚠️ Kechirasiz, kutilmagan texnik xatolik yuz berdi. Muammo adminga yuborildi, birozdan keyin qayta urinib ko‘ring."
                    )
            except Exception:
                pass
        return True

    register_all_routers(dp)
    return dp
