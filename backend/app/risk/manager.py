# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Independent risk manager.

Every paper entry - from the live engine, the backtester, or a manual dashboard
action - must pass ``RiskManager.evaluate``. Strategies only *propose* trades;
they cannot change limits or bypass any check here.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from app.config import RuntimeSettings
from app.market_data.base import Freshness
from app.risk.costs import apply_slippage, round_trip_cost


@dataclass
class TradeProposal:
    symbol: str
    entry: float
    stop: float
    target: float
    strategy: str
    freshness: Freshness
    avg_volume: float | None = None
    avg_traded_value: float | None = None
    lot_size: int = 1
    side: str = "BUY"


@dataclass
class ClosedTrade:
    """Minimal view of a finished paper (or backtest) trade, for protections."""

    symbol: str
    session_date: date
    net_pnl: float
    stop_loss_hit: bool


@dataclass
class PortfolioState:
    equity: float
    cash: float
    open_symbols: set[str]
    day_realized_net: float  # today's realized P&L net of fees
    day_unrealized: float  # current unrealized P&L on open positions
    pending_symbols: set[str] = field(default_factory=set)
    entries_today: int = 0  # paper entries already made this session (open or closed)
    recent_trades: list[ClosedTrade] = field(default_factory=list)  # closed trades, recent first or any order

    @property
    def day_pnl(self) -> float:
        return self.day_realized_net + self.day_unrealized


@dataclass
class RiskDecision:
    approved: bool
    qty: int = 0
    risk_amount: float = 0.0
    max_loss_at_stop: float = 0.0
    est_round_trip_costs: float = 0.0
    position_value: float = 0.0
    reward_risk: float | None = None
    reasons: list[str] = field(default_factory=list)
    checks: dict[str, bool] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "approved": self.approved, "qty": self.qty, "risk_amount": round(self.risk_amount, 2),
            "max_loss_at_stop": round(self.max_loss_at_stop, 2),
            "est_round_trip_costs": round(self.est_round_trip_costs, 2),
            "position_value": round(self.position_value, 2),
            "reward_risk": round(self.reward_risk, 2) if self.reward_risk is not None else None,
            "reasons": self.reasons, "checks": self.checks,
        }


