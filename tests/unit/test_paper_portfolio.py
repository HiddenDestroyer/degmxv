from datetime import date, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.config import IST, RuntimeSettings
from app.database.models import PaperOrder, PaperPosition, Trade
from app.database.session import session_scope
from app.paper_trading.analytics import max_drawdown, trade_stats, value_portfolio
from app.paper_trading.broker import DuplicateOrder, InsufficientCash, PaperBroker, get_active_account, reset_account

NOW = datetime(2026, 11, 4, 11, 30, tzinfo=IST)
TODAY = NOW.date()


def _buy(s, broker, acc, key="k1", sym="ABC", qty=4, price=500.0):
    return broker.buy(s, acc, symbol=sym, qty=qty, price=price, stop=490.0, target=520.0, strategy="t",
                      reason="test", idempotency_key=key, now=NOW, session_date=TODAY)


def test_buy_sell_pnl_fees_cash(db):
    cfg = RuntimeSettings()
    br = PaperBroker(cfg)
    with session_scope() as s:
        acc = get_active_account(s, 5000)
        pos = _buy(s, br, acc)
        assert pos.entry_price == pytest.approx(500.25)  # 5 bps slippage, tick 0.05
        cash_after_buy = acc.cash
        assert cash_after_buy == pytest.approx(5000 - 500.25 * 4 - pos.entry_fees)
        t = br.sell(s, acc, pos, price=520.0, reason="TARGET", detail="t", now=NOW, today=TODAY)
        assert pos.status == "CLOSED" and t.outcome == "WIN"
        assert t.gross_pnl == pytest.approx((519.75 - 500.25) * 4)
        assert t.net_pnl == pytest.approx(t.gross_pnl - t.fees, abs=0.01)
        assert acc.cash == pytest.approx(5000 + t.net_pnl, abs=0.01)
        v = value_portfolio(s, acc, TODAY)
        assert v.equity == pytest.approx(acc.cash) and v.open_positions == 0
        assert v.day_pnl == pytest.approx(t.net_pnl, abs=0.01)


def test_partial_exit_then_full(db):
    br = PaperBroker(RuntimeSettings())
    with session_scope() as s:
        acc = get_active_account(s, 5000)
        pos = _buy(s, br, acc)
        assert br.sell(s, acc, pos, price=510, reason="MANUAL", detail="half", now=NOW, today=TODAY, qty=2) is None
        assert pos.qty == 2 and pos.status == "OPEN"
        t = br.sell(s, acc, pos, price=505, reason="MANUAL", detail="rest", now=NOW, today=TODAY)
        assert t.qty == 4 and t.exit_price == pytest.approx((509.75 * 2 + 504.75 * 2) / 4, abs=0.01)


def test_duplicate_prevention_idempotency_and_unique_open_position(db):
    br = PaperBroker(RuntimeSettings())
    with session_scope() as s:
        acc = get_active_account(s, 5000)
        _buy(s, br, acc, qty=1)
        with pytest.raises(DuplicateOrder):
            _buy(s, br, acc, key="k1", qty=1)  # same idempotency key
        with pytest.raises(DuplicateOrder):
            _buy(s, br, acc, key="k2", qty=1)  # second OPEN position same symbol -> partial unique index
    with session_scope() as s:
        assert len(s.execute(select(PaperPosition)).scalars().all()) == 1
        assert len(s.execute(select(PaperOrder)).scalars().all()) == 1


def test_db_constraint_blocks_duplicate_open_positions_directly(db):
    with pytest.raises(IntegrityError):
        with session_scope() as s:
            acc = get_active_account(s, 5000)
            for _ in range(2):
                s.add(PaperPosition(account_id=acc.id, symbol="X", strategy="t", status="OPEN", qty=1, initial_qty=1,
                                    entry_price=1, stop_loss=0.5, target=2, session_date=TODAY))
            s.flush()


def test_insufficient_cash_and_double_close(db):
    br = PaperBroker(RuntimeSettings())
    with session_scope() as s:
        acc = get_active_account(s, 5000)
        with pytest.raises(InsufficientCash):
            _buy(s, br, acc, qty=20)
        pos = _buy(s, br, acc, qty=1)
        br.sell(s, acc, pos, price=500, reason="MANUAL", detail="", now=NOW, today=TODAY)
        with pytest.raises(DuplicateOrder):
            br.sell(s, acc, pos, price=500, reason="MANUAL", detail="", now=NOW, today=TODAY)


def test_exit_rules(db):
    cfg = RuntimeSettings()
    br = PaperBroker(cfg)
    pos = PaperPosition(symbol="A", stop_loss=490, target=520, session_date=TODAY, qty=1)
    assert br.exit_decision(pos, 489, NOW, TODAY).reason == "STOP_LOSS"
    assert br.exit_decision(pos, 521, NOW, TODAY).reason == "TARGET"
    assert br.exit_decision(pos, 500, NOW, TODAY) is None
    assert br.exit_decision(pos, 500, NOW.replace(hour=15, minute=16), TODAY).reason == "SQUARE_OFF"
    old = PaperPosition(symbol="A", stop_loss=490, target=520, session_date=date(2026, 11, 3), qty=1)
    assert br.exit_decision(old, 500, NOW, TODAY).reason == "OVERNIGHT_RECOVERY"
    assert br.product_for(date(2026, 11, 3), TODAY) == "DELIVERY"


def test_reset_account_refuses_with_open_positions(db):
    br = PaperBroker(RuntimeSettings())
    with session_scope() as s:
        acc = get_active_account(s, 5000)
        _buy(s, br, acc, qty=1)
        with pytest.raises(ValueError):
            reset_account(s, 10000)


def test_drawdown_and_stats():
    assert max_drawdown([100, 120, 90, 130, 117]) == (30, 25.0)
    st = trade_stats([10, -5, 20, -5], [1, -0.5, 2, -0.5])
    assert st["win_rate_pct"] == 50.0 and st["profit_factor"] == 3.0 and st["avg_r_multiple"] == 0.5
    assert trade_stats([])["trades"] == 0
