# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Scheduler with persistent, idempotent job records and missed-schedule recovery.

Daily schedule (Asia/Kolkata, trading days only), designed for a laptop that is
usually on from ~11:00 to ~17:30:

  job               scheduled  catch-up allowed until
  morning_research  11:05      15:30   (later: evening research covers it)
  market_monitor    every N min while 09:15-15:30 (no catch-up: missed live
                    observations are never back-filled)
  final_review      15:35      23:59   (also closes intraday positions that
                                        missed the 15:15 square-off)
  journal           16:05      23:59
  daily_report      16:35      23:59
  backup            16:45      23:59
  evening_research  17:05      23:59

A daily job's run_key is "<job>:<session date>"; SUCCESS/SKIPPED runs are never
repeated, FAILED/INTERRUPTED ones are retried (max 3 attempts). Jobs found in
RUNNING state at startup were cut off by a crash/shutdown and are marked
INTERRUPTED. On startup the app runs, in order, every missed daily job whose
catch-up window is still open. Reports for a previous session that never got
one are generated on the next startup. A one-minute heartbeat detects a jump
in wall-clock time (laptop resumed from suspend) and runs the same catch-up,
because APScheduler drops jobs missed by more than its misfire grace time.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Callable

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select, update

from app.config import IST
from app.database.models import JobRun, Signal
from app.database.session import session_scope
from app.services.context import AppContext
from app.services.settings_service import record_error, record_event
from app.services.trading_service import TradingService

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
RESUME_GAP_SECONDS = 180  # heartbeat runs every 60 s; a larger gap means the machine was asleep


@dataclass(frozen=True)
class DailyJob:
    name: str
    at: time
    catchup_until: time
    title: str


DAILY_JOBS: list[DailyJob] = [
    DailyJob("morning_research", time(11, 5), time(15, 30), "Morning catch-up research"),
    DailyJob("final_review", time(15, 35), time(23, 59), "Final market review"),
    DailyJob("journal", time(16, 5), time(23, 59), "Trade journal & evaluation"),
    DailyJob("daily_report", time(16, 35), time(23, 59), "Daily report"),
    DailyJob("backup", time(16, 45), time(23, 59), "Database backup"),
    DailyJob("evening_research", time(17, 5), time(23, 59), "Evening research"),
]


