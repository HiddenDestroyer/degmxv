# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""SQLAlchemy ORM models. Schema changes go through Alembic migrations
(backend/migrations). All timestamps are stored as UTC."""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.utils.timeutils import now_utc


class UTCDateTime(TypeDecorator):
    """Stores aware datetimes as naive UTC and returns aware UTC datetimes."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime passed to UTCDateTime")
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        return value.replace(tzinfo=timezone.utc) if value is not None else None


class Base(DeclarativeBase):
    type_annotation_map = {datetime: UTCDateTime, dict[str, Any]: JSON, list[Any]: JSON}


class Stock(Base):
    __tablename__ = "stocks"
    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32))
    exchange: Mapped[str] = mapped_column(String(8), default="NSE")
    name: Mapped[str] = mapped_column(String(128), default="")
    broker_token: Mapped[str | None] = mapped_column(String(32))
    trading_symbol: Mapped[str | None] = mapped_column(String(64))
    tick_size: Mapped[float] = mapped_column(Float, default=0.05)
    lot_size: Mapped[int] = mapped_column(Integer, default=1)
    is_index: Mapped[bool] = mapped_column(Boolean, default=False)
    sector: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(default=now_utc)
    __table_args__ = (UniqueConstraint("symbol", "exchange", name="uq_stock_symbol_exchange"),)


class Watchlist(Base):
    __tablename__ = "watchlists"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    kind: Mapped[str] = mapped_column(String(16), default="user")  # user | next_session
    symbols: Mapped[list[Any]] = mapped_column(default=list)
    notes: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(default=now_utc)


class MarketCandle(Base):
    __tablename__ = "market_candles"
    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32))
    exchange: Mapped[str] = mapped_column(String(8), default="NSE")
    interval: Mapped[str] = mapped_column(String(8))  # 1d, 5m ...
    ts: Mapped[datetime] = mapped_column()  # candle open time
    open: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    close: Mapped[float] = mapped_column(Float)
    volume: Mapped[float] = mapped_column(Float, default=0)
    source: Mapped[str] = mapped_column(String(16))
    fetched_at: Mapped[datetime] = mapped_column(default=now_utc)
    __table_args__ = (
        UniqueConstraint("symbol", "exchange", "interval", "ts", name="uq_candle"),
        Index("ix_candle_lookup", "symbol", "interval", "ts"),
    )


class MarketSnapshot(Base):
    """A quote as received from a provider (LTP / OHLC / volume)."""

    __tablename__ = "market_snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32))
    exchange: Mapped[str] = mapped_column(String(8), default="NSE")
    ltp: Mapped[float] = mapped_column(Float)
    open: Mapped[float | None] = mapped_column(Float)
    high: Mapped[float | None] = mapped_column(Float)
    low: Mapped[float | None] = mapped_column(Float)
    prev_close: Mapped[float | None] = mapped_column(Float)
    volume: Mapped[float | None] = mapped_column(Float)
    vwap: Mapped[float | None] = mapped_column(Float)
    quote_ts: Mapped[datetime] = mapped_column()
    received_at: Mapped[datetime] = mapped_column(default=now_utc)
    source: Mapped[str] = mapped_column(String(16))
    data_kind: Mapped[str] = mapped_column(String(12))  # LIVE | DELAYED | HISTORICAL | SIMULATED
    __table_args__ = (Index("ix_snapshot_symbol_ts", "symbol", "quote_ts"),)


class IndicatorSnapshot(Base):
    __tablename__ = "indicators"
    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32))
    as_of: Mapped[datetime] = mapped_column()
    values: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(default=now_utc)
    __table_args__ = (Index("ix_indicator_symbol", "symbol", "as_of"),)


class NewsRecord(Base):
    __tablename__ = "news_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(String(1024))
    published_at: Mapped[datetime | None] = mapped_column()
    fetched_at: Mapped[datetime] = mapped_column(default=now_utc)
    symbols: Mapped[list[Any]] = mapped_column(default=list)
    category: Mapped[str] = mapped_column(String(32), default="market")
    __table_args__ = (UniqueConstraint("url", name="uq_news_url"),)


