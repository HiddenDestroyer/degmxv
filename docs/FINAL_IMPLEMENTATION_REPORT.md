# Final implementation report

Date: 2026-11-04 · Machine: Ubuntu **26.04.1** LTS (the brief said 24.04; it was inspected, not assumed), kernel 7.0, 8 CPUs, 14 GB RAM (about 3–5 GB free during development), Python 3.12.3 venv. The system Python 3.14 has no `venv` package, and installing it would need sudo.

## 1. What was built
This is a locally running NSE research and **paper-trading** application. It runs as a systemd user service, independent of Claude Code and VS Code.

- **Python backend:** FastAPI, SQLAlchemy 2 and SQLite (WAL mode, Alembic migrations), with an APScheduler daily schedule in IST and persistent job records with catch-up and crash recovery.
- **Market data:** adapters for Angel One SmartAPI (REST plus an optional WebSocket), OpenAlgo (optional), Yahoo (optional, DELAYED) and a fixture provider (SIMULATED, demo and tests only). Every value is labelled LIVE, DELAYED, HISTORICAL or SIMULATED with a freshness state.
- **Analysis:** deterministic indicators; a screener with 2 strategies; a transparent quality score; five precisely defined signal labels with bullish, bearish and invalidation reasoning; RSS news; and morning, final-review, daily and evening reports.
- **Risk and trading:** an independent risk manager; a cost-aware paper broker with idempotent orders and a database-level duplicate-position guard; a journal; and performance analytics (equity curve, drawdown, win rate, profit factor, R multiples).
- **Backtester:** reuses the exact live strategy, score, risk and cost code. It has two documented fill models, in-sample and out-of-sample split, a benchmark and reproducible saved datasets.
- **Dashboard:** vanilla JS with no build step and no CDNs, under a strict CSP and token authentication. It has 10 tabs with working controls.
- **Telegram:** optional, disabled until configured. Alerts are logged locally as SKIPPED until then.

## 2. Architecture
See `docs/OPEN_SOURCE_RESEARCH.md` §6 for the diagram and `docs/STRATEGY_AND_SIGNALS.md` for every rule, weight and definition. Layers:
1. Providers.
2. MarketDataService, which handles fail-over, freshness, the candle cache and snapshots.
3. Indicators.
4. Strategies and score, feeding the SignalEngine.
5. RiskManager.
6. PaperBroker, which writes to SQLite.
7. FastAPI and the dashboard on top.

The scheduler drives the daily jobs.

## 3. Open-source projects
Full findings, licences and reasons are in `docs/OPEN_SOURCE_RESEARCH.md`.

**Used as external HTTP contracts only (no code copied):**
- **Angel One SmartAPI:** proprietary documentation. The SDK has no licence file, so it is not used.
- **OpenAlgo:** AGPL-3.0, and optional.

**Ideas reimplemented:**
- KJStockScreener: screening rules.
- TradingAgents: the bull/bear thesis structure.
- ai-hedge-fund: a risk stage that cannot be overridden, and the cost-model structure.
- backtesting.py: the metrics, concepts only. Its AGPL licence means it was not imported.

**Rejected as dependencies:**
- TradingAgents, ai-hedge-fund and Hermes: they need LLM or paid APIs.
- Qlib and FinRL: heavy and US/CN-focused.
- indian-market-mcp: it scrapes NSE by impersonating a browser.

## 4. Not implemented or changed, and why

| Item | Status | Reason |
|---|---|---|
| Live order placement | Not implemented, by design | V1 is paper-only. `TRADING_MODE` accepts only `paper`. A code search finds no order endpoints. |
| NSE website or archive data (constituents, bhavcopy, announcements API) | Not used | NSE refuses non-browser clients. A probe that spoofed browser headers was blocked as bot-check circumvention, and the app will not impersonate a browser. Company news comes from public RSS feeds instead. |
| Sector index quotes without Angel One | Unavailable | Yahoo has no reliable sector-index symbols. Sectors work through Angel One, using index tokens from the scrip master. |
| Fundamental data | Not implemented | No free, reliable, licence-clean source was found. The report says it is unavailable rather than inventing values. |
| Optional LLM interpretation | Not implemented | It is optional in the brief and adds no safety value. The core is fully deterministic. |
| Dedicated system service account | Example only | It needs sudo. A ready unit file is provided as `deployment/systemd/*.system.service.example`. |
| Intraday-candle backtests | Not implemented | Backtests use daily bars with documented fill models. This is the largest modelling limitation (§9). |