class JobRunner:
    def __init__(self, ctx: AppContext, service: TradingService) -> None:
        self.ctx = ctx
        self.svc = service
        self.lock = threading.RLock()  # serialises all trading work
        self.scheduler: BackgroundScheduler | None = None
        self._fail_streak = 0
        self._next_data_attempt: datetime | None = None
        self._last_beat: datetime | None = None
        self.started = False

    # ------------------------------------------------------------- records
    def _begin(self, name: str, run_key: str, session_date: date, trigger: str) -> int | None:
        """Create/claim a JobRun. Returns its id, or None if it must not run."""
        with session_scope() as s:
            row = s.execute(select(JobRun).where(JobRun.run_key == run_key)).scalar_one_or_none()
            if row is None:
                row = JobRun(job_name=name, run_key=run_key, session_date=session_date, status="RUNNING",
                             trigger=trigger, started_at=self.ctx.now())
                s.add(row)
                s.flush()
                return row.id
            if row.status in ("SUCCESS", "SKIPPED", "RUNNING"):
                return None
            if row.attempts >= MAX_ATTEMPTS:
                return None
            row.status, row.trigger, row.started_at, row.finished_at = "RUNNING", trigger, self.ctx.now(), None
            row.attempts += 1
            return row.id

    def _finish(self, job_id: int, status: str, detail: str) -> None:
        with session_scope() as s:
            row = s.get(JobRun, job_id)
            row.status, row.finished_at, row.detail = status, self.ctx.now(), detail[:4000]

    def run(self, name: str, fn: Callable[[], object], run_key: str, session_date: date, trigger: str = "schedule",
            force: bool = False) -> str:
        with self.lock:
            if force:
                run_key = f"{run_key}:manual:{self.ctx.now():%H%M%S}"
            job_id = self._begin(name, run_key, session_date, trigger)
            if job_id is None:
                return "ALREADY_DONE"
            try:
                result = fn()
                status = "SKIPPED" if isinstance(result, dict) and result.get("skipped") else "SUCCESS"
                self._finish(job_id, status, _short(result))
                return status
            except Exception as exc:
                self._finish(job_id, "FAILED", f"{type(exc).__name__}: {exc}")
                record_error(f"job:{name}", exc)
                self.ctx.notifier.send("app_failure", f"Job {name} failed: {type(exc).__name__}")
                return "FAILED"

    # ---------------------------------------------------------------- jobs
    def _daily_fn(self, name: str, catchup: bool, session_date: date) -> Callable[[], object]:
        svc = self.svc
        if name == "morning_research":
            def fn():
                note = None
                now = self.ctx.now()
                if catchup:
                    note = (f"Catch-up run: the app started at {now:%H:%M} IST. Live market observations before this "
                            f"time were NOT captured; prices below are current or historical as labelled.")
                return svc.morning_research(missed_note=note)
            return fn
        return {
            "final_review": svc.final_review,
            "journal": lambda: svc.journal_and_evaluate(session_date),
            "daily_report": lambda: svc.build_daily_report(session_date=session_date),
            "backup": lambda: {"path": svc.backup()},
            "evening_research": svc.evening_research,
        }[name]

    def run_daily(self, job: DailyJob, trigger: str = "schedule", session_date: date | None = None,
                  force: bool = False) -> str:
        now = self.ctx.now()
        d = session_date or now.date()
        if not self.ctx.calendar.is_trading_day(d):
            return "NOT_TRADING_DAY"
        return self.run(job.name, self._daily_fn(job.name, trigger == "catchup", d), f"{job.name}:{d.isoformat()}",
                        d, trigger, force)

    def monitor_tick(self, trigger: str = "schedule") -> str:
        now = self.ctx.now()
        status = self.ctx.calendar.status(now)
        if not status.is_open and trigger == "schedule":
            return "MARKET_CLOSED"
        if self._next_data_attempt and now < self._next_data_attempt and trigger == "schedule":
            return "BACKOFF"
        interval = self.ctx.runtime().monitoring_interval_min
        slot = (now.hour * 60 + now.minute) // interval * interval
        key = f"market_monitor:{now.date().isoformat()}:{slot // 60:02d}{slot % 60:02d}"
        result: dict = {}

        def fn():
            nonlocal result
            result = self.svc.scan(trigger=trigger)
            return result

        out = self.run("market_monitor", fn, key, now.date(), trigger, force=trigger == "manual")
        # Exponential backoff (2, 4, 8 ... 60 min) while no provider returns usable data.
        labels = result.get("labels", {}) if result else {}
        got_data = any(k != "DATA UNAVAILABLE" for k in labels)
        if result and not got_data:
            self._fail_streak += 1
            delay = min(60, 2 ** self._fail_streak)
            self._next_data_attempt = now + timedelta(minutes=delay)
            record_event("data_backoff", f"no usable market data; next attempt in {delay} min", "WARNING")
        elif result:
            if self._fail_streak:
                record_event("data_recovered", "market data available again")
            self._fail_streak, self._next_data_attempt = 0, None
        return out

    # ------------------------------------------------------------ recovery
    def mark_interrupted(self) -> int:
        with session_scope() as s:
            res = s.execute(update(JobRun).where(JobRun.status == "RUNNING")
                            .values(status="INTERRUPTED", finished_at=self.ctx.now(),
                                    detail="interrupted by shutdown/crash; eligible for retry"))
            n = res.rowcount or 0
        self._interrupted_total = getattr(self, "_interrupted_total", 0) + n
        return n

    def catch_up(self) -> list[tuple[str, str]]:
        """Run missed jobs for today (within their windows) and missing end-of-day
        work for the previous session."""
        now = self.ctx.now()
        done: list[tuple[str, str]] = []
        cal = self.ctx.calendar
        prev = cal.previous_trading_day(now.date())
        with session_scope() as s:
            prev_active = s.execute(select(Signal.id).where(Signal.session_date == prev).limit(1)).first() is not None
        if prev_active:
            for job in DAILY_JOBS:
                if job.name in ("journal", "daily_report"):
                    done.append((f"{job.name}@{prev}", self.run_daily(job, "catchup", session_date=prev)))
        if cal.is_trading_day(now.date()):
            for job in DAILY_JOBS:
                if job.at <= now.time() <= job.catchup_until:
                    done.append((job.name, self.run_daily(job, "catchup")))
        return done

    # ------------------------------------------------------------ lifecycle
    def startup(self) -> dict:
        self.mark_interrupted()
        interrupted = self._interrupted_total  # includes jobs marked before the API came up
        now = self.ctx.now()
        checks: dict = {}

        def fn():
            nonlocal checks
            checks = self.svc.startup_checks()
            return checks

        self.run("startup", fn, f"startup:{now:%Y%m%d%H%M%S%f}", now.date(), "startup")
        msg = f"application started at {now:%Y-%m-%d %H:%M} IST; {interrupted} interrupted job(s) recovered"
        record_event("startup", msg, data={"interrupted": interrupted})
        if interrupted or checks.get("open_positions"):
            self.ctx.notifier.send("recovery", msg + f"; open paper positions: {checks.get('open_positions')}")
        return {"checks": checks, "interrupted": interrupted}

    def start(self, catch_up: bool = True, run_startup: bool = False) -> None:
        cfg = self.ctx.runtime()
        sch = BackgroundScheduler(timezone=IST, job_defaults={"coalesce": True, "max_instances": 1,
                                                              "misfire_grace_time": 300})
        for job in DAILY_JOBS:
            sch.add_job(self.run_daily, CronTrigger(day_of_week="mon-fri", hour=job.at.hour, minute=job.at.minute,
                                                    timezone=IST), args=[job], id=job.name, name=job.title)
        sch.add_job(self.monitor_tick, CronTrigger(day_of_week="mon-fri", hour="9-15",
                                                   minute=f"*/{cfg.monitoring_interval_min}", timezone=IST),
                    id="market_monitor", name="Market monitoring")
        sch.add_job(self.heartbeat, "interval", seconds=60, id="heartbeat", name="Resume-from-suspend check")
        sch.start()
        self.scheduler = sch
        self.ctx.scheduler = sch
        self.started = True
        if catch_up or run_startup:
            threading.Thread(target=self._initial_work, args=(run_startup, catch_up), name="catch-up",
                             daemon=True).start()

    def _initial_work(self, run_startup: bool = False, catch_up: bool = True) -> None:
        try:
            if run_startup:
                self.startup()
            if not catch_up:
                return
            self.catch_up()
            if self.ctx.calendar.status(self.ctx.now()).is_open:
                self.monitor_tick(trigger="catchup")
        except Exception as exc:
            record_error("catch_up", exc)

    def heartbeat(self) -> bool:
        """Returns True (and runs catch-up) when wall-clock time jumped since the last beat,
        i.e. the machine was suspended and missed scheduled jobs."""
        now = self.ctx.now()
        last, self._last_beat = self._last_beat, now
        if last is None or now - last < timedelta(seconds=RESUME_GAP_SECONDS):
            return False
        record_event("resume", f"clock jumped {last:%H:%M} -> {now:%H:%M} (suspend?); running catch-up", "WARNING")
        self._initial_work(catch_up=True)
        return True

    def reschedule_monitor(self, minutes: int) -> None:
        if self.scheduler:
            self.scheduler.reschedule_job("market_monitor", trigger=CronTrigger(
                day_of_week="mon-fri", hour="9-15", minute=f"*/{minutes}", timezone=IST))

    def shutdown(self) -> None:
        if self.scheduler and self.scheduler.running:
            self.scheduler.shutdown(wait=True)
        with self.lock:  # wait for any in-flight job
            pass
        record_event("shutdown", "application stopped gracefully")

    def status(self) -> dict:
        jobs = []
        if self.scheduler:
            for j in self.scheduler.get_jobs():
                jobs.append({"id": j.id, "name": j.name,
                             "next_run": j.next_run_time.isoformat(timespec="minutes") if j.next_run_time else None})
        with session_scope() as s:
            last = s.execute(select(JobRun).order_by(JobRun.id.desc()).limit(25)).scalars().all()
            last_ok = s.execute(select(JobRun).where(JobRun.status == "SUCCESS").order_by(JobRun.id.desc()).limit(1)).scalar_one_or_none()
            runs = [{"id": r.id, "job": r.job_name, "status": r.status, "trigger": r.trigger,
                     "started": r.started_at.astimezone(IST).isoformat(timespec="seconds"),
                     "finished": r.finished_at.astimezone(IST).isoformat(timespec="seconds") if r.finished_at else None,
                     "detail": r.detail[:200], "attempts": r.attempts} for r in last]
            last_success = {"job": last_ok.job_name, "at": last_ok.finished_at.astimezone(IST).isoformat(timespec="seconds")} \
                if last_ok and last_ok.finished_at else None
        return {"running": bool(self.scheduler and self.scheduler.running), "jobs": jobs, "recent_runs": runs,
                "last_success": last_success, "backoff_until": self._next_data_attempt.isoformat(timespec="seconds")
                if self._next_data_attempt else None}


def _short(result: object) -> str:
    if result is None:
        return ""
    text = str(result)
    return text[:500]