class ResearchReport(Base):
    __tablename__ = "research_reports"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))  # morning | evening | daily | stock
    session_date: Mapped[date] = mapped_column(Date)
    title: Mapped[str] = mapped_column(String(256))
    body_md: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(default=now_utc)
    __table_args__ = (Index("ix_report_kind_date", "kind", "session_date"),)


class Signal(Base):
    __tablename__ = "signals"
    id: Mapped[int] = mapped_column(primary_key=True)
    session_date: Mapped[date] = mapped_column(Date)
    generated_at: Mapped[datetime] = mapped_column(default=now_utc)
    symbol: Mapped[str] = mapped_column(String(32))
    company_name: Mapped[str] = mapped_column(String(128), default="")
    exchange: Mapped[str] = mapped_column(String(8), default="NSE")
    label: Mapped[str] = mapped_column(String(20))
    strategy: Mapped[str | None] = mapped_column(String(32))
    reference_price: Mapped[float | None] = mapped_column(Float)
    price_ts: Mapped[datetime | None] = mapped_column()
    data_source: Mapped[str | None] = mapped_column(String(16))
    data_freshness: Mapped[str] = mapped_column(String(16))
    entry_trigger: Mapped[str | None] = mapped_column(Text)
    entry_price: Mapped[float | None] = mapped_column(Float)
    stop_loss: Mapped[float | None] = mapped_column(Float)
    target: Mapped[float | None] = mapped_column(Float)
    reward_risk: Mapped[float | None] = mapped_column(Float)
    suggested_qty: Mapped[int | None] = mapped_column(Integer)
    est_costs: Mapped[float | None] = mapped_column(Float)
    score: Mapped[float | None] = mapped_column(Float)
    score_breakdown: Mapped[dict[str, Any]] = mapped_column(default=dict)
    bullish: Mapped[list[Any]] = mapped_column(default=list)
    bearish: Mapped[list[Any]] = mapped_column(default=list)
    invalidation: Mapped[list[Any]] = mapped_column(default=list)
    risk_notes: Mapped[list[Any]] = mapped_column(default=list)
    indicators: Mapped[dict[str, Any]] = mapped_column(default=dict)
    run_id: Mapped[str | None] = mapped_column(String(64))
    __table_args__ = (Index("ix_signal_date_label", "session_date", "label"), Index("ix_signal_symbol", "symbol"))


class PaperAccount(Base):
    __tablename__ = "paper_accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    starting_capital: Mapped[float] = mapped_column(Float)
    cash: Mapped[float] = mapped_column(Float)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(default=now_utc)


class PaperOrder(Base):
    """Simulated order. Never sent to any broker."""

    __tablename__ = "paper_orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("paper_accounts.id"))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    symbol: Mapped[str] = mapped_column(String(32))
    side: Mapped[str] = mapped_column(String(4))  # BUY | SELL
    qty: Mapped[int] = mapped_column(Integer)
    order_type: Mapped[str] = mapped_column(String(12), default="MARKET")
    requested_price: Mapped[float] = mapped_column(Float)
    fill_price: Mapped[float | None] = mapped_column(Float)
    slippage: Mapped[float] = mapped_column(Float, default=0)
    fees: Mapped[float] = mapped_column(Float, default=0)
    fee_breakdown: Mapped[dict[str, Any]] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(12))  # FILLED | REJECTED
    reason: Mapped[str] = mapped_column(Text, default="")
    signal_id: Mapped[int | None] = mapped_column(ForeignKey("signals.id"))
    position_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(default=now_utc)
    is_paper: Mapped[bool] = mapped_column(Boolean, default=True)
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_paper_order_idem"),)


