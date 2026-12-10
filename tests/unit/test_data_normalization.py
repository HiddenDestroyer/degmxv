# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from app.config import IST
from app.market_data.angelone import AngelOneProvider
from app.market_data.base import Instrument, InvalidData, validate_candles
from app.market_data.openalgo import OpenAlgoProvider
from app.market_data.yahoo import YahooProvider


def test_validate_drops_invalid_rows_never_repairs():
    idx = pd.date_range("2026-10-01", periods=6, freq="D", tz=IST)
    df = pd.DataFrame({
        "open": [10, 10, 10, np.nan, 10, 10], "high": [11, 9, 11, 11, 11, 11],  # row1 high < open
        "low": [9, 9, -1, 9, 9, 9], "close": [10.5, 9.5, 10, 10, 10, 10], "volume": [1, 1, 1, 1, -5, 1]}, index=idx)
    clean, warns = validate_candles(df, "X")
    assert len(clean) == 2 and "dropped 4 invalid candle(s)" in warns[0]


def test_validate_missing_columns_raises():
    with pytest.raises(InvalidData):
        validate_candles(pd.DataFrame({"open": [1]}), "X")


def test_validate_dedupes_and_sorts():
    idx = pd.DatetimeIndex([datetime(2026, 10, 2, tzinfo=IST), datetime(2026, 10, 1, tzinfo=IST),
                            datetime(2026, 10, 2, tzinfo=IST)])
    df = pd.DataFrame({"open": [1, 1, 2], "high": [1, 1, 2], "low": [1, 1, 2], "close": [1, 1, 2], "volume": [0, 0, 0]},
                      index=idx, dtype=float)
    clean, _ = validate_candles(df)
    assert list(clean.index) == sorted(set(idx)) and clean.iloc[-1]["close"] == 2


def test_angel_candle_rows_parsed_to_ist():
    rows = [["2026-11-03T00:00:00+05:30", 100, 105, 99, 104, 1000], ["2026-11-02T00:00:00+05:30", 98, 101, 97, 100, 900]]
    df, warns = AngelOneProvider.parse_candles(rows, "X")
    assert df.index[0].tzinfo is not None and df.index[0].date().isoformat() == "2026-11-02"
    assert df["close"].tolist() == [100, 104] and not warns
    daily, _ = AngelOneProvider.parse_candles(rows, "X", "1d")
    assert [(t.hour, t.minute) for t in daily.index] == [(9, 15), (9, 15)]  # same key as other providers


def test_angel_quote_parse_uses_exchange_timestamp(settings):
    p = AngelOneProvider(settings)
    q = p.parse_quote(Instrument("SBIN", token="3045"), {
        "ltp": 571.8, "open": 568.75, "high": 572, "low": 567.05, "close": 566.5, "tradeVolume": 12345,
        "avgPrice": 570.1, "exchFeedTime": "04-Nov-2026 11:02:03"})
    assert q.quote_ts == datetime(2026, 11, 4, 11, 2, 3, tzinfo=IST)
    assert q.prev_close == 566.5 and q.vwap == 570.1 and q.data_kind.value == "LIVE"
    assert p.parse_quote(Instrument("SBIN"), {"ltp": 0}) is None


def test_openalgo_candles_epoch_and_iso():
    epoch = [{"timestamp": 1793664000, "open": 1, "high": 2, "low": 1, "close": 2, "volume": 5}]  # 2026-11-03 00:00 UTC
    df = OpenAlgoProvider.parse_candles(epoch, "X", "1d")
    assert df.index[0].date().isoformat() == "2026-11-03" and df.index[0].hour == 9
    iso = [{"timestamp": "2026-11-03T09:15:00+05:30", "open": 1, "high": 2, "low": 1, "close": 2, "volume": 5}]
    assert OpenAlgoProvider.parse_candles(iso, "X", "1d").index[0].date().isoformat() == "2026-11-03"


def test_yahoo_payload_parse_prev_close_from_prior_session(settings):
    # 2026-11-03 15:25 IST and 2026-11-04 09:15 / 09:20 IST
    t_prev, t1, t2 = 1793699700, 1793767500, 1793767800
    res = {"meta": {"regularMarketPrice": 101.0, "regularMarketTime": t2, "previousClose": 80.0},  # stale meta
           "timestamp": [t_prev, t1, t2],
           "indicators": {"quote": [{"open": [99, 100, 101], "high": [99, 101, 102], "low": [98, 99, 100],
                                     "close": [99.5, 100, 101], "volume": [5, 10, 30]}]}}
    q = YahooProvider(settings).parse_quote(Instrument("TCS"), res)
    assert q.data_kind.value == "DELAYED" and q.ltp == 101.0
    assert q.prev_close == 99.5  # derived from the prior session, not the stale meta value
    assert q.open == 100 and q.high == 102 and q.low == 99
    assert q.vwap == pytest.approx((((101 + 99 + 100) / 3) * 10 + ((102 + 100 + 101) / 3) * 30) / 40)


def test_angel_ws_disables_protocol_keepalive_pings():
    # Angel's stream does not answer WebSocket protocol pings; the library keepalive
    # dropped the connection every ~40 s on 2026-11-05. Text "ping" is the heartbeat.
    import inspect
    from app.market_data import angel_ws

    src = inspect.getsource(angel_ws.AngelWebSocketStream._run)
    assert "ping_interval=None" in src and 'ws.send("ping")' in src
