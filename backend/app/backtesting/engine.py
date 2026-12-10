# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Daily-bar backtester that reuses the live strategy, scoring, risk and cost code.

Execution model (mirrors V1 intraday paper trading, no overnight holding):
* Setup and score for day t are computed from bars <= t-1 only (no look-ahead).
* Entry on day t if high_t >= trigger, at max(open_t, trigger) + slippage.
  Skipped if the open gaps more than ``max_trigger_distance_pct`` above the
  trigger (the live engine also refuses to chase).
* Exit on the same day. Daily bars do not reveal the intraday order of prices,
  so one of two documented fill models is used:
  - ``ohlc_path`` (default): the bar is assumed to trade open -> low -> high ->
    close when close >= open, else open -> high -> low -> close (the common
    "OHLC path" convention). Entry happens where the path first reaches the
    trigger; stop/target are only checked on the path *after* entry.
  - ``stop_first`` (most pessimistic): any low <= stop in the bar is a stop-out,
    even if that low happened before the entry; target only if the stop was
    not touched.
  Otherwise the trade exits at close_t (square-off).
* Fees: estimated intraday Indian costs both legs; slippage on both legs.
* Only symbols with data on a date are considered; missing candles are skipped,
  never filled. Survivorship bias: the universe is today's list, so results are
  biased upward - stated in every report.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import math
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from app.config import IST, RuntimeSettings
from app.indicators.technical import MIN_BARS, compute_all, sma
from app.market_data.base import Freshness
from app.paper_trading.analytics import max_drawdown, trade_stats
from app.risk.costs import apply_slippage, estimate_costs
from app.risk.manager import ClosedTrade, PortfolioState, RiskManager, TradeProposal
from app.signals.scoring import quality_score
from app.signals.strategies import STRATEGIES

DISCLAIMER = ("Backtest results are hypothetical, use simplified daily-bar execution, carry survivorship bias "
              "(current universe) and do not guarantee future performance.")


@dataclass
class BacktestResult:
    strategy: str
    start: date
    end: date
    params: dict
    trades: list[dict] = field(default_factory=list)
    equity_curve: list[dict] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    skipped: dict = field(default_factory=dict)


def _metrics(trades: list[dict], curve: list[dict], start_equity: float, start: date, end: date) -> dict:
    eq = [start_equity] + [p["equity"] for p in curve]
    final = eq[-1]
    mdd, mdd_pct = max_drawdown(eq)
    days = (end - start).days
    cagr = ((final / start_equity) ** (365.25 / days) - 1) * 100 if days >= 365 and final > 0 else None
    st = trade_stats([t["net_pnl"] for t in trades], [t["r_multiple"] for t in trades])
    rets = [t["return_pct"] for t in trades]
    st.update({
        "start_equity": round(start_equity, 2), "final_equity": round(final, 2),
        "total_return_pct": round((final / start_equity - 1) * 100, 2),
        "cagr_pct": round(cagr, 2) if cagr is not None else None,
        "cagr_note": None if cagr is not None else "period shorter than 1 year - CAGR not meaningful",
        "max_drawdown": round(mdd, 2), "max_drawdown_pct": round(mdd_pct, 2),
        "avg_trade_return_pct": round(sum(rets) / len(rets), 3) if rets else None,
        "total_costs": round(sum(t["fees"] for t in trades), 2),
        "exits": {k: sum(1 for t in trades if t["exit_reason"] == k) for k in ("STOP", "TARGET", "CLOSE")},
    })
    if st.get("profit_factor") == float("inf"):
        st["profit_factor"] = None
    return st


FILL_MODELS = ("ohlc_path", "stop_first")


def simulate_day(o: float, h: float, l: float, c: float, trigger: float, stop: float, target: float,
                 model: str = "ohlc_path") -> tuple[float, str, float] | None:
    """Entry and same-day exit on one daily bar. Returns (entry_ref, reason, exit_px)
    or None if the trigger was never reached."""
    if h < trigger:
        return None
    if model == "stop_first":
        entry = max(o, trigger)
        if l <= stop:
            return entry, "STOP", stop
        if h >= target:
            return entry, "TARGET", target
        return entry, "CLOSE", c
    if model != "ohlc_path":
        raise ValueError(f"unknown fill model {model}")
    path = [o, l, h, c] if c >= o else [o, h, l, c]
    entry = o if o >= trigger else None
    cur = o
    for p in path[1:]:
        if entry is None:
            if p >= trigger > cur:
                entry = trigger
                if p >= target:  # same up-leg continues to the target
                    return entry, "TARGET", target
        elif p < cur and p <= stop:
            return entry, "STOP", stop
        elif p > cur and p >= target:
            return entry, "TARGET", target
        cur = p
    return (entry, "CLOSE", c) if entry is not None else None


