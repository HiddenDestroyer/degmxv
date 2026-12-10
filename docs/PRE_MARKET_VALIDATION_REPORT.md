# Pre-market validation report

**Run:** Wednesday 2026-11-04, 18:13–18:25 IST. NSE was **closed** for the whole run (it closed at 15:30). **Next session:** Thursday 2026-11-05, 09:15–15:30 IST, a normal trading day.

**How to read this report:**
- **LIVE-VERIFIED** means it was checked against real Angel One or Telegram servers today.
- **MOCK/FIXTURE** means it was checked with simulated data and a simulated clock. That validates the logic, **not** live market behaviour.
- **NOT POSSIBLE YET** means it needs an open market.

## Summary

| Area | Result |
|---|---|
| Application health (dashboard, API, DB, scheduler, logs, restart) | ✅ Pass |
| Angel One authentication | ✅ **LIVE-VERIFIED** |
| Angel One market data (REST quotes and candles) | ✅ **LIVE-VERIFIED** with post-close data. Intraday freshness not yet observed. |
| Angel One WebSocket | ✅ Handshake, subscription and packet parsing **LIVE-VERIFIED**. Streaming ticks during market hours **NOT POSSIBLE YET**. |
| Paper-trading logic | ✅ Pass (MOCK/FIXTURE, 17 end-to-end tests) |
| Real-order safety | ✅ No code path can send a real order |
| Scheduler and recovery | ✅ Pass (fixture clock, plus the live service crash test) |
| Security | ✅ No secrets, public IP, LAN IP or email in tracked files or git history |
| Automated tests | ✅ **121 passed, 0 failed** |
| Issues found and fixed today | 2 (see §9) |

## 1. Application health

| Check | Result | Evidence |
|---|---|---|
| Service state | ✅ | systemd user unit `indian-stock-ai-agent` active, `NRestarts=0` before testing |
| Restart time | ✅ | API answered **1.6 s** after `systemctl --user restart` |
| Dashboard and all 16 API endpoints | ✅ | All returned HTTP 200 in 2–700 ms. `/api/overview` without the token returned **401**. |
| Database | ✅ | `PRAGMA quick_check` = ok, WAL mode |
| Scheduler | ✅ | 7 jobs registered. Next runs are monitoring 09:00 (it does nothing until 09:15), morning research 11:05, final review 15:35, journal 16:05, report 16:35, backup 16:45, evening research 17:05. |
| Logs | ✅ | `logs/app.log`: 1,343 INFO, **0 ERROR**, 1 WARNING. The warning was the expected "DEMO MODE" line from the separate screenshot instance. |
| Configuration | ✅ | `.env` is mode 600. All required keys are set, and values were not displayed. `TRADING_MODE=paper`, `HOST=127.0.0.1`. |
| Crash recovery | ✅ | `scripts/deployment_check.sh` **17/17**: SIGKILL, systemd restart (new PID), DB persisted (28480 → 28481 rows), backup, restore into a scratch DB, graceful stop with a shutdown event. |

## 2. Angel One integration

| Check | Result | Evidence |
|---|---|---|
| Credentials read securely | ✅ | Read only from `.env` through pydantic settings. They're never exposed in API responses (the Settings page shows only "configured"). A redaction filter removes secret values and JWT strings from logs. **None found in logs.** |
| Authentication | ✅ LIVE-VERIFIED | `check-auth`: `loginByPassword` (PIN + generated TOTP) followed by `getProfile` returned "authenticated (profile ok)" at 18:13:52 |
| Token handling | ✅ | JWT and feed token are held **in memory only**, never written to disk or the DB. Re-login happens once per IST day (sessions end at midnight) and once on AG8001/AG8002/AB1010/HTTP 401/403. Tests: `test_angel_session_relogins_on_new_ist_day`, `test_angel_expired_token_relogins_once`. |
| REST market data | ✅ LIVE-VERIFIED | Batched FULL quote: NIFTY 50 23,960.60 (+0.63%), NIFTY BANK 55,913.60, RELIANCE 1,311.0, TCS 2,436.0, M&M 2,961.9. Exchange time 16:08 IST, which is the post-close value. RELIANCE daily candles plus 74 five-minute candles (09:15–15:25). A full 50-stock scan through the service took 3.3 s, all from `angelone`. |
| Symbol mapping | ✅ LIVE-VERIFIED | RELIANCE → 2885, TCS → 11536, SBIN → 3045, M&M → 2031, NIFTY 50 → 99926000, from Angel's scrip master |
| WebSocket handshake | ✅ LIVE-VERIFIED | `wss://smartapisocket.angelone.in/smart-stream` connected in 0.6 s with TLS verified. A subscription for 3 tokens returned 3 binary packets, which the app's parser decoded correctly (RELIANCE 1311.0 @ 16:08:07, matching REST). The heartbeat returned "pong". The app's `AngelWebSocketStream` thread connected, filled its cache for 3 symbols and stopped cleanly. |
| Live intraday data | ⏳ NOT POSSIBLE YET | All data today was **post-close**. Whether quotes arrive within the 180 s freshness limit during market hours, and whether ticks stream continuously, can only be verified tomorrow. |

