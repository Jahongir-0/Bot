from aiogram.filters.callback_data import CallbackData

# Callback data ichida ':' ajratuvchi belgi ishlatilishi mumkin emas (masalan, "Mobile Legends: Bang Bang").
# Shuning uchun matn maydonlaridagi ':' pack paytida xavfsiz belgiga almashtiriladi, unpack paytida qaytariladi.
# Telegram 64 bayt chegarasiga sig'masa, eng uzun matn maydoni avtomatik qisqartiriladi.
_ESC = "\u00a6"  # ¦


class SafeCbMixin:
    """CallbackData uchun: matndagi ':' va uzun qiymatlar xato (ValueError) bermasligi uchun."""

    @classmethod
    def unpack(cls, value: str):
        obj = super().unpack(value)  # type: ignore[misc]
        fix = {
            k: v.replace(_ESC, ":")
            for k, v in obj.model_dump().items()
            if isinstance(v, str) and _ESC in v
        }
        return obj.model_copy(update=fix) if fix else obj

    def pack(self) -> str:
        data = self.model_dump()  # type: ignore[attr-defined]
        fix = {k: v.replace(":", _ESC) for k, v in data.items() if isinstance(v, str) and ":" in v}
        obj = self.model_copy(update=fix) if fix else self  # type: ignore[attr-defined]
        for _ in range(120):
            try:
                return CallbackData.pack(obj)
            except ValueError as exc:
                if "too long" not in str(exc).lower():
                    raise
                d = obj.model_dump()
                name = max(
                    (k for k, v in d.items() if isinstance(v, str) and v),
                    key=lambda k: len(d[k].encode("utf-8")),
                    default=None,
                )
                if name is None:
                    raise
                obj = obj.model_copy(update={name: d[name][:-1]})
        return CallbackData.pack(obj)


class NavCb(SafeCbMixin, CallbackData, prefix="nav"):
    owner_id: int
    target: str


class DropCb(SafeCbMixin, CallbackData, prefix="drop"):
    action: str
    drop_id: int


class EvtCb(SafeCbMixin, CallbackData, prefix="evt"):
    """Ommaviy event tugmalari (guruh e'lonlarida hamma bosa oladi)."""

    action: str
    event_id: int


class GiveCb(SafeCbMixin, CallbackData, prefix="gv"):
    owner_id: int
    action: str
    user_card_id: int = 0


class CollectionCb(SafeCbMixin, CallbackData, prefix="col"):
    owner_id: int
    action: str
    filter_val: str = "all"
    sort_by: str = "newest"
    page: int = 1
    item_id: int = 0


class MarketCb(SafeCbMixin, CallbackData, prefix="mkt"):
    owner_id: int
    action: str
    listing_id: int = 0
    page: int = 1


class SearchCb(SafeCbMixin, CallbackData, prefix="srch"):
    owner_id: int
    action: str
    mode: str = "character"
    query: str = ""
    page: int = 1
    user_card_id: int = 0


class OfferCb(SafeCbMixin, CallbackData, prefix="ofr"):
    owner_id: int
    action: str
    offer_id: int = 0
    user_card_id: int = 0
    page: int = 1


class TransferCb(SafeCbMixin, CallbackData, prefix="trf"):
    owner_id: int
    action: str
    transfer_id: int


class RankingCb(SafeCbMixin, CallbackData, prefix="rnk"):
    owner_id: int
    scope: str = "global"  # global, group, groups, coins, xp, quiz, games, trades, auction, refs, season, activity, rare, mythic, divine
    period: str = "all"    # all, weekly, monthly


class QuestCb(SafeCbMixin, CallbackData, prefix="qst"):
    owner_id: int
    action: str


class BonusSubCb(SafeCbMixin, CallbackData, prefix="bsb"):
    owner_id: int
    act: str  # det | claim
    c: int = 0  # ForcedChannel.id