def run_backtest(
    strategy_name: str,
    candles: dict[str, pd.DataFrame],
    cfg: RuntimeSettings,
    start: date,
    end: date,
    benchmark: pd.DataFrame | None = None,
    train_fraction: float = 0.7,
    fill_model: str = "ohlc_path",
) -> BacktestResult:
    if fill_model not in FILL_MODELS:
        raise ValueError(f"fill_model must be one of {FILL_MODELS}")
    if strategy_name not in STRATEGIES:
        raise ValueError(f"unknown strategy {strategy_name}")
    if start >= end:
        raise ValueError("start must be before end")
    strat = STRATEGIES[strategy_name](cfg)
    risk = RiskManager(cfg)
    ind = {s: compute_all(df.sort_index()) for s, df in candles.items() if len(df) > MIN_BARS}
    regime = None
    if benchmark is not None and len(benchmark) > 50:
        b = benchmark.sort_index()
        regime = (b["close"] > sma(b["close"], 50))
        regime.index = regime.index.date
    all_dates = sorted({d for df in ind.values() for d in df.index.date if start <= d <= end})
    records = {s: df.to_dict("records") for s, df in ind.items()}  # plain rows: fast per-day access
    pos_maps = {s: {d: i for i, d in enumerate(df.index.date)} for s, df in ind.items()}

    cash = equity = cfg.starting_capital
    lookback = max(cfg.protections.stoploss_guard_days, cfg.protections.low_profit_days)
    trades: list[dict] = []
    curve: list[dict] = []
    skipped = {"no_trigger": 0, "gap_above_chase_limit": 0, "risk_rejected": 0, "score_below_threshold": 0}
    for d in all_dates:
        cands = []
        for s, df in ind.items():
            i = pos_maps[s].get(d)
            if i is None or i < MIN_BARS:
                continue
            # Bars strictly before d. Indicators were computed causally on the full series,
            # and setups/scores only read the last few rows, so a short window suffices.
            hist = records[s][max(0, i - 5):i]
            setup = strat.setup(hist)
            if not setup.valid:
                continue
            prev_day = df.index[i - 1].date()
            reg = bool(regime.get(prev_day)) if regime is not None and prev_day in regime.index else None
            sc = quality_score(hist, market_regime_up=reg)
            if sc.value < cfg.buy_score_threshold:
                skipped["score_below_threshold"] += 1
                continue
            cands.append((sc.value, s, setup, SimpleNamespace(**records[s][i]), SimpleNamespace(**hist[-1])))
        cands.sort(key=lambda x: -x[0])
        day_pnl, open_syms = 0.0, set()
        for score, s, setup, bar, prev in cands:
            if len(open_syms) >= cfg.max_open_positions:
                break
            if bar.high < setup.trigger:
                skipped["no_trigger"] += 1
                continue
            if bar.open > setup.trigger * (1 + cfg.max_trigger_distance_pct / 100):
                skipped["gap_above_chase_limit"] += 1
                continue
            entry_ref = max(float(bar.open), setup.trigger)
            stop, target = setup.stop, setup.target
            if entry_ref > setup.trigger:
                target = entry_ref + cfg.target_r_multiple * (entry_ref - stop)
            since = (d - timedelta(days=lookback)).isoformat()
            recent = [ClosedTrade(t["symbol"], date.fromisoformat(t["date"]), t["net_pnl"], t["exit_reason"] == "STOP")
                      for t in reversed(trades) if t["date"] > since] if cfg.protections.enabled else []
            state = PortfolioState(equity=equity, cash=cash, open_symbols=set(open_syms), day_realized_net=day_pnl,
                                   day_unrealized=0.0, entries_today=len(open_syms), recent_trades=recent)
            dec = risk.evaluate(
                TradeProposal(s, entry_ref, stop, target, strategy_name, Freshness.FRESH,
                              avg_volume=float(prev.avg_volume20), avg_traded_value=float(prev.avg_traded_value20)),
                state, datetime.combine(d, time(10, 0), tzinfo=IST), True)
            if not dec.approved:
                skipped["risk_rejected"] += 1
                continue
            sim = simulate_day(float(bar.open), float(bar.high), float(bar.low), float(bar.close),
                               setup.trigger, stop, target, fill_model)
            if sim is None:  # path never reached the trigger (not possible when high >= trigger)
                skipped["no_trigger"] += 1
                continue
            entry_ref, reason, px = sim
            qty = dec.qty
            fill_in = apply_slippage(entry_ref, "BUY", cfg.slippage_bps)
            fill_out = apply_slippage(px, "SELL", cfg.slippage_bps)
            fees = estimate_costs("BUY", fill_in, qty, cfg.fees).total + estimate_costs("SELL", fill_out, qty, cfg.fees).total
            gross = (fill_out - fill_in) * qty
            net = gross - fees
            cash += net
            equity = cash
            day_pnl += net
            open_syms.add(s)
            trades.append({
                "date": d.isoformat(), "symbol": s, "qty": qty, "entry": round(fill_in, 2), "exit": round(fill_out, 2),
                "stop": round(stop, 2), "target": round(target, 2), "exit_reason": reason, "score": score,
                "gross_pnl": round(gross, 2), "fees": round(fees, 2), "net_pnl": round(net, 2),
                "return_pct": round(net / (fill_in * qty) * 100, 3),
                "r_multiple": round(net / ((fill_in - stop) * qty), 2) if fill_in > stop else None,
            })
        curve.append({"date": d.isoformat(), "equity": round(equity, 2)})

    params = cfg.model_dump(exclude={"watchlist", "telegram_alerts"})
    params["fill_model"] = fill_model
    res = BacktestResult(strategy_name, start, end, params=params,
                         trades=trades, equity_curve=curve, skipped=skipped)
    res.metrics = _metrics(trades, curve, cfg.starting_capital, start, end)
    # Chronological split: fixed rules, so "train" is the in-sample observation window and
    # "test" the later out-of-sample window. No parameters are fitted on test data.
    if all_dates and 0 < train_fraction < 1:
        split = all_dates[int(len(all_dates) * train_fraction)]
        tr = [t for t in trades if t["date"] < split.isoformat()]
        te = [t for t in trades if t["date"] >= split.isoformat()]
        cv_tr = [p for p in curve if p["date"] < split.isoformat()]
        cv_te = [p for p in curve if p["date"] >= split.isoformat()]
        te_start_eq = cv_tr[-1]["equity"] if cv_tr else cfg.starting_capital
        res.metrics["in_sample"] = _metrics(tr, cv_tr, cfg.starting_capital, start, split)
        res.metrics["out_of_sample"] = _metrics(te, cv_te, te_start_eq, split, end)
        res.metrics["split_date"] = split.isoformat()
    res.metrics["benchmark"] = _benchmark(benchmark, candles, start, end)
    res.metrics["fill_model"] = fill_model
    res.metrics["disclaimer"] = DISCLAIMER
    return res