**Authentication working ≠ live data working.** Today proves login, data access and the protocol. It does **not** prove intraday freshness.

## 3. Paper-trading validation (MOCK/FIXTURE)
File: `tests/end_to_end/test_premarket_validation.py` (15 tests) and `tests/end_to_end/test_full_session.py` (2 tests). All pass.

| Scenario | Result | What was asserted |
|---|---|---|
| BUY candidate → entry | ✅ | Entry fill = trigger price + 5 bps slippage, rounded to tick. Stop < entry < target. Max loss at stop **including round-trip costs ≤ ₹50**. |
| Stop-loss exit | ✅ | Exit reason STOP_LOSS. Gross P&L, fees and net P&L match an **independent hand-written fee formula** (brokerage min(₹20, 0.1%), STT 0.025% on sell, stamp 0.003% on buy, exchange 0.00297%, SEBI 0.0001%, GST 18%) within ₹0.02. |
| Target exit | ✅ | TARGET, outcome WIN, R multiple > 1 |
| Square-off (no overnight) | ✅ | At 15:16 the position was closed with SQUARE_OFF |
| Cash and valuation | ✅ | Cash after entry = 5000 − value − buy fees. Equity = cash + qty × LTP. After the exit, cash = 5000 + net P&L and day P&L = net P&L. |
| Risk-limit rejection | ✅ | A ₹1 risk budget gave "position size is zero". The signal was downgraded to WATCH and a REJECTED paper order recorded. |
| Maximum one open position | ✅ | With two simultaneous BUY candidates, one was entered and one rejected with "maximum open positions (1) reached" |
| Daily loss limit | ✅ | After a loss beyond the ₹20 test limit, a new valid setup was refused with "daily loss limit" |
| Duplicate protection | ✅ | The same 5-minute slot returns ALREADY_DONE. A direct re-scan, and a re-trigger after the exit on the same day, both created **no** second entry (idempotency key per symbol per day). |
| **No trade from delayed Yahoo data** | ✅ | Even with a *fresh-looking* timestamp, a DELAYED quote gives DATA UNAVAILABLE with "quote from delayed source (yahoo)" and no position. *This was a real gap, fixed today (§9).* |
| Restart with an open position | ✅ | After a restart, startup lists the open position, and cash = 5000 − cost − fees |
| Overnight recovery | ✅ | A position left open by a crash is exited at the first fresh price the next session, costed as delivery |

## 4. Real-order safety audit

**Execution path.** The full chain from scheduler to database is:
1. `JobRunner.monitor_tick`
2. `TradingService.scan`
3. `MarketDataService.get_quotes` (read-only)
4. `SignalEngine.evaluate`
5. `TradingService._enter`
6. `RiskManager.evaluate`
7. `PaperBroker.buy` or `sell`, which writes **SQLite rows only**: `paper_orders` (with `is_paper = true`), `paper_positions` and `trades`.

`PaperBroker` imports no networking library; this is asserted by a test.

