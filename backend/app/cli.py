# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Command-line utilities: python -m app.cli <command>."""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from datetime import date
from pathlib import Path

from app.config import get_settings


def _boot():
    from app.main import bootstrap
    from app.utils.logging_setup import configure_logging

    s = get_settings()
    configure_logging(s.log_dir, "WARNING", s.secret_values())
    return bootstrap(s)


def cmd_init_db(_: argparse.Namespace) -> int:
    from app.database.session import init_engine, run_migrations

    s = get_settings()
    run_migrations(s.db_path)
    init_engine(s.db_path)
    print(f"database ready: {s.db_path}")
    return 0


def cmd_health(_: argparse.Namespace) -> int:
    import httpx

    s = get_settings()
    try:
        r = httpx.get(f"http://{s.host}:{s.port}/api/health", timeout=5)
        print(r.text)
        return 0 if r.status_code == 200 and r.json().get("status") == "ok" else 1
    except Exception as exc:
        print(f"unhealthy: {type(exc).__name__}: {exc}")
        return 1


def cmd_backup(_: argparse.Namespace) -> int:
    from app.services.trading_service import backup_database
    from app.utils.timeutils import now_ist

    s = get_settings()
    if not s.db_path.exists():
        print("no database to back up")
        return 1
    print(backup_database(s.db_path, s.data_dir / "backups", s.backup_keep, now_ist()))
    return 0


def cmd_restore(a: argparse.Namespace) -> int:
    """Restore a backup. Stop the service first (scripts/restore.sh does this)."""
    s = get_settings()
    src = Path(a.file)
    if not src.exists():
        print(f"backup not found: {src}")
        return 1
    con = sqlite3.connect(str(src))
    ok = con.execute("PRAGMA integrity_check").fetchone()[0]
    con.close()
    if ok != "ok":
        print(f"backup failed integrity check: {ok}")
        return 1
    if s.db_path.exists():
        keep = s.db_path.with_suffix(".before-restore.db")
        shutil.copy2(s.db_path, keep)
        print(f"current database saved as {keep}")
    for ext in ("-wal", "-shm"):
        Path(str(s.db_path) + ext).unlink(missing_ok=True)
    shutil.copy2(src, s.db_path)
    print(f"restored {src} -> {s.db_path}")
    return 0


def cmd_run_job(a: argparse.Namespace) -> int:
    from app.scheduler.jobs import DAILY_JOBS

    ctx, svc, runner = _boot()
    if a.name == "scan":
        print(json.dumps(svc.scan(trigger="manual"), indent=1, default=str))
    elif a.name == "startup_checks":
        print(json.dumps(svc.startup_checks(), indent=1, default=str))
    else:
        job = next((j for j in DAILY_JOBS if j.name == a.name), None)
        if not job:
            print(f"unknown job {a.name}")
            return 2
        print(runner.run_daily(job, trigger="manual", force=True))
    return 0


def cmd_backtest(a: argparse.Namespace) -> int:
    ctx, svc, _ = _boot()
    symbols = a.symbols.split(",") if a.symbols else ctx.runtime().watchlist
    res = svc.run_backtest(a.strategy, symbols, date.fromisoformat(a.start), date.fromisoformat(a.end),
                           fill_model=a.fill_model)
    print(json.dumps({k: res[k] for k in ("id", "symbols", "data_source", "dataset", "skipped")}, indent=1))
    print(json.dumps({k: v for k, v in res["metrics"].items() if k not in ("in_sample", "out_of_sample")}, indent=1, default=str))
    return 0


def cmd_check_auth(_: argparse.Namespace) -> int:
    ctx, _, _ = _boot()
    out = ctx.md.check_auth()
    print(json.dumps(out, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="app.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-db").set_defaults(fn=cmd_init_db)
    sub.add_parser("health").set_defaults(fn=cmd_health)
    sub.add_parser("backup").set_defaults(fn=cmd_backup)
    r = sub.add_parser("restore")
    r.add_argument("file")
    r.set_defaults(fn=cmd_restore)
    j = sub.add_parser("run-job")
    j.add_argument("name", help="scan | startup_checks | morning_research | final_review | journal | daily_report | backup | evening_research")
    j.set_defaults(fn=cmd_run_job)
    b = sub.add_parser("backtest")
    b.add_argument("--strategy", default="trend_pullback")
    b.add_argument("--start", required=True)
    b.add_argument("--end", required=True)
    b.add_argument("--symbols", default="")
    b.add_argument("--fill-model", default="ohlc_path", choices=["ohlc_path", "stop_first"])
    b.set_defaults(fn=cmd_backtest)
    sub.add_parser("check-auth").set_defaults(fn=cmd_check_auth)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