def _benchmark(benchmark: pd.DataFrame | None, candles: dict[str, pd.DataFrame], start: date, end: date) -> dict:
    def bh(df: pd.DataFrame) -> float | None:
        sel = df[(df.index.date >= start) & (df.index.date <= end)]["close"]
        return (float(sel.iloc[-1]) / float(sel.iloc[0]) - 1) * 100 if len(sel) >= 2 else None

    if benchmark is not None:
        r = bh(benchmark)
        if r is not None:
            return {"name": "NIFTY 50 buy & hold", "return_pct": round(r, 2)}
    rets = [x for x in (bh(df) for df in candles.values()) if x is not None and math.isfinite(x)]
    if rets:
        return {"name": "equal-weight buy & hold of tested symbols", "return_pct": round(sum(rets) / len(rets), 2)}
    return {"name": "unavailable", "return_pct": None}


def save_dataset(candles: dict[str, pd.DataFrame], out_dir: Path, tag: str) -> tuple[str, str]:
    """Persist the exact dataset used so the run is reproducible. Returns (path, sha256)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    frames = []
    for s, df in sorted(candles.items()):
        f = df.copy()
        f.insert(0, "symbol", s)
        frames.append(f)
    data = pd.concat(frames) if frames else pd.DataFrame()
    buf = io.StringIO()
    data.to_csv(buf, index_label="ts")
    raw = buf.getvalue().encode()
    sha = hashlib.sha256(raw).hexdigest()
    path = out_dir / f"dataset_{tag}_{sha[:12]}.csv.gz"
    if not path.exists():
        with gzip.open(path, "wb") as fh:
            fh.write(raw)
    return str(path), sha


def load_dataset(path: str) -> dict[str, pd.DataFrame]:
    df = pd.read_csv(path, index_col="ts", parse_dates=["ts"])
    df.index = pd.to_datetime(df.index, utc=True).tz_convert(IST)
    return {s: g.drop(columns="symbol") for s, g in df.groupby("symbol")}