## 5. Installation, URLs and commands
```bash
cd ~/trading-agent
./scripts/install.sh            # venv + pinned deps + .env (mode 600, random DASHBOARD_TOKEN) + DB migrations
./scripts/install_service.sh    # systemd --user unit "indian-stock-ai-agent": enabled + started
```
- **Dashboard:** http://127.0.0.1:8777/ The token is `DASHBOARD_TOKEN` in `.env`; you can also open `http://127.0.0.1:8777/#token=<token>` once.
- **systemd service name:** `indian-stock-ai-agent` (user unit, at `~/.config/systemd/user/`).

| Task | Command |
|---|---|
| Start, stop, restart, status | `systemctl --user start\|stop\|restart\|status indian-stock-ai-agent` |
| Logs | `journalctl --user -u indian-stock-ai-agent -f` · `logs/app.log` |
| Health | `./scripts/healthcheck.sh` |
| Tests | `.venv/bin/python -m pytest` |
| Deployment checks | `./scripts/deployment_check.sh` |
| Simulated full session | `.venv/bin/python scripts/simulate_session.py`, then `APP_MODE=demo ./scripts/start.sh` |
| Backup / restore | `./scripts/backup.sh` · `./scripts/restore.sh data/backups/<file>.db` |
| Update | `./scripts/update.sh` |

The service starts when you log in. To make it start at boot without a login, run `loginctl enable-linger $USER`; this may ask for your password, so it was not done.

## 6. Configuration requirements
| Variable(s) | Required? | Notes |
|---|---|---|
| `DASHBOARD_TOKEN` | Generated by install | Protects all `/api/*` routes except `/api/health` |
| `ANGEL_API_KEY`, `ANGEL_CLIENT_CODE`, `ANGEL_PIN`, `ANGEL_TOTP_SECRET` | Needed for LIVE data | `docs/ANGEL_ONE_SETUP.md` |
| `OPENALGO_URL`, `OPENALGO_API_KEY` | Optional | Only if you run OpenAlgo yourself |
| `YAHOO_ENABLED` | Default true | Free, unofficial, DELAYED fallback |
| `TELEGRAM_ENABLED`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Optional | `docs/TELEGRAM_SETUP.md` |

Everything else (risk limits, watchlist, intervals, fees, alert toggles) is set on the dashboard Settings page and stored in SQLite.

## 7. Test results
All tests were executed on this machine on 2026-11-04.