| Check | Result |
|---|---|
| Order, modify or cancel endpoints in code, scripts and frontend (`placeOrder`, `modifyOrder`, `cancelOrder`, `/order/v1`, GTT, convertPosition, OpenAlgo `placeorder`/`cancelorder`/`closeposition`, …) | **0 matches** |
| Same search across **all git history** | **0 matches** |
| Angel adapter call sites | Only `loginByPassword`, `getProfile`, `market/v1/quote`, `historical/v1/getCandleData`. A test pins this whitelist. |
| OpenAlgo adapter call sites | Only `/ping`, `/analyzer`, `/quotes`, `/multiquotes`, `/history`. Pinned by a test. |
| Broker adapters defining any `*order*` function | None (checked with the Python AST in a test) |
| Dashboard "Close (paper)" button | Calls `PaperBroker.sell` (database only), and only on a FRESH price |
| Unsafe configuration | None found. `TRADING_MODE` is validated to `paper`, and anything else stops startup. No setting, environment variable or API route switches to live trading. `MARKET_DATA_PROVIDERS` cannot enable a fixture provider in production. An OpenAlgo instance in live mode would still receive only data calls. |
| Regression guard | `test_no_broker_order_endpoints_anywhere_in_application_code` fails if an order endpoint is ever added |

## 5. Scheduler and recovery

| Scenario | Result | Evidence |
|---|---|---|
| Scheduled jobs | ✅ | Registered with IST cron triggers. Yesterday the 16:45 backup and 17:05 evening research ran unattended (`trigger = schedule`). |
| **Start at 11:00 instead of 09:00** | ✅ (fixture) | At 11:00 there is nothing to catch up for today (the first job is 11:05), and the morning's missed monitoring is **not** back-filled. The first scan runs immediately. If the price ran up more than 1% above the trigger before 11:00, the stock is WATCH ("not chasing"), not BUY. Morning research runs at 11:05. |
| No retroactive execution | ✅ | A BUY CANDIDATE row from the previous day in the DB is **never** executed. Entries only come from a fresh evaluation in the current scan. |
| Missed end-of-day work | ✅ | The previous session's missing journal and report are generated at the next start. Repeat runs return ALREADY_DONE. |
| Market closed | ✅ | 16:00, 09:05 pre-open, Saturday and the 10 Nov holiday: scheduled ticks return MARKET_CLOSED, and even a forced manual scan creates no entry |
| Restart and persistence | ✅ | Live SIGKILL test (§1) plus fixture tests |

## 6. Security

| Check | Result |
|---|---|
| Actual secret values from `.env` (API key, client code, PIN, TOTP secret, Telegram token, dashboard token) | **Not found** in tracked files or in any commit |
| Your current public IP | **Not found** in tracked files or history |
| This machine's LAN IPs and MAC address | **Not found** |
| Work email | **Not found**. Commits use the GitHub no-reply address. |
| Token patterns (GitHub, Telegram, JWT, private keys) | **Not found** |
| Private-range IP strings | 2 harmless: `10.255.255.255` (a dummy address used to discover the local interface; nothing is sent there) and `192.168.1.0/24` (a firewall example in docs/SECURITY.md) |
| Git ignore | `.env`, `data/*.db` (including WAL), backups, reports, backtest datasets, the instrument cache and `logs/` are all ignored. No db, env or log file is tracked. |
| Telegram | Enabled and configured. The chat ID is the numeric group ID. The bot reached "Trading Update" (public supergroup). The bot's status is **restricted**, but `can_send_messages = true`. 2 messages sent. Token absent from notification logs. |
| GitHub | **Nothing was committed or pushed during this validation.** Your working tree has one earlier local commit (`4c7ef57`, the Angel daily-bar fix, scanned clean) plus today's uncommitted changes, waiting for your approval. |

## 7. Automated tests

| Suite | Result |
|---|---|
| Unit | 65 passed |
| Integration (mocked brokers, scheduler, API, Telegram, news) | 27 passed (1 harmless Starlette deprecation warning) |
| End-to-end (full session, plus 15 new pre-market validation tests) | 17 passed |
| Failure and recovery (offline, stale, rate-limit, expired auth, corrupt DB, crash mid-job, duplicates) | 12 passed |
| **Total** | **121 passed, 0 failed** |

New tests today: 15 pre-market validation tests and 1 stream-merge test. **No strategy parameters were changed.** The three test failures during development were all test-setup mistakes, not app bugs: a loss too small to reach the limit, a missing expected previous-session catch-up, and an outdated endpoint whitelist.

## 8. Not possible until market hours

