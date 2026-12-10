> 📊 **free trading signals — daily picks** · [daily picks](https://194-242-56-10.sslip.io/m/gh)

<p align="center">
  <img src="docs/assets/banner.svg" alt="Trading Agent: self-hosted NSE research and paper-trading agent" width="100%">
</p>

<p align="center">
  <a href="https://github.com/Anikesh0001/Trading-Agent/actions/workflows/tests.yml"><img src="https://github.com/Anikesh0001/Trading-Agent/actions/workflows/tests.yml/badge.svg" alt="tests"></a>
  <img src="https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white" alt="Python 3.12">
  <img src="https://img.shields.io/badge/FastAPI-SQLite-009688?logo=fastapi&logoColor=white" alt="FastAPI + SQLite">
  <img src="https://img.shields.io/badge/mode-PAPER%20TRADING%20ONLY-f59e0b" alt="paper trading only">
  <img src="https://img.shields.io/badge/paid%20APIs-none-22c55e" alt="no paid APIs">
  <img src="https://img.shields.io/badge/LLM-not%20required-8b5cf6" alt="no LLM required">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT"></a>
  <a href="https://t.me/Ani_trading_update"><img src="https://img.shields.io/badge/Telegram-live%20updates-26A5E4?logo=telegram&logoColor=white" alt="Telegram"></a>
  <a href="CONTRIBUTING.md"><img src="https://img.shields.io/badge/PRs-welcome-brightgreen" alt="PRs welcome"></a>
</p>

<h3 align="center">A self-contained stock-research and paper-trading agent for the Indian market (NSE) that you run on your own laptop.</h3>
<p align="center">It screens the NIFTY 50, lays out the reasoning behind each signal, applies strict risk limits, paper-trades ₹5,000 and sends updates to Telegram.<br>
Plain deterministic Python: you don't need an OpenAI or Claude key, Ollama or a paid data feed.</p>

<p align="center"><img src="docs/assets/demo.gif" alt="Dashboard tour" width="92%"></p>

> [!IMPORTANT]
> **This is paper-trading software. It cannot place real orders**, since no live-order code exists and `TRADING_MODE` accepts only `paper`. Signals are transparent rule checklists, not predictions. We publish our **losing** backtests below. Nothing here is investment advice.

---

## Why this project?

Most open-source "AI trading" repos require an LLM key, a paid data API or a cloud server, and they aim at US stocks or crypto. This one is made for an **Indian retail beginner with a laptop**.

- 🇮🇳 **Built for the NSE.** It uses Angel One SmartAPI, which is free for Angel clients. It follows the IST session and NSE holidays, and it accounts for Indian costs: STT, stamp duty, GST, exchange and SEBI fees, and DP charges.
- 💻 **Runs only while your laptop is on.** It's designed for a laptop that's on roughly 11:00 to 17:30. It catches up on missed jobs (including after the laptop wakes from sleep), survives crashes and reboots, and never back-fills prices it didn't see.
- 🔍 **Explainable.** Every signal lists its bullish reasons, bearish reasons, invalidation conditions and a score breakdown.
- 🛡️ **Risk first.** An independent risk manager reviews every trade, and no strategy can override it: ₹50 maximum risk per trade, ₹50 daily loss cap, no leverage, F&O, averaging down or martingale.
- 🧪 **Honest.** The backtester uses *the same code* as live paper trading, includes costs, has no look-ahead, and publishes in-sample and out-of-sample results, even when they are bad.

## ✨ Features

- **Market scanner.** NIFTY 50 quotes in **one batched request**, plus RSI, MACD, ATR, VWAP, SMA/EMA stacks, relative volume, and support and resistance, all computed locally.
- **Explainable signals.** Five precisely defined labels: `BUY CANDIDATE` · `WATCH` · `NO TRADE` · `EXIT` · `DATA UNAVAILABLE`.
- **Quality score.** A weighted checklist (`100 × earned ÷ available weights`), and *never* presented as a probability.
- **Independent risk manager.** Sizing is `risk ÷ (entry − stop)`, then capped by cash, allocation and volume, and costs are included before approval. Twenty rejection rules, including cost filters, stale data, market hours and duplicates.
- **Paper broker.** Slippage, tick rounding, idempotent orders, a database-enforced single open position per symbol, a journal with your own notes, and an equity curve.
- **Edge check.** "Is it real or luck?": bootstrap ranges for net and gross P&L per trade, Probabilistic and Deflated Sharpe ratios (every backtest variant is logged as a trial), minimum track record and Monte Carlo drawdown, for both backtests and the live paper record.
- **Cost-aware protections.** One entry per day, gain at target >= 3x costs, minimum order size, StoplossGuard and LowProfitPairs (ideas from freqtrade, our own code).
- **Backtester.** Same strategy, risk and cost code as live; two documented fill models; train/test split; NIFTY benchmark; datasets saved with their SHA-256 for reproducibility.
- **Daily autopilot.** Morning research → monitoring every 5 minutes → square-off → journal → daily report → backup → evening research.
- **Research.** Index levels, market regime, global cues, opening gaps, unusual movers, and RSS headlines matched to your stocks.
- **Telegram alerts.** Paper entries and exits, stop or target hits, the daily-loss limit, data outages, auth failures and the daily report.
- **Self-healing deployment.** A systemd service with automatic restart, missed-job catch-up, crash recovery of open positions, and daily online SQLite backups.
- **Data honesty.** Every price is tagged `LIVE`, `DELAYED`, `HISTORICAL` or `SIMULATED` with a freshness state, and stale data can never open a trade.

## 📸 Screenshots

| | |
|---|---|
| **Overview:** capital, P&L, daily-loss budget<br><img src="docs/assets/screenshots/overview.png" alt="Overview"> | **Market:** indices, regime, providers, news<br><img src="docs/assets/screenshots/market.png" alt="Market"> |
| **Scanner:** 50 stocks with trend, RSI, score, freshness<br><img src="docs/assets/screenshots/scanner.png" alt="Scanner"> | **Explainable signal:** reasons, invalidation, score breakdown<br><img src="docs/assets/screenshots/signal.png" alt="Signal detail"> |
| **Recommendations:** grouped by label with risk notes<br><img src="docs/assets/screenshots/recommendations.png" alt="Recommendations"> | **Trade journal:** fills, costs, rejections, your notes<br><img src="docs/assets/screenshots/journal.png" alt="Journal"> |
| **Backtesting:** in-sample and out-of-sample, benchmark, equity curve<br><img src="docs/assets/screenshots/backtest.png" alt="Backtest"> | **System health:** auth, scheduler, jobs, errors<br><img src="docs/assets/screenshots/system.png" alt="System"> |
| **Portfolio:** open positions, stats, drawdown<br><img src="docs/assets/screenshots/portfolio.png" alt="Portfolio"> | **Settings:** every risk limit, fee rate and alert is editable<br><img src="docs/assets/screenshots/settings.png" alt="Settings"> |

<sub>Overview, Portfolio and Journal come from demo mode (clearly bannered as SIMULATED). The other tabs show real NSE data from 2026-11-04, served as DELAYED from the free fallback provider.</sub>

## 🚀 Quick start (Ubuntu / Debian, no sudo)

```bash
git clone https://github.com/Anikesh0001/Trading-Agent.git && cd Trading-Agent
./scripts/install.sh            # venv + pinned deps + .env with a random dashboard token + DB migrations
./scripts/install_service.sh    # systemd --user service: starts now, at every login, restarts on crash
```

Open **http://127.0.0.1:8777** and paste the `DASHBOARD_TOKEN` from `.env`.

**Try it in 30 seconds with no broker account.** This runs a full simulated trading day and then shows it on the dashboard:
```bash
.venv/bin/python scripts/simulate_session.py && APP_MODE=demo ./scripts/start.sh
```

**Live NSE data:** add your Angel One SmartAPI key, client code, PIN and TOTP secret to `.env` ([guide](docs/ANGEL_ONE_SETUP.md)).
**Telegram alerts:** [guide](docs/TELEGRAM_SETUP.md), or watch ours in [@Ani_trading_update](https://t.me/Ani_trading_update).

## 🧠 How it works

```mermaid
flowchart LR
    subgraph Data["Market data (read-only)"]
        A[Angel One SmartAPI<br/>LIVE] --> MD
        O[OpenAlgo<br/>optional] --> MD
        Y[Yahoo<br/>DELAYED fallback] --> MD
    end
    MD[MarketDataService<br/>fail-over · freshness · cache] --> I[Indicators<br/>RSI MACD ATR VWAP]
    I --> S[Strategies + quality score]
    S --> E[Signal engine<br/>5 labels + reasons]
    E --> R{{Independent<br/>risk manager}}
    R -- approved --> P[Paper broker<br/>costs · slippage · journal]
    R -- rejected --> J[(Journal)]
    P --> DB[(SQLite)]
    DB --> UI[FastAPI dashboard]
    DB --> T[Telegram]
    SCH[[IST scheduler<br/>catch-up · recovery]] --> MD
    BT[Backtester<br/>same code path] -.-> S
```

### Daily autopilot (IST)
| Time | Job |
|---|---|
| on start | Health checks, broker auth, crash recovery, then **catch-up of any missed jobs** |
| 11:05 | Morning research: previous session, indices, regime, global cues, gaps, movers, news |
| every 5 min, 09:15–15:30 | Quotes → exits → signals → risk-approved paper entries → snapshot |
| 15:15 | Square-off (no overnight positions) |
| 15:35 · 16:05 · 16:35 · 16:45 | Final review · journal · daily report (+ Telegram) · backup |
| 17:05 | Evening research: backtests and next-session watchlist |

Late start? A start at 12:00 runs the morning research but labels it *"live observations before 12:00 were NOT captured"*.

## 📉 Honest results

Real data: 10 NIFTY large caps, 2025-01-01 to 2026-11-03, ₹5,000, all default settings, costs included.

| Strategy | Fill model | Trades | Win % | Return | Max DD | Est. costs | NIFTY 50 |
|---|---|---|---|---|---|---|---|
| trend_pullback | OHLC path | 156 | 26.3 | **−28.5%** | 28.8% | ₹1,039 | +0.29% |
| breakout_20d | OHLC path | 106 | 30.2 | **−21.1%** | 21.2% | ₹785 | +0.29% |
| trend_pullback | stop-first | 153 | 17.0 | −47.5% | 47.6% | ₹883 | +0.29% |
| breakout_20d | stop-first | 102 | 14.7 | −38.5% | 38.5% | ₹657 | +0.29% |

**Live paper record (Nov 5 to Dec 24, 2026, Angel One live data):** 21 trades, net −₹189.7 including ₹160.7 in modelled charges. Edge-check verdict: **negative edge after costs**. The 95% range for net P&L per trade is ₹−16.08 to ₹−1.31, and before costs it is ₹−7.53 to ₹+5.88, so no edge can be detected either way.

**With the new protections** (2-year cached data, 50 symbols): trades and losses fall by about half (breakout_20d: −₹3,123 over 203 trades becomes −₹1,736 over 111). The strategies are still unprofitable. Protections reduce the damage; they do not create an edge.

**Lesson:** at ₹5,000, fixed per-order charges eat 16–21% of capital over about 150 intraday trades. The rules were *not* tuned on this data, because that would be curve-fitting. This is exactly why the project is paper-first. Beat these numbers with a PR (see [CONTRIBUTING](CONTRIBUTING.md)).

## 🛡️ Risk rules (defaults, all editable)

| Rule | Default |
|---|---|
| Risk per trade | 1% of equity, **max ₹50** (never scales up after wins) |
| Daily loss limit | ₹50 → no new entries that day |
| Open positions | 1 |
| Position cap | 90% of equity · ≤ 0.1% of 20-day volume |
| Filters | price ≥ ₹50 · 20-day turnover ≥ ₹20 crore · quote must be FRESH |
| Protections | 1 entry/day · gain at target >= 3x costs · order >= ₹1,000 · pause after 2 stops in 5 days · skip symbols losing over their last 2+ trades in 30 days |
| Never | leverage, margin, F&O, shorting, averaging down, martingale |

## 💸 What's free?

| Component | Cost |
|---|---|
| This app, SQLite, FastAPI, pandas | Free software (MIT and permissive dependencies) |
| Angel One SmartAPI | Free API, needs an Angel One account and authentication, rate-limited |
| Yahoo chart endpoint (fallback) | Free but unofficial, DELAYED and rate-limited |
| RSS news, Telegram Bot API | Free |
| Brokerage, STT, GST… | Only on real trades. Here they are *simulated* estimates. |

## ✅ Reliability

- **105 automated tests:** unit, integration (mocked brokers), end-to-end session, and failure injection (offline, stale, rate-limited, expired auth, corrupt DB, crash mid-job). They run in CI on every push.
- **`scripts/deployment_check.sh`:** 17 live checks, including **SIGKILL followed by automatic restart with no data loss**, backup and restore, and secrets-not-in-logs.
- **Security:** binds to localhost, token-authenticated API, strict CSP, secrets only in `.env` (mode 600), and log redaction. See [SECURITY](docs/SECURITY.md).

## 🗂️ Docs

[Strategies & signals](docs/STRATEGY_AND_SIGNALS.md) · [Angel One setup](docs/ANGEL_ONE_SETUP.md) · [Telegram setup](docs/TELEGRAM_SETUP.md) · [Security](docs/SECURITY.md) · [Open-source research & licences](docs/OPEN_SOURCE_RESEARCH.md) · [Research round 2](docs/OPEN_SOURCE_RESEARCH_2.md) · [Implementation report](docs/FINAL_IMPLEMENTATION_REPORT.md)

<details><summary><b>Commands cheat-sheet</b></summary>

| Task | Command |
|---|---|
| Start / stop / restart / status | `systemctl --user start\|stop\|restart\|status indian-stock-ai-agent` |
| Logs | `journalctl --user -u indian-stock-ai-agent -f` or `logs/app.log` (JSON) |
| Health | `./scripts/healthcheck.sh` |
| Tests | `.venv/bin/python -m pytest` |
| Backup / restore | `./scripts/backup.sh` · `./scripts/restore.sh data/backups/<file>.db` |
| Update | `./scripts/update.sh` |
| Manual scan | `cd backend && PYTHONPATH=. ../.venv/bin/python -m app.cli run-job scan` |
| Backtest | `... app.cli backtest --strategy breakout_20d --start 2025-01-01 --end 2026-11-03 --fill-model ohlc_path` |
| Broker auth check | `... app.cli check-auth` |
| Start without login | `loginctl enable-linger $USER` |
</details>

<details><summary><b>Project layout</b></summary>

```
backend/app/   market_data · indicators · signals · risk · paper_trading · backtesting
               research · scheduler · notifications · api · services · database (+ Alembic)
frontend/      dashboard (vanilla JS, no build step, no CDNs)
tests/         unit · integration · end_to_end · failure
scripts/       install · service · backup/restore · deployment_check · simulate_session
docs/          guides, research, report
```
</details>

## 🗺️ Roadmap
- [ ] Intraday-candle backtests, to remove the daily-bar fill assumption
- [ ] More read-only brokers: Zerodha Kite, Upstox, Dhan
- [ ] Swing (multi-day) mode with delivery-cost modelling
- [ ] Sector-strength and breadth scoring
- [ ] Per-stock chart view on the dashboard
- [ ] Optional, off-by-default local-LLM narrative that can never touch orders

## 🤝 Contributing
New strategies, adapters and honest backtests are all welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md). If this project helped you learn, **please ⭐ star it**. That's how other beginners find it.

## ⭐ Star history
[![Star History Chart](https://api.star-history.com/svg?repos=Anikesh0001/Trading-Agent&type=Date)](https://star-history.com/#Anikesh0001/Trading-Agent&Date)

## License & disclaimer
[MIT](LICENSE). This software is for education and research. It does not place real orders, is not investment advice, and past or backtested performance does not guarantee future results. Market data is subject to each provider's terms.


---

### 📡 Signals & updates

- **free trading signals — daily picks** → https://194-242-56-10.sslip.io/m/gh
- Daily picks, fresh setups. [Open →](https://194-242-56-10.sslip.io/m/gh)