| Test | Result | Evidence or output |
|---|---|---|
| Unit tests: indicators (Wilder RSI matches the StockCharts reference within 0.1, causality proof), data normalisation, costs, risk sizing and 13 rejection cases, signals and labels, scoring, paper broker and P&L, duplicate prevention (idempotency key plus partial unique index), analytics, config and redaction, calendar, backtester (no look-ahead, reproducibility, fill models) | **65 passed** | `pytest tests/unit`: `65 passed in 5.81s` |
| Integration tests: Angel One adapter against a mock (login headers, TOTP, 50-symbol batching, candle chunking, AG8001 re-login, 403 rate-limit, network errors, no secrets in logs), OpenAlgo mock (multiquotes, fallback, history, ping and analyzer, no order paths), Yahoo 429 cooldown, provider fail-over, SQLite candle cache, freshness, scheduler idempotency, retries and catch-up (12:00 and 18:00 cases, holiday), Telegram (SKIPPED, SENT, FAILED with no token leak), RSS parse and XML-bomb rejection, all dashboard APIs with auth, settings validation, jobs, backtests, journal notes, account reset | **25 passed** | `pytest tests/integration`: `25 passed, 1 warning in 53.90s`. The warning is a Starlette TestClient deprecation notice. |
| End-to-end: full simulated session, with steps 1–18 asserted; overnight crash recovery | **2 passed** | `pytest tests/end_to_end`: `2 passed in 3.87s` |
| Failure tests: internet down (pause, exponential backoff, no trades, recovery), stale quotes, rate limiting then fail-over, expired auth, missing credentials, invalid candles, provider garbage, DB transaction rollback and corrupt-DB detection, job exception recorded and alerted, interrupted job marked and retried, duplicate execution, crash mid-job followed by the previous session's report | **12 passed** | `pytest tests/failure`: `12 passed in 8.34s` |
| **Full suite** | **105 passed, 0 failed** | `pytest`: `105 passed` (one RSS staleness/unescape test was added later). One intermittent failure seen early on was traced to a 30-second TOTP-window race in a test mock and fixed. Four further full runs were clean. |
| Deployment checks (systemd) | **17/17 passed** | `scripts/deployment_check.sh`, run three times. Checks: unit enabled; active; health; dashboard HTML and JS; 401 without token; scheduler with 7 jobs; **SIGKILL then automatic restart (new PID)**; DB persisted (28305 → 28306 rows); journald and JSON logs readable; no secrets in logs; backup; restore into a scratch DB; graceful stop with a shutdown event; start again. |
| Unattended scheduler run | **Passed** | The 16:45 `backup` and 17:05 `evening_research` jobs ran on schedule (trigger `schedule`). The 16:37 start ran the missed `final_review`, `journal` and `daily_report` as `catchup` and correctly skipped `morning_research`, whose window closes at 15:30. |
| Dashboard in a real browser | **Passed** | Headless Chrome rendered all 10 tabs with no script errors. This check found and fixed a formatter bug that had blanked numeric tables, and a UTC-vs-IST bug in the equity-curve axis. |
| Real market data (no broker credentials) | **Passed via Yahoo (DELAYED)** | A real scan of 50 NSE stocks completed with 0 errors. NIFTY 50 23,960.60 (+0.63%) and NIFTY BANK 55,913.60 (+0.67%), stamped 15:31 IST. Eight global markets loaded, and 154 RSS headlines were stored. Testing exposed that Yahoo's `previousClose` metadata was stale (it showed +2.22%), so the adapter now derives the previous close from the prior session's candles. |
| Real-data backtests | **Ran; strategies unprofitable** | See §8 |
| Angel One live integration | **Passed** (after credentials were added) | `check-auth`: authenticated, profile ok. A batched FULL quote returned NIFTY 50 23,960.60 (+0.63%, exchange time 16:08:10 IST), RELIANCE (token 2885), TCS and M&M (token 2031). RELIANCE daily and 5m candles loaded (74 five-minute bars, 09:15–15:25). A full 50-stock scan through the service took 3.3 s with all quotes from `angelone`. This found and fixed two bugs: daily bars stamped 00:00 IST (now normalised to 09:15, which avoids duplicate days in the cache) and index `avgPrice = 0` (now treated as an unknown VWAP). |
| OpenAlgo live integration | **PENDING: not run** | Not installed on this machine. Tested against mocks only. |
| Telegram live send | **Passed** (added after the first report) | The bot was configured for the public group @Ani_trading_update. The dashboard "Send test notification" call returned `SENT`. |
| Angel WebSocket live stream | **PENDING** | Credentials now work, but the stream only subscribes to a shortlist during market hours (09:15–15:30). It will first connect during the next session; check System → WebSocket. |

## 8. End-to-end simulation results
Output of `scripts/simulate_session.py`, using SIMULATED data and a simulated clock on 2026-11-04:

```
1. Rs 5,000 virtual capital, fresh SIMULATED database
3-8. Scan @11:30 -> {'BUY CANDIDATE': 2, 'NO TRADE': 3, 'WATCH': 1} | entries ['GOODCO'] | rejected ['SECONDCO']
     rejected: SECONDCO - maximum open positions (1) reached
     PENNYCO: NO TRADE - price Rs 9.55 below penny-stock floor Rs 50.0
     OPEN GOODCO x3 @ 970.95 stop 959.75 target 991.85 (entry fees Rs 3.63)
9-11. Price moves to target @13:10 -> exits [{'symbol': 'GOODCO', 'reason': 'TARGET', 'net_pnl': 54.71}]
    catch-up at 16:40: final_review, journal, daily_report -> SUCCESS
12-14. Journal: GOODCO WIN gross Rs 62.7 - costs Rs 7.99 = net Rs 54.71
       Portfolio: cash Rs 5054.71, equity Rs 5054.71, day P&L Rs 54.71
15. Daily report written
16-18. After restart: equity Rs 5054.71, trades 1 -> RECOVERED OK
```

The position was sized so that the loss at the stop plus round-trip costs stays within ₹50.

**Real-data backtests.** Setup: 10 large caps, 2025-01-01 to 2026-11-03, Yahoo daily candles, all default settings.