class PaperPosition(Base):
    __tablename__ = "paper_positions"
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("paper_accounts.id"))
    symbol: Mapped[str] = mapped_column(String(32))
    exchange: Mapped[str] = mapped_column(String(8), default="NSE")
    strategy: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(8))  # OPEN | CLOSED
    qty: Mapped[int] = mapped_column(Integer)
    initial_qty: Mapped[int] = mapped_column(Integer)
    entry_price: Mapped[float] = mapped_column(Float)
    stop_loss: Mapped[float] = mapped_column(Float)
    target: Mapped[float] = mapped_column(Float)
    entry_fees: Mapped[float] = mapped_column(Float, default=0)
    exit_fees: Mapped[float] = mapped_column(Float, default=0)
    realized_pnl: Mapped[float] = mapped_column(Float, default=0)  # gross of fees
    last_price: Mapped[float | None] = mapped_column(Float)
    last_price_ts: Mapped[datetime | None] = mapped_column()
    opened_at: Mapped[datetime] = mapped_column(default=now_utc)
    closed_at: Mapped[datetime | None] = mapped_column()
    entry_reason: Mapped[str] = mapped_column(Text, default="")
    signal_id: Mapped[int | None] = mapped_column(ForeignKey("signals.id"))
    session_date: Mapped[date] = mapped_column(Date)
    __table_args__ = (
        # At most one OPEN position per symbol per account (duplicate prevention).
        Index(
            "uq_open_position",
            "account_id",
            "symbol",
            unique=True,
            sqlite_where=text("status = 'OPEN'"),
        ),
    )


class Trade(Base):
    """Journal entry for a completed (or partially completed) round trip."""

    __tablename__ = "trades"
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("paper_accounts.id"))
    position_id: Mapped[int] = mapped_column(ForeignKey("paper_positions.id"))
    symbol: Mapped[str] = mapped_column(String(32))
    strategy: Mapped[str] = mapped_column(String(32))
    qty: Mapped[int] = mapped_column(Integer)
    entry_price: Mapped[float] = mapped_column(Float)
    exit_price: Mapped[float] = mapped_column(Float)
    stop_loss: Mapped[float] = mapped_column(Float)
    target: Mapped[float] = mapped_column(Float)
    gross_pnl: Mapped[float] = mapped_column(Float)
    fees: Mapped[float] = mapped_column(Float)
    net_pnl: Mapped[float] = mapped_column(Float)
    r_multiple: Mapped[float | None] = mapped_column(Float)
    slippage_assumption_bps: Mapped[float] = mapped_column(Float)
    entry_at: Mapped[datetime] = mapped_column()
    exit_at: Mapped[datetime] = mapped_column()
    entry_reason: Mapped[str] = mapped_column(Text, default="")
    exit_reason: Mapped[str] = mapped_column(Text, default="")
    outcome: Mapped[str] = mapped_column(String(16))  # WIN | LOSS | BREAKEVEN
    data_source: Mapped[str | None] = mapped_column(String(16))
    data_freshness: Mapped[str | None] = mapped_column(String(16))
    signal_ts: Mapped[datetime | None] = mapped_column()
    notes: Mapped[str] = mapped_column(Text, default="")  # user's mistakes/observations
    session_date: Mapped[date] = mapped_column(Date)


class PortfolioSnapshot(Base):
    __tablename__ = "portfolio_snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("paper_accounts.id"))
    ts: Mapped[datetime] = mapped_column(default=now_utc)
    cash: Mapped[float] = mapped_column(Float)
    holdings_value: Mapped[float] = mapped_column(Float)
    equity: Mapped[float] = mapped_column(Float)
    realized_pnl: Mapped[float] = mapped_column(Float)
    unrealized_pnl: Mapped[float] = mapped_column(Float)
    __table_args__ = (Index("ix_portfolio_snap", "account_id", "ts"),)


class DailyPerformance(Base):
    __tablename__ = "daily_performance"
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("paper_accounts.id"))
    session_date: Mapped[date] = mapped_column(Date)
    start_equity: Mapped[float] = mapped_column(Float)
    end_equity: Mapped[float] = mapped_column(Float)
    realized_pnl: Mapped[float] = mapped_column(Float)
    unrealized_pnl: Mapped[float] = mapped_column(Float)
    fees: Mapped[float] = mapped_column(Float)
    trades: Mapped[int] = mapped_column(Integer)
    wins: Mapped[int] = mapped_column(Integer)
    losses: Mapped[int] = mapped_column(Integer)
    signals: Mapped[int] = mapped_column(Integer)
    rejected: Mapped[int] = mapped_column(Integer)
    __table_args__ = (UniqueConstraint("account_id", "session_date", name="uq_daily_perf"),)


