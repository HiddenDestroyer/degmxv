# free signals: https://194-242-56-10.sslip.io/m/gh
"""Signal engine: candles + quote + context -> one labelled, explained signal."""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import datetime

import pandas as pd

from app.config import RuntimeSettings
from app.indicators.technical import MIN_BARS, compute_all
from app.market_data.base import CandleSet, DataKind, Freshness, Quote
from app.risk.manager import PortfolioState, RiskManager, TradeProposal
from app.signals.labels import SignalLabel
from app.signals.scoring import quality_score
from app.signals.strategies import Setup, build_strategies

REQUIRED = ["sma50", "ema20", "ema50", "rsi14", "macd_hist", "atr14", "avg_traded_value20"]


@dataclass
class SignalResult:
    symbol: str
    label: SignalLabel
    company_name: str = ""
    exchange: str = "NSE"
    strategy: str | None = None
    reference_price: float | None = None
    price_ts: datetime | None = None
    data_source: str | None = None
    data_freshness: str = Freshness.UNAVAILABLE.value
    entry_trigger: str | None = None
    entry_price: float | None = None
    stop_loss: float | None = None
    target: float | None = None
    reward_risk: float | None = None
    suggested_qty: int | None = None
    est_costs: float | None = None
    score: float | None = None
    score_breakdown: dict = field(default_factory=dict)
    bullish: list[str] = field(default_factory=list)
    bearish: list[str] = field(default_factory=list)
    invalidation: list[str] = field(default_factory=list)
    risk_notes: list[str] = field(default_factory=list)
    indicators: dict = field(default_factory=dict)
    trigger_level: float | None = None
    avg_volume: float | None = None
    avg_traded_value: float | None = None

    def to_record(self) -> dict:
        d = asdict(self)
        d["label"] = self.label.value
        for k in ("trigger_level", "avg_volume", "avg_traded_value"):
            d.pop(k)
        return d


def _f(x) -> float | None:
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(x) or math.isinf(x) else round(x, 4)


def indicator_summary(r: pd.Series) -> dict:
    keys = ["close", "sma20", "sma50", "sma200", "ema20", "ema50", "rsi14", "macd", "macd_signal", "macd_hist",
            "atr14", "atr_pct", "rvol20", "support20", "resistance20", "avg_traded_value20", "avg_volume20",
            "ret_1d_pct", "ret_20d_pct"]
    out = {k: _f(r.get(k)) for k in keys}
    out["as_of"] = r.name.date().isoformat() if hasattr(r.name, "date") else str(r.name)
    return out


def trend_label(r: pd.Series) -> str:
    if not all(isinstance(r.get(k), float) and not math.isnan(r.get(k)) for k in ("sma50", "ema20")):
        return "UNKNOWN"
    if r.close > r.sma50 and r.ema20 > r.sma50:
        return "UP"
    if r.close < r.sma50 and r.ema20 < r.sma50:
        return "DOWN"
    return "SIDEWAYS"


