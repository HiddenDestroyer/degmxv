"""Portfolio valuation and performance statistics."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import IST
from app.database.models import PaperAccount, PaperPosition, PortfolioSnapshot, Trade


@dataclass
class Valuation:
    cash: float
    holdings_value: float
    equity: float
    unrealized_pnl: float
    realized_net_total: float
    realized_net_today: float
    fees_today: float
    total_pnl: float
    day_pnl: float
    open_positions: int

    def to_dict(self) -> dict:
        return {k: round(v, 2) if isinstance(v, float) else v for k, v in self.__dict__.items()}


def value_portfolio(s: Session, acc: PaperAccount, today: date) -> Valuation:
    positions = s.execute(select(PaperPosition).where(PaperPosition.account_id == acc.id)).scalars().all()
    open_pos = [p for p in positions if p.status == "OPEN"]
    holdings = sum((p.last_price or p.entry_price) * p.qty for p in open_pos)
    # Unrealized on open quantity, gross of the (estimated) exit costs not yet paid.
    unreal = sum(((p.last_price or p.entry_price) - p.entry_price) * p.qty for p in open_pos)
    trades = s.execute(select(Trade).where(Trade.account_id == acc.id)).scalars().all()
    realized_total = sum(t.net_pnl for t in trades)
    today_trades = [t for t in trades if t.exit_at.date() == today or t.session_date == today]
    realized_today = sum(t.net_pnl for t in today_trades)
    # Entry fees of still-open positions are already out of cash; count them today.
    open_entry_fees_today = sum(p.entry_fees for p in open_pos if p.session_date == today)
    partial_today = sum(p.realized_pnl - p.exit_fees for p in open_pos if p.qty < p.initial_qty)
    equity = acc.cash + holdings
    return Valuation(
        cash=acc.cash, holdings_value=holdings, equity=equity, unrealized_pnl=unreal,
        realized_net_total=realized_total, realized_net_today=realized_today + partial_today - open_entry_fees_today,
        fees_today=sum(t.fees for t in today_trades) + open_entry_fees_today,
        total_pnl=equity - acc.starting_capital,
        day_pnl=realized_today + partial_today - open_entry_fees_today + unreal,
        open_positions=len(open_pos),
    )


def snapshot(s: Session, acc: PaperAccount, v: Valuation, now) -> None:
    s.add(PortfolioSnapshot(account_id=acc.id, ts=now, cash=v.cash, holdings_value=v.holdings_value,
                            equity=v.equity, realized_pnl=v.realized_net_total, unrealized_pnl=v.unrealized_pnl))


def max_drawdown(equity: list[float]) -> tuple[float, float]:
    """Returns (max drawdown in currency, as % of peak)."""
    peak, mdd, mdd_pct = float("-inf"), 0.0, 0.0
    for e in equity:
        peak = max(peak, e)
        dd = peak - e
        if dd > mdd:
            mdd, mdd_pct = dd, dd / peak * 100 if peak > 0 else 0.0
    return mdd, mdd_pct


def trade_stats(net_pnls: list[float], r_multiples: list[float | None] | None = None) -> dict:
    n = len(net_pnls)
    wins = [p for p in net_pnls if p > 0.005]
    losses = [p for p in net_pnls if p < -0.005]
    gross_win, gross_loss = sum(wins), -sum(losses)
    rs = [r for r in (r_multiples or []) if r is not None]
    return {
        "trades": n,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": round(len(wins) / n * 100, 1) if n else None,
        "avg_win": round(gross_win / len(wins), 2) if wins else None,
        "avg_loss": round(-gross_loss / len(losses), 2) if losses else None,
        "avg_trade": round(sum(net_pnls) / n, 2) if n else None,
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss > 0 else (None if not wins else float("inf")),
        "avg_r_multiple": round(sum(rs) / len(rs), 2) if rs else None,
        "net_pnl": round(sum(net_pnls), 2),
    }


def performance(s: Session, acc: PaperAccount) -> dict:
    trades = s.execute(select(Trade).where(Trade.account_id == acc.id).order_by(Trade.exit_at)).scalars().all()
    snaps = s.execute(select(PortfolioSnapshot).where(PortfolioSnapshot.account_id == acc.id)
                      .order_by(PortfolioSnapshot.ts)).scalars().all()
    curve = [{"ts": x.ts.astimezone(IST).isoformat(timespec="seconds"), "equity": round(x.equity, 2)} for x in snaps]
    eq = [acc.starting_capital] + [x.equity for x in snaps]
    mdd, mdd_pct = max_drawdown(eq)
    stats = trade_stats([t.net_pnl for t in trades], [t.r_multiple for t in trades])
    stats.update({"max_drawdown": round(mdd, 2), "max_drawdown_pct": round(mdd_pct, 2),
                  "total_fees": round(sum(t.fees for t in trades), 2)})
    if stats.get("profit_factor") == float("inf"):
        stats["profit_factor"] = None
    return {"stats": stats, "equity_curve": curve[-2000:]}