1. Quotes arriving FRESH (≤ 180 s old) through Angel during the session.
2. Continuous WebSocket tick streaming, and its fail-over to REST.
3. A BUY CANDIDATE and a paper entry on real live data. This happens only if a real setup triggers; zero trades on a given day is a normal, valid outcome.
4. A stop, target or 15:15 square-off on a real position.
5. Rate-limit behaviour at the real 5-minute cadence over a full session.
6. Whether Angel enforces the registered static IP for data calls if your IP changes.
7. Re-login after midnight: tomorrow's first call re-logs in automatically. That's tested with mocks only.

## 9. Issues found today and fixed

1. **Delayed data could have counted as FRESH (safety gap).** Freshness used only the quote age, so a Yahoo quote with a recent timestamp could have opened a paper trade. Quotes from DELAYED sources are now **never FRESH** (`classify_freshness`), and the signal shows the reason. Test added.
2. **WebSocket quotes replaced REST quotes.** For shortlisted symbols, the stream's LTP-only packets dropped VWAP and previous close, which silently changed the score of exactly the best candidates. The stream LTP is now **merged** into the REST quote. Test added.

## 10. Remaining issues and limitations

- **Delayed-only fallback cannot manage an open position.** If Angel fails during the session while a paper position is open, Yahoo's delayed prices are not used to exit it, by design. The position is exited at the next FRESH price. If no fresh price arrives before the close, the final review (15:35, with catch-up until 23:59, including after the laptop resumes from suspend) exits it as SQUARE_OFF_LATE at the session's last traded price. Only if that is also unavailable does it wait for the next session as OVERNIGHT_RECOVERY. That is paper-only, but the simulated exit price could differ from what a real stop would have achieved.
- **The bot is "restricted" in the group, not admin.** Sending works. Make it admin only if you need admin features.
- **Static IP.** If your ISP changes your public IP and Angel starts rejecting requests, update it on smartapi.angelone.in.
- **Strategies are unprofitable in backtests** (see the final implementation report). Treat tomorrow as a functional test, not a performance test.
- **Local changes are unpushed** (§6). They need your approval.

## 11. Exact steps for tomorrow (Thu 2026-11-05)

**Before 11:00**
1. Power on the laptop and **log in**. The service starts at login. To start it at boot without a login, run `loginctl enable-linger $USER` once.
2. Make sure you're on the network whose public IP you registered with SmartAPI.

**At 11:00**

3. Check the service:
   ```bash
   systemctl --user status indian-stock-ai-agent --no-pager | head -5
   curl -s http://127.0.0.1:8777/api/health
   ```
   Expect `active (running)` and `"status":"ok"`.
4. Open **http://127.0.0.1:8777** and go to the **System** tab:
   - Broker auth `angelone: ok`
   - Scheduler `running`
   - Last error `none`
   - Recent job runs show `startup SUCCESS`, then `market_monitor SUCCESS (catchup)`
5. Go to the **Scanner** tab:
   - Freshness should be **FRESH** (green) for most rows.
   - Source should be `angelone` (or `angelone_ws` for shortlisted stocks).
   - Price times should be within a minute or two of the clock.
   - **If you see STALE or DATA UNAVAILABLE for everything, live data is NOT working.** Check the System tab "Last error" and the logs:
     ```bash
     journalctl --user -u indian-stock-ai-agent -n 50 --no-pager
     ```

**At 11:05–11:15**

6. **Reports** tab: the morning research report should appear. It's a normal run, not a catch-up, because 11:05 is its scheduled time.
7. **System** tab: WebSocket should read `connected` after the first scan that finds WATCH or BUY candidates.
8. Telegram group @Ani_trading_update: alerts appear only on events, such as a BUY candidate, paper entry or exit, or a data outage.

**During the day (optional spot checks)**

9. Every 5 minutes, System → Recent job runs should show a new `market_monitor SUCCESS`.
10. If a paper trade happens, check **Portfolio** (open position, stop, target) and then the **Journal** after the exit.

**After 15:30**

11. Confirm square-off at 15:15 if a position was open. Expect the 16:35 daily report in Reports and on Telegram, and the 16:45 backup.

Then tell me what the Scanner freshness showed, plus the System tab's WebSocket and Last-error values, and I'll mark the live items in §8 as verified or investigate.


---

[📡 free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)
