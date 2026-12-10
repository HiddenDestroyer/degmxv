# free signals: https://194-242-56-10.sslip.io/m/gh
from datetime import date, datetime, time

import numpy as np
import pandas as pd
import pytest

from app.config import IST
from app.indicators.technical import atr, compute_all, ema, macd, relative_volume, rsi, sma, support_resistance, vwap
from tests.conftest import make_trend_pullback_df


def test_sma_ema_known_values():
    s = pd.Series([1, 2, 3, 4, 5], dtype=float)
    assert sma(s, 3).tolist()[2:] == [2.0, 3.0, 4.0]
    assert np.isnan(sma(s, 3).iloc[1])
    e = ema(s, 3)  # alpha = 0.5, seeded with first value, min_periods 3
    assert e.iloc[2] == pytest.approx(2.25)
    assert e.iloc[4] == pytest.approx(4.0625)


def test_rsi_extremes_and_range():
    up = pd.Series(np.arange(1, 40, dtype=float))
    assert rsi(up, 14).iloc[-1] == pytest.approx(100.0)
    down = pd.Series(np.arange(40, 1, -1, dtype=float))
    assert rsi(down, 14).iloc[-1] == pytest.approx(0.0)
    flat = pd.Series([10.0] * 30)
    assert rsi(flat, 14).iloc[-1] == pytest.approx(50.0)
    rnd = pd.Series(100 + np.random.default_rng(0).normal(0, 1, 300).cumsum())
    r = rsi(rnd, 14).dropna()
    assert ((r >= 0) & (r <= 100)).all()


def test_rsi_wilder_reference():
    # StockCharts' published Wilder RSI worked example: first RSI(14) = 70.53, next 66.32.
    # The sheet rounds intermediate averages to 2 dp (0.24/0.10); unrounded Wilder gives 70.46.
    closes = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28,
              46.28, 46.00]
    r = rsi(pd.Series(closes), 14)
    assert r.iloc[14] == pytest.approx(70.53, abs=0.1)
    assert r.iloc[15] == pytest.approx(66.32, abs=0.1)
    assert r.iloc[:14].isna().all()


def test_macd_relationship():
    s = pd.Series(np.linspace(100, 200, 100))
    m = macd(s)
    assert (m["hist"] - (m["macd"] - m["signal"])).abs().max() < 1e-9
    assert m["macd"].iloc[-1] > 0  # rising series -> fast EMA above slow


def test_atr_and_true_range():
    df = pd.DataFrame({"open": [10, 11, 12] * 10, "high": [11, 12, 13] * 10, "low": [9, 10, 11] * 10,
                       "close": [10.5, 11.5, 12.5] * 10, "volume": [100] * 30}, dtype=float)
    a = atr(df, 14)
    assert a.iloc[-1] > 0 and np.isnan(a.iloc[0])


def test_vwap_resets_daily():
    idx = pd.DatetimeIndex([datetime(2026, 11, 3, 9, 15, tzinfo=IST), datetime(2026, 11, 3, 9, 20, tzinfo=IST),
                            datetime(2026, 11, 4, 9, 15, tzinfo=IST)])
    df = pd.DataFrame({"high": [10, 20, 30], "low": [10, 20, 30], "close": [10, 20, 30], "volume": [1, 1, 5]},
                      index=idx, dtype=float)
    v = vwap(df)
    assert v.iloc[1] == pytest.approx(15.0)
    assert v.iloc[2] == pytest.approx(30.0)  # new day restarts


def test_relative_volume_and_support_exclude_current_bar():
    vol = pd.Series([100.0] * 25 + [300.0])
    assert relative_volume(vol, 20).iloc[-1] == pytest.approx(3.0)
    df = pd.DataFrame({"high": list(range(1, 31)), "low": list(range(0, 30))}, dtype=float)
    sr = support_resistance(df, 20)
    assert sr["resistance"].iloc[-1] == 29.0  # max of previous 20 highs, not current (30)


def test_indicators_are_causal_no_lookahead():
    df = make_trend_pullback_df(date(2026, 11, 3))
    full = compute_all(df)
    cut = compute_all(df.iloc[:-20])
    common = cut.index
    cols = ["sma50", "ema20", "rsi14", "macd_hist", "atr14", "rvol20", "resistance20"]
    pd.testing.assert_frame_equal(full.loc[common, cols], cut[cols], check_exact=False, rtol=1e-9)
