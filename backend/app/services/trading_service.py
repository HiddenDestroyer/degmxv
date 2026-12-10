# free signals: https://194-242-56-10.sslip.io/m/gh
"""TradingService: the daily workflow (scan, exits, paper entries, research,
journal, reports, backups). Every method is safe to re-run: entries/exits are
idempotent at the database level and jobs are recorded by the scheduler."""
from __future__ import annotations

import hashlib
import logging
import sqlite3
import uuid
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm.attributes import flag_modified

from app.backtesting.engine import run_backtest, save_dataset
from app.backtesting.validation import validate
from app.database.models import (
    BacktestRun,
    DailyPerformance,
    JobRun,
    NewsRecord,
    PaperOrder,
    PaperPosition,
    ResearchReport,
    Signal,
    Trade,
    Watchlist,
)
from app.database.session import check_db, session_scope
from app.market_data.base import DataKind, Freshness
from app.paper_trading.analytics import performance, snapshot, value_portfolio
from app.paper_trading.broker import DuplicateOrder, InsufficientCash, PaperBroker, get_active_account
from app.research import market_overview as mo
from app.research.news import fetch_news, load_company_info, store_news
from app.research.reports import daily_report, morning_report
from app.risk.manager import ClosedTrade, PortfolioState, RiskManager
from app.services.context import AppContext
from app.services.edge_service import live_validation, log_trial, trial_stats
from app.services.settings_service import record_error, record_event
from app.signals.engine import SignalEngine, SignalResult
from app.signals.labels import SignalLabel

log = logging.getLogger(__name__)


