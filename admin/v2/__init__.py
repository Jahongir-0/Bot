"""Admin paneli (v2): barcha bo‘limlar alohida modullarda, bu yerda bitta routerga yig‘iladi."""
from aiogram import Router

from admin.v2 import (
    hub,
    bulk_coins,
    card_tools,
    cards,
    json_import,
    quick_add,
    groups_drop,
    rbac,
    channels,
    ranks,
    quiz,
    games,
    auction,
    season,
    reklama,
    broadcast,
    report,
    history,
    groups_hub,
    referral,
    passive,
    admin_log,
    battle,
    visibility,
    system_settings,
    fraud,
    channel_hub,
    backup,
    support,
    economy,
    audit,
    season_prizes,
    staff,
    event_types,
    card_channel,
    puzzle,
)

router = Router(name="admin_v2")
router.include_router(hub.router)
router.include_router(admin_log.router)
router.include_router(cards.router)
router.include_router(json_import.router)
router.include_router(quick_add.router)
router.include_router(card_tools.router)
router.include_router(bulk_coins.router)
router.include_router(groups_drop.router)
router.include_router(rbac.router)
router.include_router(channels.router)
router.include_router(ranks.router)
router.include_router(quiz.router)
router.include_router(games.router)
router.include_router(auction.router)
router.include_router(season.router)
router.include_router(reklama.router)
router.include_router(broadcast.router)
router.include_router(report.router)
router.include_router(history.router)
router.include_router(groups_hub.router)
router.include_router(referral.router)
router.include_router(passive.router)
router.include_router(battle.router)
router.include_router(visibility.router)
router.include_router(system_settings.router)
router.include_router(fraud.router)
router.include_router(channel_hub.router)
router.include_router(backup.router)
router.include_router(support.router)
router.include_router(economy.router)
router.include_router(audit.router)
router.include_router(season_prizes.router)
router.include_router(staff.router)
router.include_router(event_types.router)
router.include_router(card_channel.router)
router.include_router(puzzle.router)

__all__ = ["router"]