| Strategy / fill model | Trades | Win % | Profit factor | Return | Max DD | Est. costs | NIFTY 50 buy & hold |
|---|---|---|---|---|---|---|---|
| trend_pullback / ohlc_path | 156 | 26.3 | 0.31 | **−28.5%** | 28.8% | ₹1,039 | +0.29% |
| trend_pullback / stop_first | 153 | 17.0 | 0.12 | **−47.5%** | 47.6% | ₹883 | +0.29% |
| breakout_20d / ohlc_path | 106 | 30.2 | 0.35 | **−21.1%** | 21.2% | ₹785 | +0.29% |
| breakout_20d / stop_first | 102 | 14.7 | 0.12 | **−38.5%** | 38.5% | ₹657 | +0.29% |

**What this means:**
- **Neither strategy is profitable in these backtests.**
- **Costs:** estimated transaction costs alone were 16–21% of the ₹5,000 capital. With fixed per-order charges, frequent small intraday trades cannot overcome costs at this account size.
- **Before costs:** both strategies were still slightly negative.
- **Interpretation:** the system's value right now is in *safely measuring* ideas, which is what paper trading is for. It is not in making money.
- **No tuning:** parameters were deliberately **not** tuned on this data, to avoid curve-fitting.
- **Datasets:** saved under `data/backtests/` with SHA-256 hashes, as runs #5–#8 in the Backtesting tab.

## 9. Known limitations
1. **Angel One static IP.** The SmartAPI app is registered with the laptop's current public IP. If your ISP changes it and Angel starts rejecting requests, update the IP on smartapi.angelone.in. Yahoo is used only as a fallback.
   - Yahoo quotes cannot open paper trades during market hours, because DELAYED quotes fail the freshness check. That is intentional.
   - Yahoo also throttled this IP with HTTP 429 earlier in the day. The adapter cools down for 5 minutes and fails over.
2. **Daily-bar backtests.** These cannot see the intraday order of prices. Results depend on the fill model, as the table shows.
3. **Survivorship bias.** Backtests use today's list of stocks.
4. **Approximate NIFTY 50 list.** The watchlist is an approximate NIFTY 50 list as of 2026-11-04, checked against Angel's scrip master. Update it when the index rebalances.
5. **Holidays for 2026 only.** `data/nse_holidays.json` must be extended every December.
6. **Cost rates are estimates.** Verify them against your broker's contract notes.
7. **News freshness and matching.** Feeds can serve stale items; the Moneycontrol feed returned April 2024 stories, so items older than 7 days are dropped. **Keyword news matching.** News is matched to stocks by keyword and can be wrong. For example, "ICICI Direct" in a headline matched ICICIBANK. News is context only and never drives trades.
8. **Login-time start.** The service starts at login, not at boot, unless linger is enabled.
9. **One process, one SQLite database.** This is suitable for one user on one laptop.

## 10. Safety confirmation
- No code path places a real order.
- `TRADING_MODE` only accepts `paper`.
- Paper orders are stored as `is_paper = true`.
- The dashboard binds to localhost and requires a token.
- Secrets live only in `.env` (mode 600), are excluded by `.gitignore` and are redacted from logs. This was verified by `deployment_check.sh`.

## 11. Remaining manual steps
1. **Angel One.** Follow `docs/ANGEL_ONE_SETUP.md`: create the SmartAPI app, enable TOTP, then put the 4 values in `.env` and run:
   ```
   systemctl --user restart indian-stock-ai-agent
   cd backend && PYTHONPATH=. ../.venv/bin/python -m app.cli check-auth
   ```
   Expect `"auth_ok": true`. Then verify read-only market data:
   ```
   PYTHONPATH=. ../.venv/bin/python -m app.cli run-job scan
   ```
   During market hours this should show LIVE prices with exchange timestamps. Also run a small history request:
   ```
   PYTHONPATH=. ../.venv/bin/python -m app.cli backtest --strategy trend_pullback --start 2026-05-01 --end 2026-10-30 --symbols RELIANCE,TCS
   ```
2. **Telegram:** already configured for @Ani_trading_update. Alerts and the daily report post there automatically.
3. **Boot start (optional).** Run `loginctl enable-linger $USER` if you want the service to start at boot without a login.
4. **Watch the paper results** for several weeks before drawing conclusions. The backtests above say the current rules lose money after costs.
