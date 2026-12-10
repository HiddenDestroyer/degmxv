# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
from datetime import date, datetime, timedelta

import pandas as pd

from app.config import IST, RuntimeSettings
from app.indicators.technical import compute_all
from app.market_data.base import CandleSet, DataKind, Freshness, Quote
from app.risk.manager import PortfolioState, RiskManager
from app.signals.engine import SignalEngine
from app.signals.labels import DEFINITIONS, SignalLabel
from app.signals.scoring import WEIGHTS, quality_score
from app.signals.strategies import TrendPullback
from tests.conftest import make_trend_pullback_df

NOW = datetime(2026, 11, 4, 11, 30, tzinfo=IST)


def _state():
    return PortfolioState(equity=5000, cash=5000, open_symbols=set(), day_realized_net=0, day_unrealized=0)


def _quote(ltp, age=10):
    return Quote("ABC", ltp, NOW - timedelta(seconds=age), "fixture", DataKind.SIMULATED, prev_close=ltp * 0.99,
                 vwap=ltp * 0.995)


def _engine():
    cfg = RuntimeSettings()
    return SignalEngine(cfg, RiskManager(cfg)), cfg


def test_labels_have_definitions():
    assert set(DEFINITIONS) == {l.value for l in SignalLabel}


def test_score_excludes_missing_inputs_and_is_bounded():
    ind = compute_all(make_trend_pullback_df(date(2026, 11, 3)))
    without = quality_score(ind)
    assert without.available == sum(WEIGHTS.values()) - WEIGHTS["above_vwap"] - WEIGHTS["market_regime"]
    with_all = quality_score(ind, ltp=1000, vwap=900, market_regime_up=True)
    assert with_all.available == sum(WEIGHTS.values())
    assert 0 <= without.value <= 100 and 0 <= with_all.value <= 100
    assert with_all.components["market_regime"]["earned"] == WEIGHTS["market_regime"]


def test_setup_uses_only_completed_bars():
    df = make_trend_pullback_df(date(2026, 11, 3))
    st = TrendPullback(RuntimeSettings()).setup(compute_all(df))
    assert st.valid
    assert st.trigger > df["high"].iloc[-1] and st.stop < st.trigger < st.target


def test_buy_candidate_when_triggered_fresh_and_approved():
    eng, _ = _engine()
    df = make_trend_pullback_df(date(2026, 11, 3))
    trig = TrendPullback(RuntimeSettings()).setup(compute_all(df)).trigger
    r = eng.evaluate("ABC", CandleSet("ABC", "1d", df, "fixture"), _quote(trig + 0.5), Freshness.FRESH, NOW, True,
                     _state(), regime_up=True)
    assert r.label == SignalLabel.BUY_CANDIDATE, r.risk_notes
    assert r.suggested_qty >= 1 and r.est_costs > 0 and r.reward_risk >= 1.5
    assert r.bullish and r.invalidation and r.entry_trigger and r.score >= 60
    assert r.price_ts is not None and r.data_source == "fixture"


def test_watch_when_trigger_not_hit_and_when_market_closed():
    eng, _ = _engine()
    df = make_trend_pullback_df(date(2026, 11, 3))
    trig = TrendPullback(RuntimeSettings()).setup(compute_all(df)).trigger
    r = eng.evaluate("ABC", CandleSet("ABC", "1d", df, "f"), _quote(trig - 5), Freshness.FRESH, NOW, True, _state(), True)
    assert r.label == SignalLabel.WATCH and any("not yet crossed" in n for n in r.risk_notes)
    r2 = eng.evaluate("ABC", CandleSet("ABC", "1d", df, "f"), _quote(trig + 0.5), Freshness.MARKET_CLOSED, NOW, False,
                      _state(), True)
    assert r2.label == SignalLabel.WATCH and r2.suggested_qty is None


def test_no_chasing_far_above_trigger():
    eng, _ = _engine()
    df = make_trend_pullback_df(date(2026, 11, 3))
    trig = TrendPullback(RuntimeSettings()).setup(compute_all(df)).trigger
    r = eng.evaluate("ABC", CandleSet("ABC", "1d", df, "f"), _quote(trig * 1.03), Freshness.FRESH, NOW, True, _state(), True)
    assert r.label == SignalLabel.WATCH and any("not chasing" in n for n in r.risk_notes)


def test_data_unavailable_cases():
    eng, _ = _engine()
    df = make_trend_pullback_df(date(2026, 11, 3))
    short = eng.evaluate("ABC", CandleSet("ABC", "1d", df.tail(30), "f"), _quote(900), Freshness.FRESH, NOW, True, _state())
    assert short.label == SignalLabel.DATA_UNAVAILABLE
    stale = eng.evaluate("ABC", CandleSet("ABC", "1d", df, "f"), _quote(900, age=900), Freshness.STALE, NOW, True, _state())
    assert stale.label == SignalLabel.DATA_UNAVAILABLE and "stale" in stale.risk_notes[0]
    noq = eng.evaluate("ABC", CandleSet("ABC", "1d", df, "f"), None, Freshness.UNAVAILABLE, NOW, True, _state())
    assert noq.label == SignalLabel.DATA_UNAVAILABLE


def test_penny_stock_is_no_trade():
    eng, _ = _engine()
    df = make_trend_pullback_df(date(2026, 11, 3), base=8.0)
    r = eng.evaluate("ABC", CandleSet("ABC", "1d", df, "f"), _quote(float(df.close.iloc[-1])), Freshness.FRESH, NOW, True, _state())
    assert r.label == SignalLabel.NO_TRADE and "penny" in r.risk_notes[0]


def test_downtrend_is_no_trade():
    eng, _ = _engine()
    df = make_trend_pullback_df(date(2026, 11, 3))
    inv = df.iloc[::-1].copy()
    inv.index = df.index  # reversed prices -> downtrend
    r = eng.evaluate("ABC", CandleSet("ABC", "1d", inv, "f"), _quote(float(inv.close.iloc[-1])), Freshness.FRESH, NOW,
                     True, _state(), regime_up=False)
    assert r.indicators["trend"] == "DOWN"
    assert r.label == SignalLabel.NO_TRADE  # near-miss setups in a downtrend are not even WATCH
