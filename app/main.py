import asyncio
import html
import logging

from aiogram.types import BotCommand

from app.bot_factory import create_bot, create_dispatcher
from app.scheduler import run_scheduler_loop
from config.settings import get_settings
from database.redis_client import init_lock_manager
from database.seed import seed_initial_data
from database.session import close_db, get_session, init_db
from services.admin_service import AdminService
from services.gameplay_service import GameplayService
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

        await AdminNotifier.send(
            bot,
            "card_sync",
            "🃏 <b>Karta kanali sinxronlash boshlandi.</b>\n"
            "Takroriy postlar, barcha faol kartalarning ma'lumoti va aliaslari AniList orqali tekshiriladi.",
        )
        try:
            async def _profile_progress(
                updated: int,
                total: int,
                character_name: str,
                anime_name: str,
            ) -> None:
                await AdminNotifier.send(
                    bot,
                    "card_sync",
                    f"🔄 <b>Profil yangilandi: {updated}/{total}</b>\n"
                    f"🎴 {html.escape(character_name)} · 📺 {html.escape(anime_name)}",
                )

            async with get_session() as session:
                from services.card_service import CardService
                profile_stats = await CardService.refresh_shared_profiles_from_api(
                    session,
                    progress=_profile_progress,
                )
                await session.commit()
            removed = await card_channel_service.remove_duplicate_channel_posts(bot)
            if removed:
                logger.warning("Bot ishga tushishida %s ta takroriy karta kanali posti o'chirildi", removed)
            sync_stats = await card_channel_service.sync_all_active_cards(bot, return_details=True)
            await AdminNotifier.send(
                bot,
                "card_sync",
                "✅ <b>Karta kanali sinxronlash tugadi.</b>\n"
                f"• Tekshirilgan anime kartalar: <b>{profile_stats['checked_cards']}</b> ta\n"
                f"• Yangilangan kartalar: <b>{profile_stats['updated_cards']}</b> ta\n"
                f"• AniList'dan topilgan profillar: <b>{profile_stats['api_profiles']}</b> ta\n"
                f"• AniList'da topilmagan profillar: <b>{profile_stats['failed_profiles']}</b> ta\n"
                f"• O'chirilgan dublikat postlar: <b>{removed}</b>\n"
                f"• Yangi/tiklangan postlar: <b>{sync_stats['posted']}</b>\n"
                f"• Yangilangan kanal postlari: <b>{sync_stats['updated_posts']}</b>\n"
                f"• Yetib qolgan postlar: <b>{sync_stats['posted']}</b>\n"
                f"• Tekshirilgan faol kartalar: <b>{sync_stats['checked']}</b>",
            )
        except Exception:
            logger.exception("Bot ishga tushganda karta kanali sinxronlanmadi")
            await AdminNotifier.send(
                bot,
                "card_sync",
                "⚠️ <b>Karta kanali sinxronlash xato bilan to'xtadi.</b>\n"
                "Bot loglarida batafsil xato ko'rinadi.",
            )

    asyncio.create_task(_startup_card_channel_reconcile())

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