class RiskManager:
    def __init__(self, settings: RuntimeSettings) -> None:
        self.cfg = settings

    def daily_loss_remaining(self, state: PortfolioState) -> float:
        return max(0.0, self.cfg.max_daily_loss_inr + min(0.0, state.day_pnl))

    def daily_limit_hit(self, state: PortfolioState) -> bool:
        return state.day_pnl <= -self.cfg.max_daily_loss_inr

    def evaluate(self, p: TradeProposal, state: PortfolioState, now: datetime, market_open: bool) -> RiskDecision:
        cfg = self.cfg
        d = RiskDecision(approved=False)
        reasons, checks = d.reasons, d.checks

        def check(name: str, ok: bool, why: str) -> None:
            checks[name] = ok
            if not ok:
                reasons.append(why)

        finite = all(math.isfinite(x) for x in (p.entry, p.stop, p.target))
        check("long_only", p.side == "BUY", "only long (BUY) paper entries are allowed in V1")
        check("valid_numbers", finite and p.entry > 0, "entry/stop/target not valid numbers")
        if not checks["valid_numbers"]:
            return d
        check("valid_stop", 0 < p.stop < p.entry, "stop-loss must be below entry and above zero")
        check("stop_not_too_wide", (p.entry - p.stop) / p.entry <= 0.10, "stop-loss wider than 10% of entry")
        check("valid_target", p.target > p.entry, "target must be above entry")
        rr = (p.target - p.entry) / (p.entry - p.stop) if p.entry > p.stop else None
        d.reward_risk = rr
        check("reward_risk", rr is not None and rr >= cfg.min_reward_risk,
              f"reward/risk {rr:.2f} below minimum {cfg.min_reward_risk}" if rr else "reward/risk undefined")
        check("not_penny", p.entry >= cfg.min_price_inr, f"price below minimum Rs {cfg.min_price_inr} (penny-stock filter)")
        check("fresh_data", p.freshness == Freshness.FRESH, f"market data is {p.freshness.value}, not FRESH")
        check("market_open", market_open, "market is closed")
        check("entry_window", now.time() <= cfg.hhmm("no_new_entries_after"),
              f"no new entries after {cfg.no_new_entries_after}")
        dup = p.symbol in state.open_symbols or p.symbol in state.pending_symbols
        check("no_duplicate", not dup, f"a paper position/order for {p.symbol} already exists")
        check("max_positions", len(state.open_symbols) < cfg.max_open_positions,
              f"maximum open positions ({cfg.max_open_positions}) reached")
        check("daily_loss_limit", not self.daily_limit_hit(state),
              f"daily loss limit Rs {cfg.max_daily_loss_inr} reached")
        min_value = cfg.min_avg_traded_value_cr * 1e7
        liquid = p.avg_traded_value is not None and p.avg_traded_value >= min_value
        check("liquidity", liquid, f"insufficient liquidity: 20-day avg traded value below Rs {cfg.min_avg_traded_value_cr} crore or unknown")
        self._protections(p, state, now.date(), check)
        if reasons:
            return d

        # ---- position sizing: risk amount / per-share risk, then caps -------
        budget = min(state.equity * cfg.risk_per_trade_pct / 100, cfg.max_risk_per_trade_inr,
                     self.daily_loss_remaining(state))
        d.risk_amount = budget
        entry_fill = apply_slippage(p.entry, "BUY", cfg.slippage_bps)
        stop_fill = apply_slippage(p.stop, "SELL", cfg.slippage_bps)
        per_share = entry_fill - stop_fill
        lot = max(1, p.lot_size)
        caps = {
            "risk budget": int(budget // per_share) if per_share > 0 else 0,
            "cash": int(state.cash * 0.995 // entry_fill),
            "allocation": int(state.equity * cfg.max_position_alloc_pct / 100 // entry_fill),
        }
        if p.avg_volume:
            caps["participation"] = int(p.avg_volume * cfg.max_participation_pct / 100)
        qty = min(caps.values())
        qty -= qty % lot
        # Shrink until loss at stop *including round-trip costs* fits the budget.
        while qty > 0:
            costs = round_trip_cost(entry_fill, stop_fill, qty, cfg.fees)
            if qty * per_share + costs <= budget and qty * entry_fill + costs / 2 <= state.cash:
                break
            qty -= lot
        if qty <= 0:
            binding = min(caps, key=caps.get)
            reasons.append(f"position size is zero (binding constraint: {binding}; risk budget Rs {budget:.2f}, "
                           f"risk per share Rs {per_share:.2f})")
            checks["quantity"] = False
            return d
        checks["quantity"] = True
        d.qty = qty
        d.est_round_trip_costs = round_trip_cost(entry_fill, p.target, qty, cfg.fees)
        d.max_loss_at_stop = qty * per_share + round_trip_cost(entry_fill, stop_fill, qty, cfg.fees)
        d.position_value = qty * entry_fill
        pr = cfg.protections
        if pr.enabled and pr.min_position_value_inr > 0:
            check("min_position_value", d.position_value >= pr.min_position_value_inr,
                  f"position value Rs {d.position_value:.0f} below minimum Rs {pr.min_position_value_inr:.0f} "
                  f"(the Rs {cfg.fees.brokerage_min_inr:g} minimum brokerage makes small orders too costly)")
        if pr.enabled and pr.min_gain_to_cost_multiple > 0:
            gain = qty * (p.target - entry_fill)
            need = pr.min_gain_to_cost_multiple * d.est_round_trip_costs
            check("gain_vs_costs", gain >= need,
                  f"expected gain at target Rs {gain:.2f} is less than {pr.min_gain_to_cost_multiple:g}x "
                  f"round-trip costs (Rs {need:.2f})")
        d.approved = not reasons
        return d

    def _protections(self, p: TradeProposal, state: PortfolioState, today: date, check) -> None:
        pr = self.cfg.protections
        if not pr.enabled:
            return
        if pr.max_entries_per_day > 0:
            check("max_entries_per_day", state.entries_today < pr.max_entries_per_day,
                  f"already {state.entries_today} paper entr{'y' if state.entries_today == 1 else 'ies'} today "
                  f"(limit {pr.max_entries_per_day} per day)")
        if pr.stoploss_guard_count > 0:
            since = today - timedelta(days=pr.stoploss_guard_days)
            stops = sum(1 for t in state.recent_trades if t.stop_loss_hit and t.session_date > since)
            check("stoploss_guard", stops < pr.stoploss_guard_count,
                  f"StoplossGuard: {stops} stop-losses in the last {pr.stoploss_guard_days} days "
                  f"(pause at {pr.stoploss_guard_count})")
        if pr.low_profit_min_trades > 0:
            since = today - timedelta(days=pr.low_profit_days)
            mine = [t.net_pnl for t in state.recent_trades if t.symbol == p.symbol and t.session_date > since]
            bad = len(mine) >= pr.low_profit_min_trades and sum(mine) < pr.low_profit_max_net_inr
            check("low_profit_symbol", not bad,
                  f"LowProfitPairs: {p.symbol} lost Rs {-sum(mine):.2f} net over its last {len(mine)} paper trades "
                  f"in {pr.low_profit_days} days")


def parse_hhmm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))