class BacktestRun(Base):
    __tablename__ = "backtest_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(default=now_utc)
    strategy: Mapped[str] = mapped_column(String(32))
    symbols: Mapped[list[Any]] = mapped_column(default=list)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    params: Mapped[dict[str, Any]] = mapped_column(default=dict)
    dataset_path: Mapped[str | None] = mapped_column(String(512))
    dataset_sha256: Mapped[str | None] = mapped_column(String(64))
    data_source: Mapped[str | None] = mapped_column(String(16))
    metrics: Mapped[dict[str, Any]] = mapped_column(default=dict)
    equity_curve: Mapped[list[Any]] = mapped_column(default=list)
    trades: Mapped[list[Any]] = mapped_column(default=list)
    status: Mapped[str] = mapped_column(String(12), default="DONE")
    error: Mapped[str | None] = mapped_column(Text)


class Trial(Base):
    """One row per backtest run, keyed by a hash of the strategy variant (strategy +
    trade-affecting parameters + universe). The number of *distinct* keys is the N used
    by the Deflated Sharpe Ratio, so every variant ever tried must be logged here."""

    __tablename__ = "trials"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(default=now_utc)
    trial_key: Mapped[str] = mapped_column(String(16), index=True)
    strategy: Mapped[str] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(16), default="backtest")
    backtest_run_id: Mapped[int | None] = mapped_column(ForeignKey("backtest_runs.id"))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    n_trades: Mapped[int] = mapped_column(Integer, default=0)
    sharpe_per_trade: Mapped[float | None] = mapped_column(Float)
    net_pnl: Mapped[float] = mapped_column(Float, default=0.0)


class JobRun(Base):
    """Persistent scheduler execution record. ``run_key`` makes jobs idempotent."""

    __tablename__ = "job_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_name: Mapped[str] = mapped_column(String(64))
    run_key: Mapped[str] = mapped_column(String(128))
    session_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16))  # RUNNING | SUCCESS | FAILED | SKIPPED | INTERRUPTED
    trigger: Mapped[str] = mapped_column(String(16), default="schedule")  # schedule | catchup | manual | startup
    started_at: Mapped[datetime] = mapped_column(default=now_utc)
    finished_at: Mapped[datetime | None] = mapped_column()
    detail: Mapped[str] = mapped_column(Text, default="")
    attempts: Mapped[int] = mapped_column(Integer, default=1)
    __table_args__ = (
        UniqueConstraint("run_key", name="uq_job_run_key"),
        Index("ix_job_name_date", "job_name", "session_date"),
    )


class SystemEvent(Base):
    __tablename__ = "system_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(default=now_utc)
    level: Mapped[str] = mapped_column(String(8), default="INFO")
    kind: Mapped[str] = mapped_column(String(48))
    message: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)
    __table_args__ = (Index("ix_event_ts", "ts"),)


class AppError(Base):
    __tablename__ = "app_errors"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(default=now_utc)
    component: Mapped[str] = mapped_column(String(64))
    error_type: Mapped[str] = mapped_column(String(128))
    message: Mapped[str] = mapped_column(Text)
    traceback: Mapped[str] = mapped_column(Text, default="")


class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(default=dict)
    updated_at: Mapped[datetime] = mapped_column(default=now_utc)


class NotificationLog(Base):
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(default=now_utc)
    kind: Mapped[str] = mapped_column(String(32))
    message: Mapped[str] = mapped_column(Text)
    channel: Mapped[str] = mapped_column(String(16))  # telegram | local
    status: Mapped[str] = mapped_column(String(12))  # SENT | SKIPPED | FAILED
    detail: Mapped[str] = mapped_column(Text, default="")
