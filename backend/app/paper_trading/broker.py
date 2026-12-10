"""Local paper broker. Simulated fills only - nothing here talks to a real broker.

Guarantees:
* every order has a unique ``idempotency_key`` (DB constraint) so a retried or
  re-run job can never double-enter or double-exit;
* at most one OPEN position per symbol per account (partial unique index);
* cash, order, position and journal updates happen in one DB transaction.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import FeeSettings, RuntimeSettings
from app.database.models import PaperAccount, PaperOrder, PaperPosition, Trade
from app.risk.costs import apply_slippage, estimate_costs, round_to_tick

log = logging.getLogger(__name__)


class DuplicateOrder(Exception):
    pass


class InsufficientCash(Exception):
    pass


@dataclass
class ExitDecision:
    reason: str  # STOP_LOSS | TARGET | SQUARE_OFF | INVALIDATED | OVERNIGHT_RECOVERY | MANUAL
    detail: str


def get_active_account(s: Session, starting_capital: float) -> PaperAccount:
    acc = s.execute(select(PaperAccount).where(PaperAccount.is_active.is_(True))).scalar_one_or_none()
    if acc is None:
        acc = PaperAccount(name="Paper account", starting_capital=starting_capital, cash=starting_capital)
        s.add(acc)
        s.flush()
    return acc


def reset_account(s: Session, starting_capital: float) -> PaperAccount:
    """Archive the current account and start a fresh one. Refuses with open positions."""
    acc = get_active_account(s, starting_capital)
    open_n = s.scalar(select(func.count()).select_from(PaperPosition).where(
        PaperPosition.account_id == acc.id, PaperPosition.status == "OPEN"))
    if open_n:
        raise ValueError("close open paper positions before resetting the account")
    acc.is_active = False
    new = PaperAccount(name="Paper account", starting_capital=starting_capital, cash=starting_capital)
    s.add(new)
    s.flush()
    return new


def open_positions(s: Session, account_id: int) -> list[PaperPosition]:
    return list(s.execute(select(PaperPosition).where(
        PaperPosition.account_id == account_id, PaperPosition.status == "OPEN")).scalars())


class PaperBroker:
    def __init__(self, cfg: RuntimeSettings) -> None:
        self.cfg = cfg

    @property
    def fees(self) -> FeeSettings:
        return self.cfg.fees

    @staticmethod
    def product_for(pos_session: date, today: date) -> str:
        # Intraday by design; a position that survived past its session (e.g. the
        # laptop shut down before square-off) is costed as delivery.
        return "INTRADAY" if pos_session == today else "DELIVERY"

    def buy(
        self, s: Session, account: PaperAccount, *, symbol: str, qty: int, price: float, stop: float, target: float,
        strategy: str, reason: str, idempotency_key: str, now: datetime, session_date: date,
        signal_id: int | None = None, tick: float = 0.05,
    ) -> PaperPosition:
        if qty <= 0:
            raise ValueError("quantity must be positive")
        if s.execute(select(PaperOrder.id).where(PaperOrder.idempotency_key == idempotency_key)).first():
            raise DuplicateOrder(idempotency_key)
        fill = round_to_tick(apply_slippage(price, "BUY", self.cfg.slippage_bps), tick)
        costs = estimate_costs("BUY", fill, qty, self.fees, "INTRADAY")
        need = fill * qty + costs.total
        if need > account.cash + 1e-6:
            raise InsufficientCash(f"need Rs {need:.2f}, cash Rs {account.cash:.2f}")
        try:
            with s.begin_nested():
                order = PaperOrder(
                    account_id=account.id, idempotency_key=idempotency_key, symbol=symbol, side="BUY", qty=qty,
                    requested_price=price, fill_price=fill, slippage=round(fill - price, 4), fees=costs.total,
                    fee_breakdown=costs.to_dict(), status="FILLED", reason=reason, signal_id=signal_id, created_at=now,
                )
                s.add(order)
                pos = PaperPosition(
                    account_id=account.id, symbol=symbol, strategy=strategy, status="OPEN", qty=qty, initial_qty=qty,
                    entry_price=fill, stop_loss=stop, target=target, entry_fees=costs.total, last_price=price,
                    last_price_ts=now, opened_at=now, entry_reason=reason, signal_id=signal_id,
                    session_date=session_date,
                )
                s.add(pos)
                s.flush()
                order.position_id = pos.id
                account.cash -= need
        except IntegrityError as exc:
            raise DuplicateOrder(f"{idempotency_key}: {exc.orig}") from None
        log.info("paper BUY %s x%d @ %.2f (fees %.2f)", symbol, qty, fill, costs.total, extra={"symbol": symbol})
        return pos

    def sell(
        self, s: Session, account: PaperAccount, pos: PaperPosition, *, price: float, reason: str, detail: str,
        now: datetime, today: date, qty: int | None = None, tick: float = 0.05,
        data_source: str | None = None, data_freshness: str | None = None, signal_ts: datetime | None = None,
    ) -> Trade | None:
        if pos.status != "OPEN":
            raise DuplicateOrder(f"position {pos.id} already closed")
        qty = pos.qty if qty is None else qty
        if not 0 < qty <= pos.qty:
            raise ValueError("invalid exit quantity")
        key = f"exit:{pos.id}:{pos.qty}:{qty}"
        if s.execute(select(PaperOrder.id).where(PaperOrder.idempotency_key == key)).first():
            raise DuplicateOrder(key)
        fill = round_to_tick(apply_slippage(price, "SELL", self.cfg.slippage_bps), tick)
        product = self.product_for(pos.session_date, today)
        costs = estimate_costs("SELL", fill, qty, self.fees, product)
        with s.begin_nested():
            s.add(PaperOrder(
                account_id=account.id, idempotency_key=key, symbol=pos.symbol, side="SELL", qty=qty,
                requested_price=price, fill_price=fill, slippage=round(price - fill, 4), fees=costs.total,
                fee_breakdown=costs.to_dict(), status="FILLED", reason=f"{reason}: {detail}", position_id=pos.id,
                signal_id=pos.signal_id, created_at=now,
            ))
            account.cash += fill * qty - costs.total
            pos.realized_pnl += (fill - pos.entry_price) * qty
            pos.exit_fees += costs.total
            pos.qty -= qty
            pos.last_price, pos.last_price_ts = price, now
            trade = None
            if pos.qty == 0:
                pos.status, pos.closed_at = "CLOSED", now
                trade = self._journal(s, pos, reason, detail, now, data_source, data_freshness, signal_ts)
        log.info("paper SELL %s x%d @ %.2f (%s)", pos.symbol, qty, fill, reason, extra={"symbol": pos.symbol})
        return trade

    def _journal(self, s: Session, pos: PaperPosition, reason: str, detail: str, now: datetime,
                 data_source: str | None, data_freshness: str | None, signal_ts: datetime | None) -> Trade:
        sells = s.execute(select(PaperOrder).where(PaperOrder.position_id == pos.id, PaperOrder.side == "SELL")).scalars().all()
        sold = sum(o.qty for o in sells)
        exit_px = sum(o.fill_price * o.qty for o in sells) / sold
        fees = pos.entry_fees + pos.exit_fees
        net = pos.realized_pnl - fees
        risk_per_share = pos.entry_price - pos.stop_loss
        r_mult = net / (risk_per_share * pos.initial_qty) if risk_per_share > 0 else None
        outcome = "WIN" if net > 0.005 else "LOSS" if net < -0.005 else "BREAKEVEN"
        t = Trade(
            account_id=pos.account_id, position_id=pos.id, symbol=pos.symbol, strategy=pos.strategy,
            qty=pos.initial_qty, entry_price=pos.entry_price, exit_price=round(exit_px, 2), stop_loss=pos.stop_loss,
            target=pos.target, gross_pnl=round(pos.realized_pnl, 2), fees=round(fees, 2), net_pnl=round(net, 2),
            r_multiple=round(r_mult, 2) if r_mult is not None else None,
            slippage_assumption_bps=self.cfg.slippage_bps, entry_at=pos.opened_at, exit_at=now,
            entry_reason=pos.entry_reason, exit_reason=f"{reason}: {detail}", outcome=outcome,
            data_source=data_source, data_freshness=data_freshness, signal_ts=signal_ts,
            session_date=pos.session_date,
        )
        s.add(t)
        s.flush()
        return t

    def exit_decision(self, pos: PaperPosition, ltp: float, now: datetime, today: date) -> ExitDecision | None:
        if pos.session_date < today and not self.cfg.allow_overnight:
            return ExitDecision("OVERNIGHT_RECOVERY", f"position from {pos.session_date} carried past its session "
                                "(app was not running at square-off); exiting at first fresh price")
        if ltp <= pos.stop_loss:
            return ExitDecision("STOP_LOSS", f"LTP {ltp:.2f} <= stop {pos.stop_loss:.2f}")
        if ltp >= pos.target:
            return ExitDecision("TARGET", f"LTP {ltp:.2f} >= target {pos.target:.2f}")
        if not self.cfg.allow_overnight and now.time() >= self.cfg.hhmm("square_off_time"):
            return ExitDecision("SQUARE_OFF", f"square-off time {self.cfg.square_off_time} reached (no overnight positions)")
        return None
