# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""REST API for the dashboard. All routes except /api/health require the
dashboard token when DASHBOARD_TOKEN is set (it is generated at install)."""
from __future__ import annotations

import secrets
from datetime import date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select

from app.config import IST, RuntimeSettings
from app.database.models import (
    BacktestRun,
    NewsRecord,
    NotificationLog,
    PaperOrder,
    PaperPosition,
    ResearchReport,
    Signal,
    SystemEvent,
    Trade,
    Watchlist,
)
from app.database.session import check_db, session_scope
from app.paper_trading.analytics import performance, value_portfolio
from app.paper_trading.broker import DuplicateOrder, PaperBroker, get_active_account, reset_account
from app.risk.manager import RiskManager
from app.scheduler.jobs import DAILY_JOBS
from app.services.settings_service import last_error, record_event, save_runtime
from app.signals.labels import DEFINITIONS
from app.signals.scoring import WEIGHTS
from app.signals.strategies import STRATEGIES


def require_token(request: Request, authorization: str | None = Header(default=None),
                  x_dashboard_token: str | None = Header(default=None)) -> None:
    expected = request.app.state.ctx.settings.dashboard_token
    if not expected:
        return
    supplied = x_dashboard_token or (authorization[7:] if authorization and authorization.startswith("Bearer ") else "")
    if not supplied or not secrets.compare_digest(supplied, expected):
        raise HTTPException(401, "dashboard token required")


public = APIRouter(prefix="/api")
api = APIRouter(prefix="/api", dependencies=[Depends(require_token)])


def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(IST).isoformat(timespec="seconds") if dt else None


def _signal_dict(x: Signal, full: bool = False) -> dict:
    d = {"id": x.id, "symbol": x.symbol, "company_name": x.company_name, "exchange": x.exchange, "label": x.label,
         "strategy": x.strategy, "reference_price": x.reference_price, "price_ts": _iso(x.price_ts),
         "data_source": x.data_source, "data_freshness": x.data_freshness, "score": x.score,
         "entry_price": x.entry_price, "stop_loss": x.stop_loss, "target": x.target, "reward_risk": x.reward_risk,
         "suggested_qty": x.suggested_qty, "est_costs": x.est_costs, "generated_at": _iso(x.generated_at),
         "trend": (x.indicators or {}).get("trend"), "rsi14": (x.indicators or {}).get("rsi14"),
         "change_pct": (x.indicators or {}).get("ltp_change_pct"), "risk_notes": x.risk_notes}
    if full:
        d.update({"entry_trigger": x.entry_trigger, "bullish": x.bullish, "bearish": x.bearish,
                  "invalidation": x.invalidation, "indicators": x.indicators, "score_breakdown": x.score_breakdown,
                  "session_date": x.session_date.isoformat(), "run_id": x.run_id})
    return d


# ------------------------------------------------------------------ health
@public.get("/health")
def health(request: Request) -> dict:
    ctx = request.app.state.ctx
    ok, _ = check_db()
    runner = request.app.state.runner
    return {"status": "ok" if ok and runner.started else "degraded", "db": ok,
            "scheduler": bool(runner.scheduler and runner.scheduler.running), "mode": ctx.settings.app_mode,
            "trading_mode": "paper", "time": datetime.now(IST).isoformat(timespec="seconds")}


@public.get("/auth/required")
def auth_required(request: Request) -> dict:
    return {"required": bool(request.app.state.ctx.settings.dashboard_token)}


# ---------------------------------------------------------------- overview
@api.get("/overview")
def overview(request: Request) -> dict:
    ctx = request.app.state.ctx
    cfg = ctx.runtime()
    now = ctx.now()
    with session_scope() as s:
        acc = get_active_account(s, cfg.starting_capital)
        v = value_portfolio(s, acc, now.date())
        st = request.app.state.svc.portfolio_state(s, acc, now.date())
        risk = RiskManager(cfg)
        return {
            "mode": ctx.settings.app_mode, "simulated_data": ctx.md.simulated,
            "starting_capital": acc.starting_capital, "valuation": v.to_dict(),
            "daily_loss_limit": cfg.max_daily_loss_inr, "daily_loss_remaining": round(risk.daily_loss_remaining(st), 2),
            "daily_limit_hit": risk.daily_limit_hit(st),
            "market": ctx.calendar.status(now).to_dict(),
            "data_connected": ctx.md.connected(),
            "scheduler_running": request.app.state.runner.started,
            "last_scan": request.app.state.svc.last_scan,
        }


@api.get("/market")
def market(request: Request) -> dict:
    from app.research.market_overview import index_overview

    ctx = request.app.state.ctx
    ov = index_overview(ctx.md)
    reg = request.app.state.svc.regime(ctx.now().date())
    return {"market": ctx.calendar.status(ctx.now()).to_dict(), **ov, "regime": reg,
            "providers": {k: v.to_dict() for k, v in ctx.md.health.items()}}


# ----------------------------------------------------------------- signals
@api.get("/scanner")
def scanner(request: Request) -> dict:
    with session_scope() as s:
        last = s.execute(select(Signal.run_id).where(Signal.run_id.is_not(None), Signal.label != "EXIT")
                         .order_by(Signal.id.desc()).limit(1)).scalar_one_or_none()
        rows = s.execute(select(Signal).where(Signal.run_id == last).order_by(Signal.score.desc().nulls_last())).scalars().all() if last else []
        return {"run_id": last, "rows": [_signal_dict(x) for x in rows],
                "generated_at": _iso(rows[0].generated_at) if rows else None}


@api.get("/signals")
def signals(label: str | None = None, day: date | None = None, symbol: str | None = None,
            limit: int = Query(200, le=2000)) -> dict:
    with session_scope() as s:
        q = select(Signal).order_by(Signal.id.desc()).limit(limit)
        if label:
            q = q.where(Signal.label == label)
        if day:
            q = q.where(Signal.session_date == day)
        if symbol:
            q = q.where(Signal.symbol == symbol.upper())
        return {"rows": [_signal_dict(x) for x in s.execute(q).scalars()]}


@api.get("/signals/{signal_id}")
def signal_detail(signal_id: int) -> dict:
    with session_scope() as s:
        x = s.get(Signal, signal_id)
        if not x:
            raise HTTPException(404, "signal not found")
        return _signal_dict(x, full=True)


@api.get("/recommendations")
def recommendations(request: Request) -> dict:
    """Latest signal per symbol for today, grouped by label."""
    today = request.app.state.ctx.now().date()
    with session_scope() as s:
        sub = select(Signal.symbol, func.max(Signal.id).label("mid")).where(Signal.session_date == today).group_by(Signal.symbol).subquery()
        rows = s.execute(select(Signal).join(sub, Signal.id == sub.c.mid).order_by(Signal.score.desc().nulls_last())).scalars().all()
        exits = s.execute(select(Signal).where(Signal.session_date == today, Signal.label == "EXIT")).scalars().all()
        out: dict[str, list] = {k: [] for k in DEFINITIONS}
        for x in rows:
            if x.label != "EXIT":
                out[x.label].append(_signal_dict(x, full=True))
        out["EXIT"] = [_signal_dict(x, full=True) for x in exits]
        return {"groups": out, "definitions": DEFINITIONS}


# --------------------------------------------------------------- portfolio
@api.get("/portfolio")
def portfolio(request: Request) -> dict:
    ctx = request.app.state.ctx
    cfg = ctx.runtime()
    with session_scope() as s:
        acc = get_active_account(s, cfg.starting_capital)
        v = value_portfolio(s, acc, ctx.now().date())
        pos = s.execute(select(PaperPosition).where(PaperPosition.account_id == acc.id, PaperPosition.status == "OPEN")).scalars().all()
        return {
            "account": {"id": acc.id, "starting_capital": acc.starting_capital, "cash": round(acc.cash, 2),
                        "created_at": _iso(acc.created_at)},
            "valuation": v.to_dict(),
            "positions": [{"id": p.id, "symbol": p.symbol, "strategy": p.strategy, "qty": p.qty,
                           "entry_price": p.entry_price, "last_price": p.last_price, "last_price_ts": _iso(p.last_price_ts),
                           "stop_loss": p.stop_loss, "target": p.target,
                           "unrealized_pnl": round(((p.last_price or p.entry_price) - p.entry_price) * p.qty, 2),
                           "entry_fees": round(p.entry_fees, 2), "opened_at": _iso(p.opened_at),
                           "session_date": p.session_date.isoformat(), "entry_reason": p.entry_reason} for p in pos],
            **performance(s, acc),
        }


@api.post("/positions/{position_id}/close")
def close_position(position_id: int, request: Request) -> dict:
    ctx = request.app.state.ctx
    cfg = ctx.runtime()
    runner = request.app.state.runner
    with runner.lock, session_scope() as s:
        acc = get_active_account(s, cfg.starting_capital)
        pos = s.get(PaperPosition, position_id)
        if not pos or pos.account_id != acc.id or pos.status != "OPEN":
            raise HTTPException(404, "open position not found")
        qr = ctx.md.get_quotes([pos.symbol])
        q = qr.quotes.get(pos.symbol)
        fr = ctx.md.freshness(q, cfg.stale_quote_seconds)
        if q is None or fr.value != "FRESH":
            raise HTTPException(409, f"cannot close: quote is {fr.value} (no exits on stale or missing prices)")
        try:
            t = PaperBroker(cfg).sell(s, acc, pos, price=q.ltp, reason="MANUAL", detail="closed from dashboard",
                                      now=ctx.now(), today=ctx.now().date(), data_source=q.source, data_freshness=fr.value)
        except DuplicateOrder as exc:
            raise HTTPException(409, str(exc)) from None
        return {"closed": True, "net_pnl": t.net_pnl if t else None}


@api.get("/journal")
def journal(limit: int = Query(200, le=2000)) -> dict:
    with session_scope() as s:
        trades = s.execute(select(Trade).order_by(Trade.id.desc()).limit(limit)).scalars().all()
        rejected = s.execute(select(PaperOrder).where(PaperOrder.status == "REJECTED").order_by(PaperOrder.id.desc()).limit(limit)).scalars().all()
        orders = s.execute(select(PaperOrder).where(PaperOrder.status == "FILLED").order_by(PaperOrder.id.desc()).limit(limit)).scalars().all()
        return {
            "trades": [{"id": t.id, "symbol": t.symbol, "strategy": t.strategy, "qty": t.qty, "entry_price": t.entry_price,
                        "exit_price": t.exit_price, "stop_loss": t.stop_loss, "target": t.target, "gross_pnl": t.gross_pnl,
                        "fees": t.fees, "net_pnl": t.net_pnl, "r_multiple": t.r_multiple, "outcome": t.outcome,
                        "slippage_bps": t.slippage_assumption_bps, "entry_at": _iso(t.entry_at), "exit_at": _iso(t.exit_at),
                        "entry_reason": t.entry_reason, "exit_reason": t.exit_reason, "data_source": t.data_source,
                        "data_freshness": t.data_freshness, "notes": t.notes, "session_date": t.session_date.isoformat()}
                       for t in trades],
            "rejected": [{"id": o.id, "symbol": o.symbol, "reason": o.reason, "at": _iso(o.created_at),
                          "signal_id": o.signal_id} for o in rejected],
            "orders": [{"id": o.id, "symbol": o.symbol, "side": o.side, "qty": o.qty, "requested_price": o.requested_price,
                        "fill_price": o.fill_price, "fees": round(o.fees, 2), "fee_breakdown": o.fee_breakdown,
                        "reason": o.reason, "at": _iso(o.created_at), "is_paper": o.is_paper} for o in orders],
        }


class NotesIn(BaseModel):
    notes: str = Field(max_length=4000)


@api.patch("/journal/{trade_id}")
def journal_notes(trade_id: int, body: NotesIn) -> dict:
    with session_scope() as s:
        t = s.get(Trade, trade_id)
        if not t:
            raise HTTPException(404, "trade not found")
        t.notes = body.notes
    return {"ok": True}


# --------------------------------------------------------------- edge check
@api.get("/validation")
def edge_validation(request: Request) -> dict:
    """Is the paper-trading edge real after costs? PSR, deflated Sharpe, bootstrap ranges."""
    from app.services.edge_service import live_validation

    cfg = request.app.state.ctx.runtime()
    with session_scope() as s:
        return live_validation(s, get_active_account(s, cfg.starting_capital))


# --------------------------------------------------------------- backtests
class BacktestIn(BaseModel):
    strategy: str
    start: date
    end: date
    symbols: list[str] | None = Field(default=None, max_length=60)
    fill_model: Literal["ohlc_path", "stop_first"] = "ohlc_path"


@api.post("/backtests")
def create_backtest(body: BacktestIn, request: Request) -> dict:
    if body.strategy not in STRATEGIES:
        raise HTTPException(422, f"unknown strategy; choose from {sorted(STRATEGIES)}")
    if body.end <= body.start or (body.end - body.start).days > 2000:
        raise HTTPException(422, "invalid date range (end after start, max ~5.5 years)")
    if body.end >= request.app.state.ctx.now().date():
        body.end = request.app.state.ctx.calendar.last_completed_session(request.app.state.ctx.now())
    cfg = request.app.state.ctx.runtime()
    symbols = [s.upper() for s in (body.symbols or cfg.watchlist)]
    try:
        return request.app.state.svc.run_backtest(body.strategy, symbols, body.start, body.end,
                                                  fill_model=body.fill_model)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@api.get("/backtests")
def list_backtests() -> dict:
    with session_scope() as s:
        rows = s.execute(select(BacktestRun).order_by(BacktestRun.id.desc()).limit(50)).scalars().all()
        return {"rows": [{"id": r.id, "created_at": _iso(r.created_at), "strategy": r.strategy, "start": r.start_date.isoformat(),
                          "end": r.end_date.isoformat(), "symbols": len(r.symbols), "data_source": r.data_source,
                          "trades": r.metrics.get("trades"), "total_return_pct": r.metrics.get("total_return_pct"),
                          "max_drawdown_pct": r.metrics.get("max_drawdown_pct")} for r in rows],
                "strategies": {k: v.description for k, v in STRATEGIES.items()}}


@api.get("/backtests/{run_id}")
def get_backtest(run_id: int) -> dict:
    with session_scope() as s:
        r = s.get(BacktestRun, run_id)
        if not r:
            raise HTTPException(404, "backtest not found")
        return {"id": r.id, "strategy": r.strategy, "start": r.start_date.isoformat(), "end": r.end_date.isoformat(),
                "symbols": r.symbols, "params": r.params, "metrics": r.metrics, "equity_curve": r.equity_curve,
                "trades": r.trades[-500:], "dataset_path": r.dataset_path, "dataset_sha256": r.dataset_sha256,
                "data_source": r.data_source}


# ------------------------------------------------------------------ system
@api.get("/system")
def system(request: Request) -> dict:
    ctx = request.app.state.ctx
    ok, detail = check_db()
    with session_scope() as s:
        events = s.execute(select(SystemEvent).order_by(SystemEvent.id.desc()).limit(30)).scalars().all()
        notes = s.execute(select(NotificationLog).order_by(NotificationLog.id.desc()).limit(20)).scalars().all()
        news_n = s.scalar(select(func.count()).select_from(NewsRecord)) or 0
    stream = ctx.md.stream
    return {
        "mode": ctx.settings.app_mode, "trading_mode": "paper (live trading not implemented)",
        "uptime_seconds": int((datetime.now(IST) - ctx.started_at).total_seconds()),
        "started_at": ctx.started_at.isoformat(timespec="seconds"),
        "database": {"ok": ok, "detail": detail, "path": str(ctx.settings.db_path)},
        "market_data": {"connected": ctx.md.connected(), "simulated": ctx.md.simulated,
                        "providers": {k: v.to_dict() for k, v in ctx.md.health.items()},
                        "websocket": {"enabled": stream is not None, "connected": getattr(stream, "connected", False),
                                      "last_error": getattr(stream, "last_error", None)},
                        "instruments": {"source": ctx.registry.loaded_from, "equities": len(ctx.registry.equities)}},
        "telegram": {"enabled": ctx.settings.telegram_enabled, "configured": ctx.settings.telegram_configured},
        "scheduler": request.app.state.runner.status(),
        "last_error": last_error(),
        "news_records": news_n,
        "events": [{"ts": _iso(e.ts), "level": e.level, "kind": e.kind, "message": e.message} for e in events],
        "notifications": [{"ts": _iso(n.ts), "kind": n.kind, "status": n.status, "detail": n.detail,
                           "message": n.message[:200]} for n in notes],
    }


@api.post("/system/check-auth")
def check_auth(request: Request) -> dict:
    return request.app.state.ctx.md.check_auth()


JOB_NAMES = Literal["scan", "startup_checks", "morning_research", "final_review", "journal", "daily_report", "backup",
                    "evening_research"]


@api.post("/jobs/{name}/run")
def run_job(name: JOB_NAMES, request: Request) -> dict:
    runner = request.app.state.runner
    if name == "scan":
        return {"status": runner.monitor_tick(trigger="manual"), "result": request.app.state.svc.last_scan}
    if name == "startup_checks":
        return {"status": "SUCCESS", "result": request.app.state.svc.startup_checks()}
    job = next(j for j in DAILY_JOBS if j.name == name)
    now = request.app.state.ctx.now()
    status = runner.run(job.name, runner._daily_fn(job.name, False, now.date()), f"{job.name}:{now.date()}",
                        now.date(), "manual", force=True)
    return {"status": status}


@api.get("/reports")
def reports(kind: str | None = None, limit: int = Query(30, le=200)) -> dict:
    with session_scope() as s:
        q = select(ResearchReport).order_by(ResearchReport.id.desc()).limit(limit)
        if kind:
            q = q.where(ResearchReport.kind == kind)
        return {"rows": [{"id": r.id, "kind": r.kind, "session_date": r.session_date.isoformat(), "title": r.title,
                          "created_at": _iso(r.created_at)} for r in s.execute(q).scalars()]}


@api.get("/reports/{report_id}")
def report(report_id: int) -> dict:
    with session_scope() as s:
        r = s.get(ResearchReport, report_id)
        if not r:
            raise HTTPException(404, "report not found")
        return {"id": r.id, "kind": r.kind, "title": r.title, "body_md": r.body_md, "created_at": _iso(r.created_at)}


@api.get("/news")
def news(symbol: str | None = None, limit: int = Query(50, le=300)) -> dict:
    with session_scope() as s:
        rows = s.execute(select(NewsRecord).order_by(NewsRecord.id.desc()).limit(limit * 3)).scalars().all()
        out = [{"title": n.title, "url": n.url, "source": n.source, "symbols": n.symbols, "category": n.category,
                "published_at": _iso(n.published_at)} for n in rows if not symbol or symbol.upper() in (n.symbols or [])]
        return {"rows": out[:limit]}


# ---------------------------------------------------------------- settings
@api.get("/settings")
def get_settings(request: Request) -> dict:
    ctx = request.app.state.ctx
    with session_scope() as s:
        nxt = s.execute(select(Watchlist).where(Watchlist.name == "next_session")).scalar_one_or_none()
        next_session = {"symbols": nxt.symbols, "notes": nxt.notes} if nxt else None
    return {"runtime": ctx.runtime().model_dump(), "defaults": RuntimeSettings().model_dump(),
            "next_session_watchlist": next_session,
            "environment": {  # non-secret view of static config
                "app_mode": ctx.settings.app_mode, "providers": ctx.settings.provider_order,
                "angelone_configured": ctx.settings.angel_configured, "openalgo_configured": ctx.settings.openalgo_configured,
                "yahoo_enabled": ctx.settings.yahoo_enabled, "telegram_configured": ctx.settings.telegram_configured,
                "bind": f"{ctx.settings.host}:{ctx.settings.port}"},
            "strategies": {k: v.description for k, v in STRATEGIES.items()},
            "definitions": DEFINITIONS, "score_weights": WEIGHTS}


@api.put("/settings")
def put_settings(patch: dict, request: Request) -> dict:
    try:
        new = save_runtime(patch)
    except ValidationError as exc:
        raise HTTPException(422, [{"field": ".".join(map(str, e["loc"])), "error": e["msg"]} for e in exc.errors()]) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if "monitoring_interval_min" in patch:
        request.app.state.runner.reschedule_monitor(new.monitoring_interval_min)
    return {"runtime": new.model_dump()}


class ResetIn(BaseModel):
    starting_capital: float = Field(gt=0, le=10_000_000)
    confirm: bool


@api.post("/account/reset")
def account_reset(body: ResetIn, request: Request) -> dict:
    if not body.confirm:
        raise HTTPException(422, "confirm must be true")
    try:
        save_runtime({"starting_capital": body.starting_capital})
        with session_scope() as s:
            acc = reset_account(s, body.starting_capital)
            new_id = acc.id
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    record_event("account_reset", f"paper account reset with capital {body.starting_capital}")
    return {"account_id": new_id}


@api.post("/notifications/test")
def notify_test(request: Request) -> dict:
    return {"status": request.app.state.ctx.notifier.test()}


@api.get("/definitions")
def definitions() -> dict:
    return {"labels": DEFINITIONS, "score_weights": WEIGHTS,
            "strategies": {k: v.description for k, v in STRATEGIES.items()}}


@api.get("/events")
def events(days: int = Query(3, le=60)) -> dict:
    since = datetime.now(IST) - timedelta(days=days)
    with session_scope() as s:
        rows = s.execute(select(SystemEvent).where(SystemEvent.ts >= since).order_by(SystemEvent.id.desc()).limit(500)).scalars().all()
        return {"rows": [{"ts": _iso(e.ts), "level": e.level, "kind": e.kind, "message": e.message} for e in rows]}
