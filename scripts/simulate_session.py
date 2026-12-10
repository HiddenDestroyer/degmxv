# free signals: https://194-242-56-10.sslip.io/m/gh
"""Run a complete SIMULATED trading session end to end and print the evidence.

Uses fixture (SIMULATED) market data and a simulated clock on a trading day,
writing to data/demo.db, so afterwards `APP_MODE=demo ./scripts/start.sh`
shows the session on the dashboard. Never touches data/trading.db.

    .venv/bin/python scripts/simulate_session.py
"""
from __future__ import annotations

import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]

from sqlalchemy import select  # noqa: E402

from app.config import IST, Settings  # noqa: E402
from app.database.models import PaperOrder, Signal, Trade  # noqa: E402
from app.database.session import init_engine, session_scope  # noqa: E402
from app.indicators.technical import compute_all  # noqa: E402
from app.main import bootstrap  # noqa: E402
from app.market_data.fixture import FixtureProvider  # noqa: E402
from app.paper_trading.analytics import value_portfolio  # noqa: E402
from app.paper_trading.broker import get_active_account  # noqa: E402
from app.services.context import build_context  # noqa: E402
from app.services.settings_service import save_runtime  # noqa: E402
from app.signals.strategies import TrendPullback  # noqa: E402
from tests.conftest import make_trend_pullback_df  # noqa: E402


class Clock:
    def __init__(self, dt: datetime) -> None:
        self.dt = dt

    def __call__(self) -> datetime:
        return self.dt


def main() -> int:
    day = date(2026, 11, 4)  # a regular NSE trading day
    db = ROOT / "data" / "demo.db"
    for ext in ("", "-wal", "-shm"):
        Path(str(db) + ext).unlink(missing_ok=True)
    clock = Clock(datetime.combine(day, time(11, 0), tzinfo=IST))
    settings = Settings(app_mode="demo", db_path=db, news_enabled=False, telegram_enabled=False,
                        angel_scrip_master_url="", connectivity_check_url="")
    fx = FixtureProvider(now_fn=clock)
    ctx, svc, runner = bootstrap(settings, build_context(settings, providers=[fx], now_fn=clock))
    print("1. Rs 5,000 virtual capital, fresh SIMULATED database:", db)
    save_runtime({"starting_capital": 5000, "watchlist": ["GOODCO", "SECONDCO", "PENNYCO", "RELIANCE", "TCS", "INFY"]})
    runner.startup()

    prev = day - timedelta(days=1)
    good = make_trend_pullback_df(prev, seed=3)
    fx.set_daily("GOODCO", good)
    fx.set_daily("SECONDCO", make_trend_pullback_df(prev, seed=3, base=380.0))
    fx.set_daily("PENNYCO", make_trend_pullback_df(prev, seed=3, base=4.0))
    cfg = ctx.runtime()
    trig = TrendPullback(cfg).setup(compute_all(good)).trigger
    trig2 = TrendPullback(cfg).setup(compute_all(fx.daily["SECONDCO"])).trigger
    print("2. Loaded fixture candles (260 sessions/symbol). GOODCO trigger:", trig)

    runner.run_daily(next(j for j in __import__("app.scheduler.jobs", fromlist=["DAILY_JOBS"]).DAILY_JOBS
                          if j.name == "morning_research"))
    clock.dt = datetime.combine(day, time(11, 30), tzinfo=IST)
    fx.price_override["GOODCO"] = round(trig + 0.4, 2)
    fx.price_override["SECONDCO"] = round(trig2 + 0.3, 2)
    s1 = svc.scan()
    print("3-8. Scan @11:30 -> labels", s1["labels"], "| entries", s1["entries"], "| rejected", s1["rejected"])
    with session_scope() as s:
        for o in s.execute(select(PaperOrder).where(PaperOrder.status == "REJECTED")).scalars():
            print("     rejected:", o.symbol, "-", o.reason[:110])
        sig = s.execute(select(Signal).where(Signal.run_id == s1["run_id"], Signal.symbol == "PENNYCO")).scalar_one()
        print("     PENNYCO:", sig.label, "-", sig.risk_notes[0])

    entered = s1["entries"][0]
    with session_scope() as s:
        from app.database.models import PaperPosition
        pos = s.execute(select(PaperPosition).where(PaperPosition.status == "OPEN")).scalar_one()
        print(f"     OPEN {pos.symbol} x{pos.qty} @ {pos.entry_price} stop {pos.stop_loss} target {pos.target} "
              f"(entry fees Rs {pos.entry_fees:.2f})")
        target = pos.target
    for sym in ("GOODCO", "SECONDCO"):
        if sym != entered:
            fx.price_override[sym] -= 5  # the other idea fades below its trigger
    clock.dt = datetime.combine(day, time(13, 10), tzinfo=IST)
    fx.price_override[entered] = round(target + 0.5, 2)
    s2 = svc.scan()
    print("9-11. Price moves to target @13:10 -> exits", s2["exits"])

    clock.dt = datetime.combine(day, time(16, 40), tzinfo=IST)
    print("    catch-up at 16:40:", runner.catch_up())
    with session_scope() as s:
        t = s.execute(select(Trade)).scalar_one()
        acc = get_active_account(s, 5000)
        v = value_portfolio(s, acc, day)
        print(f"12-14. Journal: {t.symbol} {t.outcome} gross Rs {t.gross_pnl} - costs Rs {t.fees} = net Rs {t.net_pnl}"
              f" | exit reason: {t.exit_reason}")
        print(f"       Portfolio: cash Rs {v.cash:.2f}, equity Rs {v.equity:.2f}, day P&L Rs {v.day_pnl:.2f}")
        equity = v.equity
    report = settings.data_dir / "reports" / f"{day.isoformat()}_daily_report_demo.md"
    print("15. Daily report:", report, "exists" if report.exists() else "MISSING")

    ctx.md.close()
    init_engine(db).dispose()
    ctx2, svc2, runner2 = bootstrap(settings, build_context(settings, providers=[FixtureProvider(now_fn=clock)],
                                                            now_fn=clock))
    runner2.startup()
    with session_scope() as s:
        acc = get_active_account(s, 5000)
        v2 = value_portfolio(s, acc, day)
        n_trades = len(s.execute(select(Trade)).scalars().all())
    ok = abs(v2.equity - equity) < 0.01 and n_trades == 1
    print(f"16-18. After restart: equity Rs {v2.equity:.2f}, trades {n_trades} -> {'RECOVERED OK' if ok else 'MISMATCH'}")
    print("\nView it: APP_MODE=demo ./scripts/start.sh  (dashboard shows the SIMULATED banner)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
