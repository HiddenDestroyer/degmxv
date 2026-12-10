import logging
from datetime import date, datetime

import pytest
from pydantic import ValidationError

from app.config import IST, RuntimeSettings, Settings
from app.market_data.calendar import SessionPhase, TradingCalendar
from app.utils.logging_setup import RedactingFilter


def test_live_trading_mode_rejected():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, trading_mode="live")


def test_runtime_validation():
    with pytest.raises(ValidationError):
        RuntimeSettings(risk_per_trade_pct=5)
    with pytest.raises(ValidationError):
        RuntimeSettings(watchlist=["GOOD", "bad symbol!"])
    with pytest.raises(ValidationError):
        RuntimeSettings(square_off_time="16:00")
    with pytest.raises(ValidationError):
        RuntimeSettings(strategies=["martingale"])
    with pytest.raises(ValidationError):
        RuntimeSettings(watch_score_threshold=80, buy_score_threshold=60)
    assert RuntimeSettings(watchlist=["sbin", "SBIN", " tcs "]).watchlist == ["SBIN", "TCS"]


def test_redaction_of_secrets_and_tokens():
    f = RedactingFilter(["my-api-key-123"])
    rec = logging.LogRecord("x", logging.INFO, "", 0,
                            'login key=my-api-key-123 "password": "1234" Authorization: Bearer abcdefghijklmnopqrstu '
                            'jwt eyJhbGciOiJIUzUxMiJ9.eyJzdWIiOiJ0ZXN0In0.signature', (), None)
    f.filter(rec)
    msg = rec.getMessage()
    assert "my-api-key-123" not in msg and "1234" not in msg and "abcdefghijklmnop" not in msg
    assert "eyJhbGciOiJIUzUxMiJ9" not in msg


def test_secret_values_listed():
    s = Settings(_env_file=None, angel_api_key="abcd1234", telegram_bot_token="123:xyz")
    assert "abcd1234" in s.secret_values() and "123:xyz" in s.secret_values()


def test_calendar_phases_and_holidays():
    cal = TradingCalendar()
    assert not cal.is_trading_day(date(2026, 11, 10))  # Diwali Balipratipada
    assert not cal.is_trading_day(date(2026, 11, 7))  # Saturday
    assert cal.is_trading_day(date(2026, 11, 4))
    st = cal.status(datetime(2026, 11, 4, 11, 0, tzinfo=IST))
    assert st.phase == SessionPhase.OPEN and st.is_open
    assert cal.status(datetime(2026, 11, 4, 16, 0, tzinfo=IST)).phase == SessionPhase.POST_MARKET
    assert cal.status(datetime(2026, 11, 10, 11, 0, tzinfo=IST)).phase == SessionPhase.CLOSED_HOLIDAY
    assert cal.status(datetime(2026, 11, 4, 9, 5, tzinfo=IST)).phase == SessionPhase.PRE_OPEN
    assert cal.last_completed_session(datetime(2026, 11, 4, 11, 0, tzinfo=IST)) == date(2026, 11, 3)
    assert cal.last_completed_session(datetime(2026, 11, 4, 15, 31, tzinfo=IST)) == date(2026, 11, 4)
    assert cal.previous_trading_day(date(2026, 11, 11)) == date(2026, 11, 9)
    assert cal.status(datetime(2026, 11, 6, 16, 0, tzinfo=IST)).next_open.date() == date(2026, 11, 9)
    assert "No NSE holiday list" in cal.note(date(2027, 1, 4))
