"""Dashboard API through FastAPI's TestClient (real app, fixture data, temp DB)."""
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.market_data.fixture import FixtureProvider
from app.services.context import build_context
from app.database.session import init_engine, run_migrations


@pytest.fixture
def client(settings, clock):
    settings = settings.model_copy(update={"dashboard_token": "t0ken-for-tests"})
    run_migrations(settings.db_path)
    init_engine(settings.db_path)
    ctx = build_context(settings, providers=[FixtureProvider(now_fn=clock)], now_fn=clock)
    app = create_app(settings, ctx=ctx, start_scheduler=False)
    with TestClient(app) as c:
        c.headers["Authorization"] = "Bearer t0ken-for-tests"
        yield c


def test_auth_required(client):
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/overview", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/overview", headers={"Authorization": ""}).status_code == 401
    assert client.get("/api/auth/required").json() == {"required": True}


def test_dashboard_served_with_security_headers(client):
    r = client.get("/")
    assert r.status_code == 200 and "Stock Research Agent" in r.text
    assert r.headers["X-Frame-Options"] == "DENY" and "default-src 'self'" in r.headers["Content-Security-Policy"]
    assert client.get("/static/app.js").status_code == 200


def test_scan_and_all_read_endpoints(client):
    r = client.post("/api/jobs/scan/run").json()
    assert r["status"] == "SUCCESS" and sum(r["result"]["labels"].values()) == 50
    for path in ["/api/overview", "/api/market", "/api/scanner", "/api/signals", "/api/recommendations", "/api/portfolio",
                 "/api/journal", "/api/backtests", "/api/system", "/api/settings", "/api/reports", "/api/news",
                 "/api/definitions", "/api/events"]:
        resp = client.get(path)
        assert resp.status_code == 200, (path, resp.text)
    sc = client.get("/api/scanner").json()
    sid = sc["rows"][0]["id"]
    d = client.get(f"/api/signals/{sid}").json()
    assert {"bullish", "bearish", "invalidation", "score_breakdown", "entry_trigger"} <= set(d)
    ov = client.get("/api/overview").json()
    assert ov["simulated_data"] is True and ov["starting_capital"] == 5000


def test_settings_roundtrip_and_validation(client):
    r = client.put("/api/settings", json={"max_daily_loss_inr": 40, "watchlist": ["SBIN", "TCS"]})
    assert r.status_code == 200 and r.json()["runtime"]["max_daily_loss_inr"] == 40
    assert client.get("/api/settings").json()["runtime"]["watchlist"] == ["SBIN", "TCS"]
    assert client.put("/api/settings", json={"risk_per_trade_pct": 50}).status_code == 422
    assert client.put("/api/settings", json={"nonsense": 1}).status_code == 422
    assert client.put("/api/settings", json={"fees": {"gst_pct": 18.0}}).status_code == 200
    s = client.get("/api/settings").json()
    assert "angel_api_key" not in str(s) and "t0ken-for-tests" not in str(s)


def test_jobs_reports_backtest_and_journal(client):
    for job in ["morning_research", "final_review", "journal", "daily_report", "backup", "evening_research"]:
        assert client.post(f"/api/jobs/{job}/run").json()["status"] in ("SUCCESS", "SKIPPED"), job
    assert client.post("/api/jobs/rm_rf/run").status_code == 422
    reps = client.get("/api/reports").json()["rows"]
    assert {r["kind"] for r in reps} >= {"morning", "daily", "evening", "final_review"}
    body = client.get(f"/api/reports/{reps[0]['id']}").json()["body_md"]
    assert body.startswith("#")
    bt = client.post("/api/backtests", json={"strategy": "breakout_20d", "start": "2025-11-01", "end": "2026-10-30",
                                             "symbols": ["RELIANCE", "TCS", "SBIN"]})
    assert bt.status_code == 200, bt.text
    run = client.get(f"/api/backtests/{bt.json()['id']}").json()
    assert run["dataset_sha256"] and "out_of_sample" in run["metrics"] and "benchmark" in run["metrics"]
    assert client.post("/api/backtests", json={"strategy": "nope", "start": "2025-01-01", "end": "2025-02-01"}).status_code == 422
    assert client.patch("/api/journal/999", json={"notes": "x"}).status_code == 404


def test_account_reset_and_notification_test(client):
    assert client.post("/api/account/reset", json={"starting_capital": 7000, "confirm": False}).status_code == 422
    r = client.post("/api/account/reset", json={"starting_capital": 7000, "confirm": True})
    assert r.status_code == 200
    assert client.get("/api/portfolio").json()["account"]["starting_capital"] == 7000
    assert client.post("/api/notifications/test").json()["status"] == "SKIPPED"


def test_backtests_log_trials_and_edge_check(client):
    body = {"strategy": "breakout_20d", "start": "2025-11-01", "end": "2026-10-30", "symbols": ["RELIANCE", "TCS"]}
    a = client.post("/api/backtests", json=body).json()
    v = a["metrics"]["validation"]
    for k in ("psr", "dsr", "n_trials", "net_per_trade_ci", "monte_carlo", "verdict", "min_track_record_trades"):
        assert k in v
    assert v["n_trials"] == 1
    client.post("/api/backtests", json=body)  # same variant again: still one trial
    tp = client.post("/api/backtests", json=dict(body, strategy="trend_pullback")).json()
    assert tp["metrics"]["validation"]["n_trials"] == 2  # a different variant counts
    from sqlalchemy import func, select

    from app.database.models import Trial
    from app.database.session import session_scope
    with session_scope() as s:
        assert s.scalar(select(func.count(Trial.id))) == 3
    stored = client.get(f"/api/backtests/{a['id']}").json()["metrics"]
    assert "validation" in stored
    live = client.get("/api/validation").json()
    assert live["overall"]["verdict"].startswith("NO TRADES") and live["overall"]["n_trials"] == 2