class TradingService:
    def __init__(self, ctx: AppContext) -> None:
        self.ctx = ctx
        self._regime: tuple[date, dict] | None = None
        self._alerted: set[str] = set()
        self.company = load_company_info()
        self.last_scan: dict | None = None

    # ------------------------------------------------------------ helpers
    @property
    def md(self):
        return self.ctx.md

    def _alert_once(self, key: str, kind: str, msg: str) -> None:
        if key in self._alerted:
            return
        self._alerted.add(key)
        self.ctx.notifier.send(kind, msg)

    def regime(self, today: date) -> dict:
        if self._regime and self._regime[0] == today and self._regime[1].get("regime_up") is not None:
            return self._regime[1]
        try:
            r = mo.market_regime(self.md)
        except Exception as exc:
            record_error("market_regime", exc)
            r = {"regime_up": None, "detail": f"unavailable ({type(exc).__name__})"}
        self._regime = (today, r)
        return r

    def portfolio_state(self, s, acc, today: date) -> PortfolioState:
        v = value_portfolio(s, acc, today)
        pos = s.execute(select(PaperPosition).where(PaperPosition.account_id == acc.id,
                                                    PaperPosition.status == "OPEN")).scalars().all()
        cfg = self.ctx.runtime()
        entries_today = s.execute(select(func.count(PaperPosition.id)).where(
            PaperPosition.account_id == acc.id, PaperPosition.session_date == today)).scalar() or 0
        lookback = max(cfg.protections.stoploss_guard_days, cfg.protections.low_profit_days)
        recent = s.execute(select(Trade).where(Trade.account_id == acc.id,
                                               Trade.session_date > today - timedelta(days=lookback))).scalars().all()
        return PortfolioState(equity=v.equity, cash=acc.cash, open_symbols={p.symbol for p in pos},
                              day_realized_net=v.realized_net_today, day_unrealized=v.unrealized_pnl,
                              entries_today=int(entries_today),
                              recent_trades=[ClosedTrade(t.symbol, t.session_date, t.net_pnl,
                                                         t.exit_reason.startswith("STOP_LOSS")) for t in recent])

    # --------------------------------------------------------- monitoring
    def scan(self, trigger: str = "schedule", allow_entries: bool = True) -> dict:
        """One monitoring cycle: quotes -> exits -> signals -> paper entries -> snapshot."""
        cfg = self.ctx.runtime()
        now = self.ctx.now()
        status = self.ctx.calendar.status(now)
        today = now.date()
        run_id = f"{now:%Y%m%d%H%M%S}-{uuid.uuid4().hex[:6]}"
        broker = PaperBroker(cfg)
        risk = RiskManager(cfg)
        engine = SignalEngine(cfg, risk)
        summary: dict = {"run_id": run_id, "at": now.isoformat(timespec="seconds"), "market": status.phase.value,
                         "labels": {}, "entries": [], "exits": [], "rejected": [], "errors": []}

        with session_scope() as s:
            acc = get_active_account(s, cfg.starting_capital)
            held = [p.symbol for p in s.execute(select(PaperPosition).where(
                PaperPosition.account_id == acc.id, PaperPosition.status == "OPEN")).scalars()]
        symbols = list(dict.fromkeys(cfg.watchlist + held))
        qr = self.md.get_quotes(symbols)
        summary["errors"] = qr.errors
        quotes = qr.quotes
        if not quotes and symbols:
            record_event("data_disconnected", f"no quotes from any provider: {qr.errors[:3]}", "WARNING")
            self._alert_once(f"disc:{today}:{now.hour}", "data_disconnected",
                             f"Market data unavailable at {now:%H:%M}. Paper trading paused; no signals on stale data.")
        regime = self.regime(today) if quotes else {"regime_up": None}

        # 1) exits for open positions (risk first)
        pending_alerts: list[tuple[str, str]] = []
        with session_scope() as s:
            acc = get_active_account(s, cfg.starting_capital)
            for pos in s.execute(select(PaperPosition).where(PaperPosition.account_id == acc.id,
                                                             PaperPosition.status == "OPEN")).scalars().all():
                q = quotes.get(pos.symbol)
                fr = self.md.freshness(q, cfg.stale_quote_seconds)
                if q is None or fr != Freshness.FRESH:
                    summary["errors"].append(f"{pos.symbol}: open position not evaluated (quote {fr.value})")
                    continue
                pos.last_price, pos.last_price_ts = q.ltp, q.quote_ts
                dec = broker.exit_decision(pos, q.ltp, now, today)
                if not dec:
                    continue
                try:
                    trade = broker.sell(s, acc, pos, price=q.ltp, reason=dec.reason, detail=dec.detail, now=now,
                                        today=today, data_source=q.source, data_freshness=fr.value)
                except DuplicateOrder:
                    continue
                s.add(Signal(session_date=today, generated_at=now, symbol=pos.symbol, label=SignalLabel.EXIT.value,
                             strategy=pos.strategy, reference_price=q.ltp, price_ts=q.quote_ts, data_source=q.source,
                             data_freshness=fr.value, stop_loss=pos.stop_loss, target=pos.target,
                             company_name=self.company.get(pos.symbol, {}).get("name", pos.symbol),
                             risk_notes=[f"{dec.reason}: {dec.detail}"], run_id=run_id))
                summary["exits"].append({"symbol": pos.symbol, "reason": dec.reason,
                                         "net_pnl": trade.net_pnl if trade else None})
                kind = {"STOP_LOSS": "stop_loss", "TARGET": "target"}.get(dec.reason, "paper_exit")
                pending_alerts.append((kind, f"PAPER EXIT {pos.symbol} @ {q.ltp:.2f} - {dec.reason}. "
                                             f"Net P&L Rs {trade.net_pnl if trade else 0:.2f}"))
        # Notifications write to the DB, so they are sent only after the exit transaction commits.
        for kind, msg in pending_alerts:
            self.ctx.notifier.send(kind, msg)

        # 2) signals for the universe
        results: list[SignalResult] = []
        with session_scope() as s:
            acc = get_active_account(s, cfg.starting_capital)
            state = self.portfolio_state(s, acc, today)
        for sym in cfg.watchlist:
            if sym in state.open_symbols:
                continue
            try:
                cs = self.md.get_daily_candles(sym)
                q = quotes.get(sym)
                fr = self.md.freshness(q, cfg.stale_quote_seconds)
                inst = self.ctx.registry.get(sym)
                res = engine.evaluate(sym, cs, q, fr, now, status.is_open, state, regime.get("regime_up"),
                                      self.company.get(sym, {}).get("name", sym), inst.tick_size, inst.lot_size)
                if cs.warnings:
                    res.risk_notes += cs.warnings[:3]
                results.append(res)
            except Exception as exc:
                record_error(f"signal:{sym}", exc)
                results.append(SignalResult(symbol=sym, label=SignalLabel.DATA_UNAVAILABLE,
                                            risk_notes=[f"error: {type(exc).__name__}"]))

        sig_ids: dict[str, int] = {}
        with session_scope() as s:
            for r in results:
                row = Signal(session_date=today, generated_at=now, run_id=run_id, **r.to_record())
                s.add(row)
                s.flush()
                sig_ids[r.symbol] = row.id
        summary["labels"] = dict(Counter(r.label.value for r in results))
        if self.md.stream is not None and status.is_open:
            # Stream only a small shortlist (open positions + best setups); REST covers the rest.
            short = held + [r.symbol for r in sorted(results, key=lambda r: -(r.score or 0))
                            if r.label in (SignalLabel.BUY_CANDIDATE, SignalLabel.WATCH)]
            self.md.stream.set_shortlist([self.ctx.registry.get(x) for x in dict.fromkeys(short)][:10])
            self.md.stream.start()

        # 3) paper entries for BUY CANDIDATEs (best score first), via the risk manager again
        buys = sorted([r for r in results if r.label == SignalLabel.BUY_CANDIDATE], key=lambda r: -(r.score or 0))
        for r in buys:
            self._alert_once(f"buy:{today}:{r.symbol}", "buy_candidate",
                             f"BUY CANDIDATE (paper) {r.symbol} @ {r.reference_price:.2f} score {r.score} "
                             f"stop {r.stop_loss} target {r.target} qty {r.suggested_qty}")
        if allow_entries and cfg.auto_paper_trade and status.is_open:
            for r in buys:
                summary["entries" if self._enter(r, sig_ids.get(r.symbol), cfg, broker, risk, now, today)
                        else "rejected"].append(r.symbol)
        # record risk-rejected setups once per day per reason
        for r in results:
            rejects = [n for n in r.risk_notes if n.startswith("risk manager:")]
            if rejects and r.label == SignalLabel.WATCH:
                self._record_rejection(r.symbol, "; ".join(rejects), today, sig_ids.get(r.symbol), now, cfg)

        # 4) valuation, snapshot and daily loss alert
        with session_scope() as s:
            acc = get_active_account(s, cfg.starting_capital)
            v = value_portfolio(s, acc, today)
            snapshot(s, acc, v, now)
            summary["valuation"] = v.to_dict()
        if v.day_pnl <= -cfg.max_daily_loss_inr:
            record_event("daily_loss_limit", f"daily loss limit reached: day P&L {v.day_pnl:.2f}", "WARNING")
            self._alert_once(f"dll:{today}", "daily_loss_limit",
                             f"Daily loss limit reached (day P&L Rs {v.day_pnl:.2f}). No new paper entries today.")
        self.last_scan = summary
        return summary

    def _enter(self, r: SignalResult, signal_id: int | None, cfg, broker: PaperBroker, risk: RiskManager,
               now: datetime, today: date) -> bool:
        from app.risk.manager import TradeProposal

        rejection: str | None = None
        msg = ""
        with session_scope() as s:
            acc = get_active_account(s, cfg.starting_capital)
            state = self.portfolio_state(s, acc, today)
            q = self.md.latest.get(r.symbol)
            fr = self.md.freshness(q, cfg.stale_quote_seconds)
            price = q.ltp if q else r.reference_price
            dec = risk.evaluate(TradeProposal(r.symbol, max(price, r.trigger_level or price), r.stop_loss, r.target,
                                              r.strategy or "", fr, r.avg_volume, r.avg_traded_value),
                                state, now, self.ctx.calendar.status(now).is_open)
            if not dec.approved:
                rejection = "; ".join(dec.reasons)
            else:
                inst = self.ctx.registry.get(r.symbol)
                try:
                    pos = broker.buy(s, acc, symbol=r.symbol, qty=dec.qty, price=price, stop=r.stop_loss,
                                     target=r.target, strategy=r.strategy or "", tick=inst.tick_size,
                                     reason=f"{r.strategy}: {r.entry_trigger}; score {r.score}",
                                     idempotency_key=f"entry:{acc.id}:{r.symbol}:{today.isoformat()}",
                                     now=now, session_date=today, signal_id=signal_id)
                    msg = (f"PAPER ENTRY {r.symbol} x{pos.qty} @ {pos.entry_price:.2f} stop {pos.stop_loss} "
                           f"target {pos.target} ({r.strategy})")
                except (DuplicateOrder, InsufficientCash) as exc:
                    rejection = f"{type(exc).__name__}: {exc}"
        # Rejections, events and alerts are written only after the entry transaction has ended.
        if rejection is not None:
            self._record_rejection(r.symbol, rejection, today, signal_id, now, cfg)
            return False
        record_event("paper_entry", msg)
        self.ctx.notifier.send("paper_entry", msg)
        return True

    def _record_rejection(self, symbol: str, reason: str, today: date, signal_id: int | None, now: datetime, cfg) -> None:
        h = hashlib.sha1(reason.encode()).hexdigest()[:10]
        with session_scope() as s:
            acc = get_active_account(s, cfg.starting_capital)
            key = f"rejected:{acc.id}:{symbol}:{today.isoformat()}:{h}"
            if s.execute(select(PaperOrder.id).where(PaperOrder.idempotency_key == key)).first():
                return
            s.add(PaperOrder(account_id=acc.id, idempotency_key=key, symbol=symbol, side="BUY", qty=0,
                             requested_price=0, status="REJECTED", reason=reason[:2000], signal_id=signal_id,
                             created_at=now))

    # ------------------------------------------------------------ startup
    def startup_checks(self) -> dict:
        now = self.ctx.now()
        out: dict = {"at": now.isoformat(timespec="seconds")}
        out["internet"] = internet_ok(self.ctx.settings.connectivity_check_url)
        ok, detail = check_db()
        out["database"] = {"ok": ok, "detail": detail}
        try:
            out["instruments"] = self.ctx.registry.refresh() if out["internet"] else "offline - cached/fallback"
        except Exception as exc:
            out["instruments"] = f"failed: {type(exc).__name__}"
        out["providers"] = self.md.check_auth() if out["internet"] else {"skipped": "offline"}
        for name, h in (out["providers"] or {}).items():
            if isinstance(h, dict) and h.get("configured") and h.get("auth_ok") is False:
                self._alert_once(f"auth:{now.date()}:{name}", "auth_expired",
                                 f"{name} authentication failed: {h.get('auth_detail')}")
        status = self.ctx.calendar.status(now)
        out["market"] = status.to_dict()
        cfg = self.ctx.runtime()
        out["watchlist_size"] = len(cfg.watchlist)
        unknown = [s for s in cfg.watchlist if not self.ctx.registry.known(s)]
        if unknown:
            out["unknown_symbols"] = unknown
        with session_scope() as s:
            acc = get_active_account(s, cfg.starting_capital)
            open_pos = s.execute(select(PaperPosition).where(PaperPosition.account_id == acc.id,
                                                             PaperPosition.status == "OPEN")).scalars().all()
            out["open_positions"] = [{"symbol": p.symbol, "qty": p.qty, "session_date": p.session_date.isoformat()}
                                     for p in open_pos]
            out["cash"] = round(acc.cash, 2)
        stale = [p for p in out["open_positions"] if p["session_date"] != now.date().isoformat()]
        if stale:
            record_event("overnight_position", f"positions carried past their session: {stale}", "WARNING")
        return out

    # ------------------------------------------------------------ research
    def morning_research(self, missed_note: str | None = None) -> dict:
        now = self.ctx.now()
        cfg = self.ctx.runtime()
        errors: list[str] = []
        ctx: dict = {"market_status": self.ctx.calendar.status(now).to_dict(), "missed_note": missed_note}
        try:
            ctx["overview"] = mo.index_overview(self.md)
            errors += ctx["overview"].get("errors", [])
        except Exception as exc:
            errors.append(f"indices: {type(exc).__name__}")
        ctx["regime"] = self.regime(now.date())
        try:
            ctx["global"] = mo.global_markets(self.ctx.settings) if self.ctx.settings.app_mode != "demo" else \
                {"available": False, "detail": "demo mode", "items": []}
        except Exception as exc:
            ctx["global"] = {"available": False, "detail": type(exc).__name__}
        qr = self.md.get_quotes(cfg.watchlist)
        ctx["gaps_movers"] = mo.gaps_and_movers(self.md, cfg.watchlist, qr.quotes) if qr.quotes else {}
        if self.ctx.settings.news_enabled and self.ctx.settings.app_mode != "demo":
            items, nerr = fetch_news(cfg.watchlist)
            store_news(items)
            errors += nerr
        with session_scope() as s:
            since = now - timedelta(hours=24)
            rows = s.execute(select(NewsRecord).where(NewsRecord.fetched_at >= since)
                             .order_by(NewsRecord.published_at.desc()).limit(60)).scalars().all()
            ctx["news"] = sorted(
                [{"title": n.title, "url": n.url, "source": n.source, "symbols": n.symbols,
                  "published_at": n.published_at.isoformat(timespec="minutes") if n.published_at else None}
                 for n in rows], key=lambda n: (not n["symbols"], n["published_at"] or ""), reverse=False)
        ctx["errors"] = errors
        md_text = morning_report(now, ctx)
        self._save_report("morning", now.date(), f"Morning research {now:%d %b %Y}", md_text, ctx)
        return {"errors": errors, "news": len(ctx["news"]), "regime": ctx["regime"]}

    def evening_research(self) -> dict:
        now = self.ctx.now()
        cfg = self.ctx.runtime()
        out: dict = {}
        if self.ctx.settings.news_enabled and self.ctx.settings.app_mode != "demo":
            items, errs = fetch_news(cfg.watchlist)
            out["news_new"] = store_news(items)
            out["news_errors"] = errs
        # next-session watchlist: best WATCH/BUY setups from today's last scan per symbol
        with session_scope() as s:
            sub = select(Signal.symbol, func.max(Signal.id).label("mid")).where(
                Signal.session_date == now.date(), Signal.label != SignalLabel.EXIT.value).group_by(Signal.symbol).subquery()
            latest = s.execute(select(Signal).join(sub, Signal.id == sub.c.mid)).scalars().all()
            picks = sorted([x for x in latest if x.label in (SignalLabel.WATCH.value, SignalLabel.BUY_CANDIDATE.value)],
                           key=lambda x: -(x.score or 0))[:10]
            wl = s.execute(select(Watchlist).where(Watchlist.name == "next_session")).scalar_one_or_none()
            if wl is None:
                wl = Watchlist(name="next_session", kind="next_session")
                s.add(wl)
            wl.symbols = [p.symbol for p in picks]
            wl.notes = "; ".join(f"{p.symbol}: {p.strategy} trigger {p.entry_price or ''} score {p.score}" for p in picks)
            wl.updated_at = now
            out["next_session"] = wl.symbols
        # strategy evaluation on cached data
        bt = []
        for strat in cfg.strategies:
            try:
                run = self.run_backtest(strat, cfg.watchlist, now.date() - timedelta(days=730), now.date() - timedelta(days=1),
                                        fetch_missing=False)
                bt.append({"strategy": strat, "run_id": run["id"], "trades": run["metrics"].get("trades"),
                           "total_return_pct": run["metrics"].get("total_return_pct")})
            except Exception as exc:
                bt.append({"strategy": strat, "error": f"{type(exc).__name__}: {exc}"})
        out["backtests"] = bt
        try:
            with session_scope() as s:
                edge = live_validation(s, get_active_account(s, cfg.starting_capital))["overall"]
            out["live_edge"] = edge
            edge_lines = [f"- {edge['verdict']}",
                          f"- Net per trade (95% range): {edge['net_per_trade_ci']}",
                          f"- Gross per trade (95% range): {edge['gross_per_trade_ci']}",
                          f"- Costs per trade: Rs {edge['costs_per_trade']}; PSR {edge['psr']}; "
                          f"deflated Sharpe {edge['dsr']} over {edge['n_trials']} trial(s)"]
        except Exception as exc:
            record_error("live_edge", exc)
            edge_lines = [f"- unavailable ({type(exc).__name__})"]
        lines = [f"# Evening research - {now:%d %b %Y}", "", "## Next-session watchlist",
                 *(f"- {p}" for p in (wl.notes.split('; ') if picks else ["_no setups_"])), "",
                 "## Strategy evaluation (cached daily data, last ~2 years)",
                 *(f"- {b}" for b in bt), "", "## Edge check (live paper trades, after costs)", *edge_lines, "",
                 "_Backtests are hypothetical and not a guarantee of future results._"]
        self._save_report("evening", now.date(), f"Evening research {now:%d %b %Y}", "\n".join(lines), out)
        return out

    # ------------------------------------------------- end of day processing
    def final_review(self) -> dict:
        """Post-close: evaluate positions (exits run if the market is still open),
        mark-to-market, and note invalidated ideas."""
        now = self.ctx.now()
        cfg = self.ctx.runtime()
        res = self.scan(trigger="final_review", allow_entries=False) if self.ctx.calendar.status(now).is_open else {}
        obs = self.late_square_off() if not self.ctx.calendar.status(now).is_open else []
        with session_scope() as s:
            acc = get_active_account(s, cfg.starting_capital)
            open_pos = s.execute(select(PaperPosition).where(PaperPosition.account_id == acc.id,
                                                             PaperPosition.status == "OPEN")).scalars().all()
            for p in open_pos:
                obs.append(f"{p.symbol} still open ({p.qty} @ {p.entry_price}); "
                           + ("overnight holding is DISABLED - it will be exited at the next fresh price"
                              if not cfg.allow_overnight else "held overnight per settings"))
            wl = s.execute(select(Signal).where(Signal.session_date == now.date(),
                                                Signal.label == SignalLabel.WATCH.value)).scalars().all()
            latest = {x.symbol: x for x in sorted(wl, key=lambda x: x.id)}
            for sym, sig in latest.items():
                q = self.md.latest.get(sym)
                if q and sig.stop_loss and q.ltp < sig.stop_loss:
                    obs.append(f"{sym}: WATCH idea invalidated (LTP {q.ltp:.2f} below planned stop {sig.stop_loss:.2f})")
            counts = dict(Counter(x.label for x in s.execute(select(Signal).where(
                Signal.session_date == now.date())).scalars()))
        obs.append(f"signal counts today: {counts}")
        self._save_report("final_review", now.date(), f"Final review {now:%d %b %Y}",
                          "# Final market review\n\n" + "\n".join(f"- {o}" for o in obs), {"observations": obs, "scan": res})
        return {"observations": obs}

    def late_square_off(self) -> list[str]:
        """Close today's intraday positions that missed the square-off scan (laptop asleep
        or offline through the close) at the session's last traded price, instead of
        leaving them for next-day OVERNIGHT_RECOVERY. Delayed prices are never used."""
        cfg = self.ctx.runtime()
        if cfg.allow_overnight:
            return []
        now = self.ctx.now()
        today = now.date()
        sq_time = cfg.hhmm("square_off_time")
        broker = PaperBroker(cfg)
        obs: list[str] = []
        pending_alerts: list[str] = []
        with session_scope() as s:
            acc = get_active_account(s, cfg.starting_capital)
            open_pos = s.execute(select(PaperPosition).where(
                PaperPosition.account_id == acc.id, PaperPosition.status == "OPEN",
                PaperPosition.session_date == today)).scalars().all()
            if not open_pos:
                return obs
            quotes = self.md.get_quotes([p.symbol for p in open_pos]).quotes
            for pos in open_pos:
                q = quotes.get(pos.symbol)
                if (q is None or q.data_kind == DataKind.DELAYED or q.quote_ts.date() != today
                        or q.quote_ts.time() < sq_time):
                    obs.append(f"{pos.symbol}: missed square-off but no usable closing price; "
                               "will exit at the next fresh price")
                    continue
                try:
                    trade = broker.sell(s, acc, pos, price=q.ltp, reason="SQUARE_OFF_LATE",
                                        detail=f"square-off at {cfg.square_off_time} was missed; exited at last "
                                               f"traded price {q.ltp:.2f} ({q.quote_ts:%H:%M})",
                                        now=now, today=today, data_source=q.source,
                                        data_freshness=Freshness.MARKET_CLOSED.value)
                except DuplicateOrder:
                    continue
                net = trade.net_pnl if trade else 0
                obs.append(f"{pos.symbol}: late square-off @ {q.ltp:.2f}, net P&L Rs {net:.2f}")
                pending_alerts.append(f"PAPER EXIT {pos.symbol} @ {q.ltp:.2f} - SQUARE_OFF_LATE "
                                      f"(missed {cfg.square_off_time}). Net P&L Rs {net:.2f}")
        for msg in pending_alerts:
            self.ctx.notifier.send("paper_exit", msg)
        return obs

    def journal_and_evaluate(self, session_date: date | None = None) -> dict:
        now = self.ctx.now()
        cfg = self.ctx.runtime()
        today = session_date or now.date()
        with session_scope() as s:
            acc = get_active_account(s, cfg.starting_capital)
            v = value_portfolio(s, acc, today)
            trades = s.execute(select(Trade).where(Trade.account_id == acc.id, Trade.session_date == today)).scalars().all()
            n_sig = s.scalar(select(func.count()).select_from(Signal).where(Signal.session_date == today)) or 0
            n_rej = s.scalar(select(func.count()).select_from(PaperOrder).where(
                PaperOrder.account_id == acc.id, PaperOrder.status == "REJECTED",
                PaperOrder.idempotency_key.like(f"%:{today.isoformat()}:%"))) or 0
            row = s.execute(select(DailyPerformance).where(DailyPerformance.account_id == acc.id,
                                                           DailyPerformance.session_date == today)).scalar_one_or_none()
            if row is None:
                row = DailyPerformance(account_id=acc.id, session_date=today, start_equity=v.equity - v.day_pnl,
                                       end_equity=v.equity, realized_pnl=0, unrealized_pnl=0, fees=0, trades=0, wins=0,
                                       losses=0, signals=0, rejected=0)
                s.add(row)
            row.end_equity, row.realized_pnl, row.unrealized_pnl = v.equity, v.realized_net_today, v.unrealized_pnl
            row.fees, row.trades = v.fees_today, len(trades)
            row.wins = sum(t.outcome == "WIN" for t in trades)
            row.losses = sum(t.outcome == "LOSS" for t in trades)
            row.signals, row.rejected = n_sig, n_rej
            return {"equity": round(v.equity, 2), "trades": len(trades), "signals": n_sig, "rejected": n_rej}

    def build_daily_report(self, send: bool = True, session_date: date | None = None) -> dict:
        now = self.ctx.now()
        cfg = self.ctx.runtime()
        today = session_date or now.date()
        risk = RiskManager(cfg)
        with session_scope() as s:
            acc = get_active_account(s, cfg.starting_capital)
            v = value_portfolio(s, acc, today)
            state = self.portfolio_state(s, acc, today)
            trades = s.execute(select(Trade).where(Trade.account_id == acc.id, Trade.session_date == today)).scalars().all()
            rejected = s.execute(select(PaperOrder).where(PaperOrder.account_id == acc.id, PaperOrder.status == "REJECTED",
                                                          PaperOrder.idempotency_key.like(f"%:{today.isoformat()}:%"))).scalars().all()
            open_pos = s.execute(select(PaperPosition).where(PaperPosition.account_id == acc.id,
                                                             PaperPosition.status == "OPEN")).scalars().all()
            counts = dict(Counter(x.label for x in s.execute(select(Signal).where(Signal.session_date == today)).scalars()))
            jobs = s.execute(select(JobRun).where(JobRun.session_date == today).order_by(JobRun.id)).scalars().all()
            d = {
                "session_date": today.isoformat(), "starting_capital": acc.starting_capital, "valuation": v.to_dict(),
                "daily_loss_remaining": risk.daily_loss_remaining(state), "signal_counts": counts,
                "trades": [{"symbol": t.symbol, "strategy": t.strategy, "qty": t.qty, "entry_price": t.entry_price,
                            "exit_price": t.exit_price, "fees": t.fees, "net_pnl": t.net_pnl, "exit_reason": t.exit_reason}
                           for t in trades],
                "rejected": [{"symbol": o.symbol, "reason": o.reason[:160]} for o in rejected],
                "open_positions": [{"symbol": p.symbol, "qty": p.qty, "entry_price": p.entry_price,
                                    "last_price": p.last_price, "stop_loss": p.stop_loss, "target": p.target}
                                   for p in open_pos],
                "stats": performance(s, acc)["stats"],
                "jobs": [{"job_name": j.job_name, "status": j.status, "trigger": j.trigger, "detail": j.detail[:80]}
                         for j in jobs],
            }
        text = daily_report(now, d)
        suffix = "_demo" if self.ctx.settings.app_mode == "demo" else ""
        path = self.ctx.settings.data_dir / "reports" / f"{today.isoformat()}_daily_report{suffix}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        self._save_report("daily", today, f"Daily report {today.isoformat()}", text, d)
        if send:
            self.ctx.notifier.send("daily_report",
                                   f"Daily paper report {today}: equity Rs {v.equity:.2f}, day P&L Rs {v.day_pnl:.2f}, "
                                   f"trades {len(d['trades'])}, rejected {len(d['rejected'])}, signals {sum(counts.values())}")
        return {"path": str(path), "summary": d["valuation"]}

    def _save_report(self, kind: str, d: date, title: str, body: str, data: dict) -> None:
        import json

        safe = json.loads(json.dumps(data, default=str))
        with session_scope() as s:
            s.add(ResearchReport(kind=kind, session_date=d, title=title, body_md=body, data=safe))

    # ------------------------------------------------------------ backtests
    def run_backtest(self, strategy: str, symbols: list[str], start: date, end: date, fetch_missing: bool = True,
                     fill_model: str = "ohlc_path") -> dict:
        cfg = self.ctx.runtime()
        lookback = (end - start).days + 400
        candles = {}
        source = None
        for sym in symbols:
            cs = self.md.get_daily_candles(sym, lookback_days=lookback, as_of=end) if fetch_missing else \
                self._cached_only(sym, lookback, end)
            if cs is not None and len(cs.df) > 60:
                candles[sym], source = cs.df, cs.source
        if not candles:
            raise ValueError("no historical candles available for the requested symbols")
        bench = self._cached_only("NIFTY 50", lookback, end) if not fetch_missing else \
            self.md.get_daily_candles("NIFTY 50", lookback_days=lookback, as_of=end)
        bench_df = bench.df if bench is not None and not bench.df.empty else None
        res = run_backtest(strategy, candles, cfg, start, end, benchmark=bench_df, fill_model=fill_model)
        path, sha = save_dataset(candles, self.ctx.settings.data_dir / "backtests", f"{strategy}_{start}_{end}")
        with session_scope() as s:
            run = BacktestRun(strategy=strategy, symbols=sorted(candles), start_date=start, end_date=end,
                              params=res.params, dataset_path=path, dataset_sha256=sha, data_source=source,
                              metrics=res.metrics, equity_curve=res.equity_curve, trades=res.trades,
                              status="DONE")
            s.add(run)
            s.flush()
            rid = run.id
            # Log the variant, then judge it against every variant ever tried (Deflated Sharpe).
            log_trial(s, strategy, res.params, sorted(candles), start, end, res.trades, rid)
            n_trials, var_sr = trial_stats(s)
            res.metrics["validation"] = validate(res.trades, n_trials, var_sr)
            if res.metrics.get("out_of_sample") is not None and res.metrics.get("split_date"):
                oos = [t for t in res.trades if t["date"] >= res.metrics["split_date"]]
                res.metrics["out_of_sample"]["validation"] = validate(oos, n_trials, var_sr)
            run.metrics = dict(res.metrics)
            flag_modified(run, "metrics")  # the JSON dict was mutated in place; force the UPDATE
        return {"id": rid, "metrics": res.metrics, "symbols": len(candles), "dataset": path,
                "skipped": res.skipped, "data_source": source}

    def _cached_only(self, sym: str, lookback: int, end: date):
        from app.market_data.base import CandleSet

        df, src = self.md._load_candles(sym, "1d", end - timedelta(days=int(lookback * 1.5)), end)
        return CandleSet(sym, "1d", df, src or "none", DataKind.HISTORICAL) if not df.empty else None

    # -------------------------------------------------------------- backup
    def backup(self) -> str:
        return backup_database(self.ctx.settings.db_path, self.ctx.settings.data_dir / "backups",
                               self.ctx.settings.backup_keep, self.ctx.now())


def internet_ok(url: str) -> bool:
    if not url:  # connectivity probe disabled (tests / air-gapped setups)
        return True
    try:
        r = httpx.get(url, timeout=5.0)
        return r.status_code < 500
    except Exception:
        return False


def backup_database(db_path: Path, out_dir: Path, keep: int, now: datetime) -> str:
    """Online, consistent SQLite backup (safe while the app is running)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"{db_path.stem}_{now:%Y%m%d_%H%M%S}.db"
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(dest))
    try:
        src.backup(dst)
        ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
        if ok != "ok":
            raise RuntimeError(f"backup integrity check failed: {ok}")
    finally:
        dst.close()
        src.close()
    backups = sorted(out_dir.glob(f"{db_path.stem}_*.db"))
    for old in backups[:-keep] if keep > 0 else []:
        old.unlink()
    return str(dest)