class SignalEngine:
    def __init__(self, cfg: RuntimeSettings, risk: RiskManager) -> None:
        self.cfg = cfg
        self.risk = risk
        self.strategies = build_strategies(cfg)

    def evaluate(
        self,
        symbol: str,
        candles: CandleSet,
        quote: Quote | None,
        freshness: Freshness,
        now: datetime,
        market_open: bool,
        state: PortfolioState,
        regime_up: bool | None = None,
        company_name: str = "",
        tick: float = 0.05,
        lot_size: int = 1,
    ) -> SignalResult:
        res = SignalResult(symbol=symbol, label=SignalLabel.DATA_UNAVAILABLE, company_name=company_name or symbol,
                           data_freshness=freshness.value)
        if quote:
            res.reference_price, res.price_ts, res.data_source = quote.ltp, quote.quote_ts, quote.source
        df = candles.df
        if df is None or len(df) < MIN_BARS:
            res.risk_notes.append(f"only {0 if df is None else len(df)} daily candles (need {MIN_BARS})")
            res.data_source = res.data_source or candles.source
            return res
        ind = compute_all(df)
        r = ind.iloc[-1]
        res.indicators = indicator_summary(r)
        res.indicators["trend"] = trend_label(r)
        res.avg_volume, res.avg_traded_value = _f(r.avg_volume20), _f(r.avg_traded_value20)
        missing = [k for k in REQUIRED if _f(r.get(k)) is None]
        if missing:
            res.risk_notes.append(f"indicators unavailable: {missing}")
            return res
        if quote is None:
            res.risk_notes.append("no quote returned by any provider")
            return res
        if freshness == Freshness.STALE:
            if quote.data_kind == DataKind.DELAYED:
                res.risk_notes.append(f"quote from delayed source ({quote.source}) - no trade decisions on delayed data")
            else:
                age = (now - quote.quote_ts).total_seconds()
                res.risk_notes.append(f"quote is stale ({age:.0f}s old > {self.cfg.stale_quote_seconds}s) - "
                                      "no decision on stale prices")
            return res

        ltp = quote.ltp
        res.indicators["ltp_change_pct"] = _f(quote.change_pct)
        # Hard filters -> NO TRADE
        if ltp < self.cfg.min_price_inr:
            res.label = SignalLabel.NO_TRADE
            res.risk_notes.append(f"price Rs {ltp:.2f} below penny-stock floor Rs {self.cfg.min_price_inr}")
            return res
        if (res.avg_traded_value or 0) < self.cfg.min_avg_traded_value_cr * 1e7:
            res.label = SignalLabel.NO_TRADE
            res.risk_notes.append("insufficient liquidity (20-day average traded value below floor)")
            return res

        sc = quality_score(ind, ltp=ltp, vwap=quote.vwap, market_regime_up=regime_up)
        res.score, res.score_breakdown = sc.value, {"components": sc.components, "earned": sc.earned,
                                                    "available": sc.available,
                                                    "method": "100 * earned / available weights; not a probability"}
        res.bullish, res.bearish = list(sc.bullish), list(sc.bearish)

        setups: list[Setup] = [s.setup(ind, tick) for s in self.strategies]
        best = max(setups, key=lambda s: (s.valid, s.pass_ratio), default=None)
        if best is None or best.trigger is None:
            res.label = SignalLabel.NO_TRADE
            res.risk_notes.append("no strategy setup could be computed")
            return res
        res.strategy = best.strategy
        res.trigger_level = best.trigger
        res.entry_trigger = f"Price trades at or above {best.trigger:.2f} ({best.description})"
        res.stop_loss, res.target = best.stop, best.target
        res.invalidation = [x for x in best.invalidation if x]
        failed = [f"{c.name}: {c.detail}" for c in best.conditions if not c.passed]
        passed = [f"{c.name}: {c.detail}" for c in best.conditions if c.passed]
        res.bullish += [f"setup ✓ {p}" for p in passed]
        res.bearish += [f"setup ✗ {f}" for f in failed]

        if not best.valid:
            # Show the planned levels (entry = trigger) so stop/target read consistently.
            res.entry_price = best.trigger
            if best.trigger > best.stop:
                res.reward_risk = round((best.target - best.trigger) / (best.trigger - best.stop), 2)
            # Near-miss setups are only worth watching when quality is already high and the
            # stock is not in a downtrend; otherwise they are noise for a low-risk trader.
            if (best.pass_ratio >= 0.75 and sc.value >= self.cfg.buy_score_threshold
                    and res.indicators.get("trend") != "DOWN"):
                res.label = SignalLabel.WATCH
                res.risk_notes.append(f"setup incomplete ({len(failed)} condition(s) unmet)")
            else:
                res.label = SignalLabel.NO_TRADE
                res.risk_notes.append("no qualifying setup")
            return res

        # Setup valid: determine entry and run the independent risk manager.
        entry = max(ltp, best.trigger)
        stop = best.stop
        target = best.target
        if entry > best.trigger:
            # Price already above trigger: keep the structural stop and re-derive the
            # target from the actual entry, still capped by resistance for pullbacks.
            target = entry + self.cfg.target_r_multiple * (entry - stop)
            res20 = _f(r.resistance20)
            if best.strategy == "trend_pullback" and res20 and res20 > entry:
                target = min(target, res20)
            target = round(target, 2)
        res.entry_price, res.stop_loss, res.target = round(entry, 2), stop, target
        res.reward_risk = round((target - entry) / (entry - stop), 2) if entry > stop else None

        proposal = TradeProposal(symbol, entry, stop, target, best.strategy, freshness,
                                 avg_volume=res.avg_volume, avg_traded_value=res.avg_traded_value, lot_size=lot_size)
        decision = self.risk.evaluate(proposal, state, now, market_open)
        res.suggested_qty = decision.qty or None
        res.est_costs = round(decision.est_round_trip_costs, 2) if decision.qty else None

        triggered = ltp >= best.trigger
        too_far = ltp > best.trigger * (1 + self.cfg.max_trigger_distance_pct / 100)
        if not market_open:
            res.label = SignalLabel.WATCH if sc.value >= self.cfg.watch_score_threshold else SignalLabel.NO_TRADE
            res.risk_notes.append("market closed - setup carried to next session; trigger must be re-checked live")
        elif not triggered:
            res.label = SignalLabel.WATCH if sc.value >= self.cfg.watch_score_threshold else SignalLabel.NO_TRADE
            res.risk_notes.append(f"trigger {best.trigger:.2f} not yet crossed (LTP {ltp:.2f})")
        elif too_far:
            res.label = SignalLabel.WATCH
            res.risk_notes.append(f"price {ltp:.2f} more than {self.cfg.max_trigger_distance_pct}% above trigger - not chasing")
        elif sc.value < self.cfg.buy_score_threshold:
            res.label = SignalLabel.WATCH if sc.value >= self.cfg.watch_score_threshold else SignalLabel.NO_TRADE
            res.risk_notes.append(f"quality score {sc.value} below buy threshold {self.cfg.buy_score_threshold}")
        elif not decision.approved:
            res.label = SignalLabel.WATCH
            res.risk_notes += [f"risk manager: {x}" for x in decision.reasons]
        else:
            res.label = SignalLabel.BUY_CANDIDATE
            res.risk_notes.append(
                f"risk manager approved {decision.qty} share(s); max loss at stop incl. costs "
                f"Rs {decision.max_loss_at_stop:.2f}; position value Rs {decision.position_value:.2f}")
        return res
