# free signals: https://194-242-56-10.sslip.io/m/gh
from datetime import date, timedelta

import pytest

from app.backtesting.engine import load_dataset, run_backtest, save_dataset
from app.config import RuntimeSettings
from app.market_data.fixture import synthetic_daily


def _universe(end=date(2026, 10, 30)):
    return {s: synthetic_daily(s, end, days=500, seed=11, drift=0.0008) for s in ["AAA", "BBB", "CCC", "DDD", "EEE"]}


def test_backtest_runs_with_costs_and_metrics():
    cfg = RuntimeSettings()
    res = run_backtest("breakout_20d", _universe(), cfg, date(2025, 6, 1), date(2026, 10, 30))
    m = res.metrics
    for k in ("total_return_pct", "max_drawdown_pct", "win_rate_pct", "profit_factor", "avg_trade_return_pct",
              "trades", "total_costs", "benchmark", "in_sample", "out_of_sample", "disclaimer", "cagr_pct"):
        assert k in m
    assert m["trades"] > 0 and m["total_costs"] > 0
    for t in res.trades:
        assert t["fees"] > 0 and t["qty"] >= 1 and t["exit_reason"] in ("STOP", "TARGET", "CLOSE")
        # one trade per day max (max_open_positions=1, intraday)
    days = [t["date"] for t in res.trades]
    assert len(days) == len(set(days))
    assert m["final_equity"] == pytest.approx(cfg.starting_capital + sum(t["net_pnl"] for t in res.trades),
                                       abs=0.01 * len(res.trades))  # per-trade rounding to paise


def test_no_lookahead_future_bars_do_not_change_results():
    cfg = RuntimeSettings()
    u = _universe()
    end = date(2026, 6, 30)
    base = run_backtest("trend_pullback", u, cfg, date(2025, 6, 1), end)
    mutated = {}
    for s, df in u.items():
        df = df.copy()
        future = df.index.date > end
        df.loc[future, ["open", "high", "low", "close"]] *= 3.0  # wildly different future
        mutated[s] = df
    again = run_backtest("trend_pullback", mutated, cfg, date(2025, 6, 1), end)
    assert base.trades == again.trades and base.metrics["final_equity"] == again.metrics["final_equity"]


def test_stop_assumed_first_when_both_hit_same_bar():
    cfg = RuntimeSettings()
    res = run_backtest("breakout_20d", _universe(), cfg, date(2025, 6, 1), date(2026, 10, 30))
    for t in res.trades:
        if t["exit_reason"] == "TARGET":
            assert t["exit"] <= t["target"]  # never better than target
        if t["exit_reason"] == "STOP":
            assert t["exit"] <= t["stop"]  # slippage makes stop exits slightly worse


def test_dataset_saved_reproducibly(tmp_path):
    u = _universe()
    p1, h1 = save_dataset(u, tmp_path, "x")
    p2, h2 = save_dataset(u, tmp_path, "x")
    assert h1 == h2 and p1 == p2
    loaded = load_dataset(p1)
    cfg = RuntimeSettings()
    a = run_backtest("breakout_20d", u, cfg, date(2025, 6, 1), date(2026, 10, 30))
    b = run_backtest("breakout_20d", loaded, cfg, date(2025, 6, 1), date(2026, 10, 30))
    assert a.metrics["trades"] == b.metrics["trades"]
    assert a.metrics["final_equity"] == pytest.approx(b.metrics["final_equity"], abs=0.05)


def test_invalid_inputs():
    with pytest.raises(ValueError):
        run_backtest("nope", _universe(), RuntimeSettings(), date(2025, 1, 1), date(2025, 6, 1))
    with pytest.raises(ValueError):
        run_backtest("breakout_20d", _universe(), RuntimeSettings(), date(2025, 6, 1), date(2025, 1, 1))


def test_simulate_day_ohlc_path_cases():
    from app.backtesting.engine import simulate_day

    # up bar O->L->H->C: the low happens BEFORE the trigger, so no stop-out after entry
    assert simulate_day(100, 106, 97, 105, trigger=101, stop=98, target=110) == (101, "CLOSE", 105)
    # same bar under the pessimistic model is a stop-out
    assert simulate_day(100, 106, 97, 105, 101, 98, 110, "stop_first") == (101, "STOP", 98)
    # down bar O->H->L->C: entry on the way up, then the low hits the stop
    assert simulate_day(100, 102, 96, 97, 101, 98, 110) == (101, "STOP", 98)
    # up-leg reaches the target after entry
    assert simulate_day(100, 112, 99, 111, 101, 98, 110) == (101, "TARGET", 110)
    # gap open above trigger: entry at the open
    assert simulate_day(102, 103, 97, 98, 101, 98, 110) == (102, "STOP", 98)
    # trigger never reached
    assert simulate_day(100, 100.5, 99, 100, 101, 98, 110) is None
    with pytest.raises(ValueError):
        simulate_day(1, 1, 1, 1, 1, 0.5, 2, "magic")


def test_fill_models_differ_and_ohlc_is_less_pessimistic():
    cfg = RuntimeSettings()
    a = run_backtest("breakout_20d", _universe(), cfg, date(2025, 6, 1), date(2026, 10, 30), fill_model="ohlc_path")
    b = run_backtest("breakout_20d", _universe(), cfg, date(2025, 6, 1), date(2026, 10, 30), fill_model="stop_first")
    assert a.metrics["fill_model"] == "ohlc_path" and b.metrics["fill_model"] == "stop_first"
    assert a.metrics["exits"]["STOP"] <= b.metrics["exits"]["STOP"]