class LangCb(SafeCbMixin, CallbackData, prefix="lng"):
    owner_id: int
    lang: str = "uz"


class StarsCb(SafeCbMixin, CallbackData, prefix="str"):
    owner_id: int
    action: str
    package_id: str = ""


class AdminCb(SafeCbMixin, CallbackData, prefix="adm"):
    owner_id: int
    section: str
    action: str = "view"
    target_id: int = 0
    extra: str = ""
    page: int = 1


# ---------------- V2 Compact CallbackData classes (har biri <= 64 bytes) ----------------

class AdmV2Cb(SafeCbMixin, CallbackData, prefix="av2"):
    owner_id: int
    sec: str
    act: str = "v"
    tid: int = 0
    ext: str = ""
    p: int = 1


class QuizCb(SafeCbMixin, CallbackData, prefix="qz"):
    owner_id: int
    act: str = "v"  # v, play, ans, hist
    qid: int = 0
    opt: int = 0


class GameCb(SafeCbMixin, CallbackData, prefix="gm"):
    owner_id: int
    act: str = "v"  # v, dice, pick, flip, flip_go, lucky, lucky_pick, slots, slots_go, mines, mines_go, mines_open, mines_cash, wheel, wheel_go
    val: int = 0
    extra: str = ""


class AucCb(SafeCbMixin, CallbackData, prefix="auc"):
    owner_id: int
    act: str = "v"  # v, det, bid, custom, mine, new, uc_new, dur, cancel_u
    aid: int = 0
    amt: int = 0
    p: int = 1


class WishCb(SafeCbMixin, CallbackData, prefix="wsh"):
    owner_id: int
    act: str = "v"  # v, add, del, top
    cid: int = 0
    p: int = 1


class VipCb(SafeCbMixin, CallbackData, prefix="vip"):
    owner_id: int
    act: str = "v"  # v, buy_stars, buy_coins
    tier: str = ""


class AchCb(SafeCbMixin, CallbackData, prefix="ach"):
    owner_id: int
    act: str = "v"  # v, frames, bgs, badges, titles, equip, season
    code: str = ""
    p: int = 1


class SupCb(SafeCbMixin, CallbackData, prefix="sup"):
    owner_id: int
    act: str = "v"  # v, new, view, reply, close, check_sub
    tid: int = 0
    p: int = 1


class TradeCb(SafeCbMixin, CallbackData, prefix="trd"):
    owner_id: int
    act: str = "v"  # v, pick, accept, reject, cancel
    tid: int = 0
    ucid: int = 0
    p: int = 1


class NotifCb(SafeCbMixin, CallbackData, prefix="ntf"):
    owner_id: int
    act: str = "v"  # v, read_all, read
    nid: int = 0
    p: int = 1


class PackCb(SafeCbMixin, CallbackData, prefix="pck"):
    owner_id: int
    act: str = "v"  # v, open
    tier: str = ""


class BotStoreCb(SafeCbMixin, CallbackData, prefix="bst"):
    owner_id: int
    act: str = "v"  # v, buy_list, buy_det, buy_go, sell_list, sell_det, sell_go, adm, adm_add, adm_del, disc
    lid: int = 0
    p: int = 1


class SuggestCb(SafeCbMixin, CallbackData, prefix="sug"):
    owner_id: int
    act: str = "new"  # new, med, list, adm, ok, no
    sid: int = 0
    p: int = 1
    ext: str = ""



class GAdmCb(SafeCbMixin, CallbackData, prefix="gad"):
    """Bosh admin guruh paneli: owner_id — admin, t — foydalanuvchi (DB id), a — amal, x — qo'shimcha."""
    owner_id: int
    t: int
    a: str
    x: str = ""


class PuzCb(SafeCbMixin, CallbackData, prefix="puz"):
    """Karta bo'laklari (puzzle): act — amal, pid — puzzle ID, x — bo'lak indeksi."""
    owner_id: int
    act: str
    pid: int = 0
    x: int = 0
