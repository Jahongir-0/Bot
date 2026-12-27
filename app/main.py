import asyncio
import html
import logging
import time

from aiogram.types import BotCommand

from app.bot_factory import create_bot, create_dispatcher
from app.scheduler import run_scheduler_loop
from config.settings import get_settings
from database.redis_client import init_lock_manager
from database.seed import seed_initial_data
from database.session import close_db, get_session, init_db
from services.admin_service import AdminService
from services.card_image_service import persist_local_images
from services.gameplay_service import GameplayService
from utils.background import spawn
from utils.logging_config import setup_logging
from webapp.server import start_webapp

logger = logging.getLogger(__name__)


async def _set_bot_commands(bot) -> None:
    commands = [
        BotCommand(command="menu", description="Asosiy menyu (inline tugmalar)"),
        BotCommand(command="me", description="Shaxsiy profilim va VIP status"),
        BotCommand(command="cards", description="Kartalar kolleksiyam (filter + showcase)"),
        BotCommand(command="daily", description="Kunlik bonus"),
        BotCommand(command="pack", description="Karta paketlari (Bronze, Silver, Gold)"),
        BotCommand(command="quiz", description="Kunlik anime quizlar"),
        BotCommand(command="game", description="Mini o‘yinlar (Coin Flip, Dice, Lucky Card)"),
        BotCommand(command="auction", description="Jonli karta auksionlari"),
        BotCommand(command="wishlist", description="Sevimli kartalar ro‘yxati"),
        BotCommand(command="vip", description="VIP obunalar va ustunliklar"),
        BotCommand(command="trade", description="Karta ↔ Karta almashtirish"),
        BotCommand(command="event", description="Limitli event kartalari"),
        BotCommand(command="market", description="Kartalar bozori"),
        BotCommand(command="search", description="Global karta qidiruvi"),
        BotCommand(command="top", description="Global, Guruh va Season TOP"),
        BotCommand(command="notif", description="Bildirishnomalar"),
        BotCommand(command="support", description="Support va muammo yuborish"),
        BotCommand(command="huquq", description="Guruhda bot huquqlarini tekshirish"),
        BotCommand(command="help", description="Yordam va buyruqlar"),
    ]
    await bot.set_my_commands(commands)


