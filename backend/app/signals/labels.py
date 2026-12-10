"""Signal labels and their precise definitions (also shown in the dashboard)."""
from __future__ import annotations

from enum import Enum


class SignalLabel(str, Enum):
    BUY_CANDIDATE = "BUY CANDIDATE"
    WATCH = "WATCH"
    NO_TRADE = "NO TRADE"
    EXIT = "EXIT"
    DATA_UNAVAILABLE = "DATA UNAVAILABLE"


DEFINITIONS: dict[str, str] = {
    SignalLabel.BUY_CANDIDATE.value: (
        "All conditions of an enabled strategy setup are met on the last completed daily candle; "
        "the current quote is FRESH (market open, quote age within the stale threshold); the price has "
        "crossed the entry trigger but is no more than max_trigger_distance_pct above it; the quality "
        "score is >= buy_score_threshold; reward/risk >= min_reward_risk; and the independent risk "
        "manager sized at least 1 share. It is a candidate for a PAPER trade only - never a live order."
    ),
    SignalLabel.WATCH.value: (
        "Either (a) all setup conditions are met and quality score >= watch_score_threshold, or (b) a "
        "near-miss setup (>= 75% of conditions met) with score >= buy_score_threshold and a trend that is "
        "not DOWN; and at least one BUY CANDIDATE condition is missing: setup incomplete, trigger not yet "
        "crossed, price too far above trigger, score below buy threshold, risk manager rejected sizing, "
        "or the market is closed (setup carried to the next session)."
    ),
    SignalLabel.NO_TRADE.value: (
        "Data is adequate but there is no qualifying setup, the stock fails a hard filter (penny-stock "
        "price floor, liquidity floor), or the quality score is below watch_score_threshold."
    ),
    SignalLabel.EXIT.value: (
        "Applies to an open paper position: stop-loss or target reached, the setup was invalidated "
        "(close/price below the invalidation level), or the configured square-off time arrived "
        "(no overnight positions in V1)."
    ),
    SignalLabel.DATA_UNAVAILABLE.value: (
        "Fewer than 60 valid daily candles, required indicators could not be computed, no quote was "
        "returned, or the quote is STALE while the market is open. No trade decision is made."
    ),
}
