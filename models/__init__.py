"""ORM model registry."""

from models.card_channel import CardChannelPost
from models.rating import PeerEvent, SeasonPointLog
from models.puzzle import CardPuzzle, UserPuzzle
from models.event_category import EventCategory
from models.admin import AdminAction, AdminProfile, Ban, Setting
from models.base import Base
from models.card import Card
from models.event import Event
from models.group import Group, GroupDayActivity, GroupMember
from models.bonus_sub import BonusSubClaim
from models.duel import BattleDuel
from models.stars_spend import StarsSpend
from models.season_prize import SeasonPrizeCard
from models.limited_event import EventBroadcast, EventPurchase, LimitedEvent
from models.market import CardListing, Offer, PendingTransfer
from models.schedule import ActiveDrop, DropSchedule
from models.transaction import CoinTransaction, DailyReward, StarPayment
from models.user import User
from models.user_card import UserCard
from models.v2_features import (
    Achievement,
    AdCampaign,
    AdminRole,
    Auction,
    AuctionBid,
    BackupRecord,
    BotStoreListing,
    CardHistory,
    CardSuggestion,
    CardTrade,
    ForcedChannel,
    GameSession,
    Quiz,
    QuizAttempt,
    QuizQuestion,
    ScheduledMessage,
    Season,
    SeasonProgress,
    SecurityIncident,
    SupportMessage,
    SupportTicket,
    UserAchievement,
    UserNotification,
    WishlistItem,
)

__all__ = [
    "CardPuzzle",
    "UserPuzzle",
    "CardChannelPost",
    "EventCategory",
    "AdminProfile",
    "Achievement",
    "ActiveDrop",
    "AdCampaign",
    "AdminAction",
    "AdminRole",
    "Auction",
    "AuctionBid",
    "BackupRecord",
    "Ban",
    "Base",
    "BotStoreListing",
    "Card",
    "CardHistory",
    "CardListing",
    "CardSuggestion",
    "CardTrade",
    "CoinTransaction",
    "DailyReward",
    "DropSchedule",
    "Event",
    "EventBroadcast",
    "EventPurchase",
    "ForcedChannel",
    "GameSession",
    "Group",
    "GroupDayActivity",
    "SeasonPrizeCard",
    "BattleDuel",
    "BonusSubClaim",
    "StarsSpend",
    "GroupMember",
    "LimitedEvent",
    "Offer",
    "PendingTransfer",
    "Quiz",
    "QuizAttempt",
    "QuizQuestion",
    "ScheduledMessage",
    "Season",
    "SeasonProgress",
    "SecurityIncident",
    "Setting",
    "StarPayment",
    "SupportMessage",
    "SupportTicket",
    "User",
    "UserAchievement",
    "UserCard",
    "UserNotification",
    "WishlistItem",
]