async def main() -> None:
    settings = get_settings()
    setup_logging(level=settings.log_level, bot_token=settings.bot_token)
    settings.validate_runtime()

    logger.info("Initializing database...")
    await init_db()
    async with get_session() as session:
        await seed_initial_data(session)
        await GameplayService.sync_runtime_and_legacy_ranks(session)
        unbanned = await AdminService.ensure_admins_unbanned(session)
        if unbanned:
            logger.info("Avtomatik bandan ochilgan adminlar soni: %s", unbanned)
        from services.event_type_service import EventTypeService

        await EventTypeService.ensure_defaults(session)   # «New Year» event turi tayyor turadi
        try:  # reyting adolati: karta/savdo sonlarini haqiqiy ma'lumotdan bir marta qayta hisoblash
            from services.fair_rating import run_one_time_repairs

            await run_one_time_repairs(session)
            from services.fair_rating import run_admin_xp_repair

            await run_admin_xp_repair(session)
            from services.fair_rating import run_event_card_repair

            await run_event_card_repair(session)
            from services.fair_rating import run_event_value_repair_v2

            await run_event_value_repair_v2(session)
        except Exception:
            logger.exception("Reyting statistikasini tiklashda xato (bot ishlashda davom etadi)")
        await session.commit()

    lock_manager = await init_lock_manager(settings.redis_url)
    bot = create_bot(settings)
    from services.hub_service import HubService
    from services.channel_quiz_service import ChannelQuizService

    HubService.bind_bot(bot)
    await ChannelQuizService.resume_all()
    dp = create_dispatcher(lock_manager)

    await _set_bot_commands(bot)
    web_runner = await start_webapp(bot, settings.bot_token)

    stop_event = asyncio.Event()
    scheduler_task = asyncio.create_task(run_scheduler_loop(bot, stop_event))
    from services import card_channel_service

    channel_task = asyncio.create_task(card_channel_service.run_worker(bot, stop_event))
    await card_channel_service.resume_backfills(bot)
    async def _startup_card_channel_reconcile() -> None:
        from services.admin_staff_service import AdminNotifier

        status_messages: dict[int, int] = {}
        for admin_id in await AdminNotifier.recipients("card_sync"):
            try:
                message = await bot.send_message(
                    admin_id,
                    "🃏 <b>Karta ma’lumotlarini tekshirish boshlandi.</b>\n"
                    "AniList ma’lumotlari o‘zbekchaga o‘giriladi, tartiblanadi va barcha nusxalarga qo‘llanadi.",
                )
                status_messages[admin_id] = message.message_id
            except Exception as exc:
                logger.warning("Karta sinxronlash progress xabari yuborilmadi (%s): %s", admin_id, exc)

        async def _edit_status(text: str) -> None:
            for admin_id, message_id in list(status_messages.items()):
                try:
                    await bot.edit_message_text(
                        chat_id=admin_id,
                        message_id=message_id,
                        text=text,
                    )
                except Exception as exc:
                    if "not modified" not in str(exc).casefold():
                        logger.warning(
                            "Karta sinxronlash progress xabari tahrirlanmadi (%s): %s",
                            admin_id,
                            exc,
                        )

        last_progress_at = 0.0
        profile_stats = {
            "checked_cards": 0,
            "updated_cards": 0,
            "api_profiles": 0,
            "failed_profiles": 0,
        }
        profile_error = False
        try:
            async def _profile_progress(
                checked: int,
                total: int,
                character_name: str,
                anime_name: str,
            ) -> None:
                nonlocal last_progress_at
                now = time.monotonic()
                if checked != total and now - last_progress_at < 1.0:
                    return
                last_progress_at = now
                await _edit_status(
                    f"🔄 <b>Karta ma’lumoti tekshirilmoqda: {checked}/{total}</b>\n"
                    f"🎴 {html.escape(character_name)} · 📺 {html.escape(anime_name)}\n\n"
                    "<i>Faqat shu xabar yangilanmoqda.</i>"
                )

            async with get_session() as session:
                from services.card_service import CardService
                profile_stats = await CardService.refresh_shared_profiles_from_api(
                    session,
                    progress=_profile_progress,
                )
                await session.commit()
        except Exception:
            profile_error = True
            logger.exception("Karta profillarini startupda sinxronlashda xato")

        removed = 0
        duplicate_error = False
        try:
            removed = await card_channel_service.remove_duplicate_channel_posts(bot)
            if removed:
                logger.warning("Bot ishga tushishida %s ta takroriy karta kanali posti o'chirildi", removed)
        except Exception:
            duplicate_error = True
            logger.exception("Karta kanali dublikat postlarini startupda tozalashda xato")

        sync_stats = {"checked": 0, "updated_posts": 0, "posted": 0, "failed": 0}
        sync_error = False
        try:
            sync_stats = await card_channel_service.sync_all_active_cards(bot, return_details=True)
        except Exception:
            sync_error = True
            logger.exception("Karta kanalini startupda sinxronlashda xato")

        had_error = profile_error or duplicate_error or sync_error or sync_stats["failed"] > 0
        heading = (
            "⚠️ <b>Karta ma’lumotlari sinxronlandi, lekin xatolar bor.</b>"
            if had_error
            else "✅ <b>Karta kanali sinxronlash tugadi.</b>"
        )
        error_note = (
            "\n\n<i>Profil/dublikat/kanal bosqichlaridan birida xato bo‘ldi; "
            "xabar va boshqa bosqichlar davom etdi. Batafsil bot loglarida.</i>"
            if had_error
            else ""
        )
        quality_note = ""
        try:
            from services.card_quality_service import build_report

            async with get_session() as session:
                quality_note = await build_report(session)
        except Exception:
            logger.exception("Karta sifat hisobotida xato")

        await _edit_status(
            f"{heading}\n"
            f"• Tekshirilgan anime kartalar: <b>{profile_stats['checked_cards']}</b> ta\n"
            f"• Yangilangan kartalar: <b>{profile_stats['updated_cards']}</b> ta\n"
            f"• AniList'dan topilgan profillar: <b>{profile_stats['api_profiles']}</b> ta\n"
            f"• AniList'da topilmagan profillar: <b>{profile_stats['failed_profiles']}</b> ta\n"
            f"• O'chirilgan dublikat postlar: <b>{removed}</b>\n"
            f"• Yangi/tiklangan postlar: <b>{sync_stats['posted']}</b>\n"
            f"• Yangilangan kanal postlari: <b>{sync_stats['updated_posts']}</b>\n"
            f"• Sinxronlashda xato bo'lgan kartalar: <b>{sync_stats['failed']}</b>\n"
            f"• Tekshirilgan faol kartalar: <b>{sync_stats['checked']}</b>{error_note}{quality_note}",
        )

    spawn(_startup_card_channel_reconcile())
    admin_chat_id = next(iter(settings.admin_ids), None)
    if admin_chat_id:
        spawn(persist_local_images(bot, admin_chat_id))

    try:
        logger.info("Anime Card Collection bot is starting polling...")
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        logger.info("Shutting down bot...")
        stop_event.set()
        await scheduler_task
        await channel_task
        if web_runner:
            await web_runner.cleanup()
        await lock_manager.close()
        await bot.session.close()
        await close_db()


if __name__ == "__main__":
    try:  # uvloop mavjud bo'lsa (Linux/macOS) event loop ancha tezroq ishlaydi
        import uvloop

        uvloop.install()
    except Exception:
        pass
    asyncio.run(main())
