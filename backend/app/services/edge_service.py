"""Database side of the edge check: trials bookkeeping and live-trade validation."""
from __future__ import annotations

from datetime import date

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.backtesting.validation import moments, trial_key, validate
from app.database.models import PaperAccount, Trade, Trial


def log_trial(s: Session, strategy: str, params: dict, symbols, start: date, end: date, trades: list[dict],
              backtest_run_id: int | None, source: str = "backtest") -> Trial:
    m = moments([t.get("return_pct") for t in trades])
    t = Trial(trial_key=trial_key(strategy, params, symbols), strategy=strategy, source=source,
              backtest_run_id=backtest_run_id, start_date=start, end_date=end, n_trades=len(trades),
              sharpe_per_trade=m["sr"] if m else None, net_pnl=float(sum(x.get("net_pnl") or 0 for x in trades)))
    s.add(t)
    s.flush()
    return t


def trial_stats(s: Session) -> tuple[int, float]:
    """(N distinct variants ever tried, variance of their per-trade Sharpe ratios).

    Repeated runs of the same variant (e.g. the nightly re-run) count once, using the
    latest Sharpe for that variant. N is never below 1."""
    rows = s.execute(select(Trial.trial_key, Trial.sharpe_per_trade).order_by(Trial.id)).all()
    latest: dict[str, float | None] = {}
    for key, sr in rows:
        latest[key] = sr
    srs = [v for v in latest.values() if v is not None]
    var = float(np.var(srs, ddof=1)) if len(srs) >= 2 else 0.0
    return max(1, len(latest)), var


def live_trades(s: Session, acc: PaperAccount) -> list[dict]:
    rows = s.execute(select(Trade).where(Trade.account_id == acc.id).order_by(Trade.exit_at)).scalars().all()
    return [{"net_pnl": t.net_pnl, "gross_pnl": t.gross_pnl, "date": t.session_date.isoformat(),
             "return_pct": t.net_pnl / (t.entry_price * t.qty) * 100 if t.entry_price * t.qty > 0 else None,
             "strategy": t.strategy} for t in rows]


def live_validation(s: Session, acc: PaperAccount) -> dict:
    trades = live_trades(s, acc)
    n, var = trial_stats(s)
    out = {"overall": validate(trades, n, var), "by_strategy": {}}
    for strat in sorted({t["strategy"] for t in trades}):
        sub = [t for t in trades if t["strategy"] == strat]
        out["by_strategy"][strat] = validate(sub, n, var)
    out["note"] = ("Sharpe ratios are per trade. N trials counts every distinct backtest variant ever run "
                   "(logged in the trials table); it makes the deflated Sharpe stricter.")
    return out
