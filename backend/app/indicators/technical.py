# free signals: https://194-242-56-10.sslip.io/m/gh
"""Technical indicators computed locally from OHLCV candles.

All functions are pure and causal: the value at bar t uses only bars <= t,
so they are safe for backtesting without look-ahead.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def wilder(s: pd.Series, n: int) -> pd.Series:
    """Wilder smoothing: seeded with the SMA of the first n valid values, then
    avg_t = (avg_{t-1} * (n - 1) + x_t) / n."""
    vals = s.to_numpy(dtype=float)
    out = np.full(len(vals), np.nan)
    valid = np.flatnonzero(~np.isnan(vals))
    if len(valid) < n:
        return pd.Series(out, index=s.index)
    start = valid[n - 1]
    out[start] = vals[valid[:n]].mean()
    for i in range(start + 1, len(vals)):
        x = vals[i]
        out[i] = out[i - 1] if np.isnan(x) else (out[i - 1] * (n - 1) + x) / n
    return pd.Series(out, index=s.index)


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """Wilder's RSI (SMA-seeded, matches the published reference values)."""
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = wilder(gain, n)
    avg_loss = wilder(loss, n)
    rs = avg_gain / avg_loss
    out = 100 - 100 / (1 + rs)
    out = out.where(avg_loss != 0, 100.0)
    out = out.where(~((avg_gain == 0) & (avg_loss == 0)), 50.0)
    return out.where(avg_gain.notna())


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    line = ema(close, fast) - ema(close, slow)
    sig = line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return pd.DataFrame({"macd": line, "signal": sig, "hist": line - sig})


def true_range(df: pd.DataFrame) -> pd.Series:
    prev_close = df["close"].shift(1)
    return pd.concat(
        [df["high"] - df["low"], (df["high"] - prev_close).abs(), (df["low"] - prev_close).abs()], axis=1
    ).max(axis=1)


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    """Wilder's ATR (first TR uses high-low, as there is no previous close)."""
    return wilder(true_range(df), n)


def vwap(df: pd.DataFrame) -> pd.Series:
    """Session VWAP for intraday candles (resets each calendar day)."""
    tp = (df["high"] + df["low"] + df["close"]) / 3
    day = df.index.date
    pv = (tp * df["volume"]).groupby(day).cumsum()
    vol = df["volume"].groupby(day).cumsum()
    return pv / vol.replace(0, np.nan)


def relative_volume(volume: pd.Series, n: int = 20) -> pd.Series:
    """Today's volume relative to the mean of the previous n bars."""
    return volume / volume.shift(1).rolling(n, min_periods=n).mean()


def support_resistance(df: pd.DataFrame, n: int = 20) -> pd.DataFrame:
    """Rolling n-bar low/high of *previous* bars (excludes the current bar)."""
    return pd.DataFrame({
        "support": df["low"].shift(1).rolling(n, min_periods=n).min(),
        "resistance": df["high"].shift(1).rolling(n, min_periods=n).max(),
    })


def compute_all(df: pd.DataFrame) -> pd.DataFrame:
    """Full indicator frame for daily candles."""
    out = df.copy()
    c = out["close"]
    out["sma20"], out["sma50"], out["sma200"] = sma(c, 20), sma(c, 50), sma(c, 200)
    out["ema20"], out["ema50"] = ema(c, 20), ema(c, 50)
    out["rsi14"] = rsi(c, 14)
    m = macd(c)
    out["macd"], out["macd_signal"], out["macd_hist"] = m["macd"], m["signal"], m["hist"]
    out["atr14"] = atr(out, 14)
    out["atr_pct"] = out["atr14"] / c * 100
    out["rvol20"] = relative_volume(out["volume"], 20)
    sr = support_resistance(out, 20)
    out["support20"], out["resistance20"] = sr["support"], sr["resistance"]
    out["traded_value"] = c * out["volume"]
    out["avg_traded_value20"] = out["traded_value"].rolling(20, min_periods=20).mean()
    out["avg_volume20"] = out["volume"].rolling(20, min_periods=20).mean()
    out["ret_1d_pct"] = c.pct_change() * 100
    out["ret_20d_pct"] = c.pct_change(20) * 100
    out["sma50_slope"] = out["sma50"] - out["sma50"].shift(5)
    return out


MIN_BARS = 60  # below this, signals are DATA UNAVAILABLE
