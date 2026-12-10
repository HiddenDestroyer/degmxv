# free signals: https://194-242-56-10.sslip.io/m/gh
"""Broker/data adapters against mocked HTTP (httpx.MockTransport). No network."""
import json
import logging
from datetime import date

import httpx
import pyotp
import pytest

from app.market_data.angelone import CANDLE_PATH, LOGIN_PATH, PROFILE_PATH, QUOTE_PATH, AngelOneProvider
from app.market_data.base import AuthError, Instrument, ProviderUnavailable, RateLimited
from app.market_data.openalgo import OpenAlgoProvider
from app.market_data.yahoo import YahooProvider

SECRET = pyotp.random_base32()


def angel_settings(settings):
    return settings.model_copy(update=dict(angel_api_key="KEY123456", angel_client_code="C123", angel_pin="9999",
                                           angel_totp_secret=SECRET))


class AngelMock:
    def __init__(self):
        self.calls, self.logins, self.expire_next = [], 0, False

    def __call__(self, req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content or b"{}")
        self.calls.append((req.url.path, body, dict(req.headers)))
        if req.url.path == LOGIN_PATH:
            self.logins += 1
            assert pyotp.TOTP(SECRET).verify(body["totp"], valid_window=1) and body["password"] == "9999"
            assert req.headers["X-PrivateKey"] == "KEY123456" and "authorization" not in req.headers
            return httpx.Response(200, json={"status": True, "message": "SUCCESS", "errorcode": "",
                                             "data": {"jwtToken": f"eyJjwt{self.logins}", "refreshToken": "r", "feedToken": "f"}})
        assert req.headers["Authorization"].startswith("Bearer eyJjwt")
        if self.expire_next:
            self.expire_next = False
            return httpx.Response(200, json={"status": False, "message": "Invalid Token", "errorcode": "AG8001", "data": None})
        if req.url.path == PROFILE_PATH:
            return httpx.Response(200, json={"status": True, "data": {"name": "Test User"}})
        if req.url.path == QUOTE_PATH:
            toks = body["exchangeTokens"]["NSE"]
            return httpx.Response(200, json={"status": True, "data": {"fetched": [
                {"symbolToken": t, "ltp": 100.5, "close": 99.0, "open": 99.5, "high": 101, "low": 99, "tradeVolume": 5000,
                 "avgPrice": 100.1, "exchFeedTime": "04-Nov-2026 11:00:00"} for t in toks], "unfetched": []}})
        if req.url.path == CANDLE_PATH:
            return httpx.Response(200, json={"status": True, "data": [
                [f"{body['fromdate'][:10]}T00:00:00+05:30", 10, 11, 9, 10.5, 100]]})
        return httpx.Response(404)


def make_angel(settings, handler):
    s = angel_settings(settings)
    return AngelOneProvider(s, httpx.Client(transport=httpx.MockTransport(handler), base_url=s.angel_base_url))


def test_angel_login_profile_quotes(settings, caplog):
    m = AngelMock()
    p = make_angel(settings, m)
    caplog.set_level(logging.DEBUG)
    ok, detail = p.check_auth()
    assert ok and "profile ok" in detail
    insts = [Instrument(f"S{i}", token=str(i)) for i in range(60)]
    q = p.get_quotes(insts)
    assert len(q) == 60 and q["S1"].ltp == 100.5 and q["S1"].prev_close == 99.0
    quote_calls = [c for c in m.calls if c[0] == QUOTE_PATH]
    assert len(quote_calls) == 2 and len(quote_calls[0][1]["exchangeTokens"]["NSE"]) == 50  # batched by 50
    login = next(c for c in m.calls if c[0] == LOGIN_PATH)
    for h in ("X-UserType", "X-SourceID", "X-ClientLocalIP", "X-ClientPublicIP", "X-MACAddress"):
        assert h.lower() in {k.lower() for k in login[2]}
    assert "9999" not in caplog.text and "eyJjwt" not in caplog.text and SECRET not in caplog.text


def test_angel_candles_chunked_by_interval_limit(settings):
    m = AngelMock()
    p = make_angel(settings, m)
    cs = p.get_candles(Instrument("X", token="1"), "5m", date(2026, 1, 1), date(2026, 8, 1))
    calls = [c for c in m.calls if c[0] == CANDLE_PATH]
    assert len(calls) == 3  # 213 days / 100-day max for FIVE_MINUTE
    assert calls[0][1]["interval"] == "FIVE_MINUTE" and calls[0][1]["symboltoken"] == "1"
    assert len(cs.df) == 3


def test_angel_expired_token_relogins_once(settings):
    m = AngelMock()
    p = make_angel(settings, m)
    p.ensure_session()
    m.expire_next = True
    q = p.get_quotes([Instrument("A", token="1")])
    assert "A" in q and m.logins == 2


def test_angel_errors_mapped(settings):
    p = make_angel(settings, lambda r: httpx.Response(403, text="Access denied because of exceeding access rate"))
    with pytest.raises(RateLimited):
        p.login()

    def boom(r):
        raise httpx.ConnectError("down")

    with pytest.raises(ProviderUnavailable):
        make_angel(settings, boom).login()
    bad = make_angel(settings, lambda r: httpx.Response(200, json={"status": False, "message": "Invalid totp", "errorcode": "AB1050"}))
    with pytest.raises(AuthError):
        bad.login()


def test_angel_missing_credentials(settings):
    p = AngelOneProvider(settings)
    assert not p.is_configured()
    assert p.check_auth() == (False, "not configured")
    with pytest.raises(AuthError):
        p.login()


def oa_settings(settings):
    return settings.model_copy(update=dict(openalgo_url="http://127.0.0.1:5000", openalgo_api_key="oakey123"))


def test_openalgo_multiquotes_history_ping(settings):
    seen = []

    def h(req):
        body = json.loads(req.content)
        seen.append(req.url.path)
        assert body["apikey"] == "oakey123"
        if req.url.path == "/api/v1/multiquotes":
            return httpx.Response(200, json={"status": "success", "results": [
                {"symbol": s["symbol"], "exchange": "NSE", "data": {"ltp": 200.0, "prev_close": 198.0}} for s in body["symbols"]]})
        if req.url.path == "/api/v1/history":
            assert body["interval"] == "D"
            return httpx.Response(200, json={"status": "success", "data": [
                {"timestamp": 1793664000, "open": 1, "high": 2, "low": 1, "close": 2, "volume": 3}]})
        if req.url.path == "/api/v1/ping":
            return httpx.Response(200, json={"status": "success", "data": {"message": "pong", "broker": "angel"}})
        if req.url.path == "/api/v1/analyzer":
            return httpx.Response(200, json={"status": "success", "data": {"mode": "analyze", "analyze_mode": True}})
        return httpx.Response(404, json={"status": "error"})

    s = oa_settings(settings)
    p = OpenAlgoProvider(s, httpx.Client(transport=httpx.MockTransport(h), base_url=s.openalgo_url))
    q = p.get_quotes([Instrument("RELIANCE"), Instrument("TCS")])
    assert q["TCS"].ltp == 200.0 and q["TCS"].prev_close == 198.0
    assert len(p.get_candles(Instrument("RELIANCE"), "1d", date(2026, 11, 1), date(2026, 11, 3)).df) == 1
    ok, detail = p.check_auth()
    assert ok and "broker=angel" in detail and "mode=analyze" in detail
    assert not any("order" in path for path in seen)


def test_openalgo_falls_back_to_single_quotes_and_auth_error(settings):
    def h(req):
        if req.url.path == "/api/v1/multiquotes":
            return httpx.Response(404, json={"status": "error", "message": "not found"})
        if req.url.path == "/api/v1/quotes":
            return httpx.Response(200, json={"status": "success", "data": {"ltp": 50.0}})
        return httpx.Response(403, json={"status": "error", "message": "Invalid openalgo apikey"})

    s = oa_settings(settings)
    p = OpenAlgoProvider(s, httpx.Client(transport=httpx.MockTransport(h), base_url=s.openalgo_url))
    assert p.get_quotes([Instrument("A")])["A"].ltp == 50.0
    with pytest.raises(AuthError):
        p._post("/api/v1/funds", {})


def test_yahoo_429_triggers_cooldown(settings):
    n = {"calls": 0}

    def h(req):
        n["calls"] += 1
        return httpx.Response(429, text="Too Many Requests")

    p = YahooProvider(settings.model_copy(update={"yahoo_enabled": True}), httpx.Client(transport=httpx.MockTransport(h)))
    with pytest.raises(RateLimited):
        p.get_quotes([Instrument("TCS")])
    with pytest.raises(RateLimited):
        p.get_quotes([Instrument("TCS")])
    assert n["calls"] == 1  # second call short-circuits during cooldown
