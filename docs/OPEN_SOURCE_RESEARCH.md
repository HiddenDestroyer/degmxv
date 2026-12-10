# Open-source research for the NSE research and paper-trading app

Research date: 2026-11-04. Each finding was checked against the source files in a shallow clone (`git clone --depth 1`, read only, nothing installed or run) or against the live docs.

- **Clones:** made under `/tmp/claude-1001/.../scratchpad/repos/`. The scratchpad is temporary, so the cited paths are given relative to each repo root.
- **hermes-agent:** not cloned, because the repo is about 1.3 GB. It was checked through the GitHub REST API instead.
- **SmartAPI docs:** `smartapi.angelone.in/docs` is a React app. Its text was read from the published JS bundle (`/static/js/main.2b886565.js`, fetched 2026-11-04). The doc sections cited below (`/docs/User`, `/docs/Historical`, `/docs/MarketData`, `/docs/RateLimit`, `/docs/Exceptions`, `/docs/Instruments`, `/docs/WebSocket2`) are the section ids inside that bundle.

Items marked **UNVERIFIED** could not be confirmed from source or official docs.

---

## 1. Projects investigated

| # | Project | License (SPDX, from LICENSE file) | Last commit (default branch) | Verdict |
|---|---------|-----------------------------------|------------------------------|---------|
| 1 | marketcalls/openalgo | **AGPL-3.0** (`License.md`) | 2026-11-03, very active | **Optional external service** reached over its REST API only. No code copied. |
| 2 | angel-one/smartapi-python | **No LICENSE file** in the repo. `setup.py` declares no license. GitHub API reports `license: null`. | 2025-05-27, low activity | **Do not depend on it or copy from it.** Use it only as a reference for the REST contract. Call the REST endpoints with httpx. |
| 2b | SmartAPI REST docs | Proprietary docs. The API is free (docs FAQ: "this service is entirely free of cost, even for historical data"). | live | **Primary data source** (needs broker auth) |
| 3 | TauricResearch/TradingAgents | Apache-2.0 | 2026-10-27, very active | Borrow the idea only (bull/bear debate, 5-tier rating). Not a dependency. |
| 4 | afthabvp/indian-market-mcp | MIT | 2026-06-08, low activity, single author | Reference only. It scrapes nseindia.com with browser impersonation, which we avoid. |
| 5 | 85599/KJStockScreener | MIT, plus a `LICENSE_Third_Party` MIT notice for (c) 2023 pkjmesra | 2026-10-21, active | Borrow screener rule ideas (reimplemented) and the NSE index-constituent CSV URLs. |
| 6 | microsoft/qlib | MIT | 2026-10-08, active | Reject. Too heavy, and its research workflow is built around the CN and US markets. |
| 7 | AI4Finance-Foundation/FinRL | MIT | 2026-10-25, active | Reject. Reinforcement-learning stack, and paper trading goes through Alpaca (US) only. |
| 8 | NousResearch/hermes-agent | MIT (from the API `/license`) | 2026-11-04, extremely active | Reject. A general LLM agent platform, not a trading library. |
| 9 | virattt/ai-hedge-fund | MIT | 2026-11-03, very active | Borrow ideas (a risk stage the LLM cannot override, clamp-event logging, cost model). Needs the paid financialdatasets.ai API. |
| 10 | kernc/backtesting.py | **AGPL-3.0** (`LICENSE.md`; `setup.py` classifier "AGPLv3 or later") | 2026-08-05, active | Do not import. Reimplement the standard metrics from their textbook definitions. |

---

## 2. Per-project findings

### 2.1 OpenAlgo (marketcalls/openalgo)
- **What it is:** a self-hosted Flask and React app. One unified REST API (`/api/v1/*`) sits in front of about 40 Indian brokers (`broker/` contains `angel`, `zerodha`, `dhan`, `fyers`, `upstox`, `shoonya`, and others). It also has a WebSocket proxy, a sandbox ("Analyzer") mode, Historify (a local DuckDB history store), and an MCP server.
- **API namespaces:** registered in `restx_api/__init__.py` under the prefix `/api/v1`. They include `/quotes`, `/multiquotes`, `/history`, `/intervals`, `/funds`, `/ping`, `/analyzer`, `/analyzer/toggle`, `/depth`, `/search`, `/symbol`, `/market/holidays` and `/market/timings`.
- **Request schemas:** `restx_api/data_schemas.py` (Marshmallow). Intervals are listed in `utils/constants.py: SUPPORTED_INTERVALS`.
- **Angel adapter:** `broker/angel/api/data.py`.
  - Quotes are batched at 50 tokens per request (comment at about line 304).
  - Each history interval has a maximum chunk size: `1m: 30` up to `D: 2000` days.
  - A process-wide rate limiter paces requests: 0.15 s between quote calls and 0.5 s between history calls.
  - It retries on HTTP 403/429 responses that read "exceeding access rate", with exponential backoff.
  - History timestamps are converted to **UTC epoch seconds**. Daily bars are shifted to 00:00 UTC of the session date (`_angel_timestamps_to_epoch`).
- **Angel login:** `broker/angel/api/auth_api.py`. It sends the literal placeholder strings `"CLIENT_LOCAL_IP"`, `"CLIENT_PUBLIC_IP"` and `"MAC_ADDRESS"` in the X-* headers. This suggests Angel does not strictly validate those headers today. **UNVERIFIED** as a guarantee.
- **Daily logins:** the user has to log in again every day.
  - `.sample.env` sets `SESSION_EXPIRY_TIME = '03:00'` (IST), when all OpenAlgo sessions are cleared.
  - Angel login goes through a manual TOTP page (`blueprints/brlogin.py`, `/broker/angel/totp`).
- **Rate limits:** the three sources disagree, so make no assumption.
  - Code fallback: `os.getenv("API_RATE_LIMIT", "10 per second")` in `restx_api/quotes.py`.
  - `.sample.env`: `API_RATE_LIMIT="100 per second"`.
  - `docs/api/rate-limiting.md`: "50 per second".
  - Our client should stay under 10 req/s. The broker limits behind OpenAlgo are tighter anyway.
- **Ports and runtime:** default port `FLASK_PORT='5000'`, plus WebSocket on `8765` and ZMQ on `5555`. It needs Python >= 3.12 (`pyproject.toml`). Version 2.0.3.2.
- **Docs inconsistency:** `docs/api/market-data/history.md` shows `"timestamp": "2025-04-01 09:15:00+05:30"` (a string). The code path for Angel returns epoch integers. Our adapter must accept both.
- **Indian equity:** first-class support.
- **Paid APIs:** none. It needs broker credentials.
- **Local use:** it runs as its own process. The repo is about 84 MB (shallow), including a 29 MB `frontend/`. Running it alongside our app on 14 GB is feasible but optional.
- **Licence impact:** AGPL-3.0. Calling its HTTP API from our separate process does not make our code a derivative work. Copying its code would. We copy nothing.

### 2.2 Angel One SmartAPI (docs and smartapi-python)
- **SDK files:** `SmartApi/smartConnect.py` (REST routes in `_routes`, root `https://apiconnect.angelone.in`), `SmartApi/smartWebSocketV2.py` (`wss://smartapisocket.angelone.in/smart-stream`) and `SmartApi/smartExceptions.py`.
- **SDK quirks:** reasons not to use the SDK.
  - `smartConnect.py` fetches the public IP from `api.ipify.org` when the class is defined, then **overwrites** it with a hard-coded `"106.193.147.98"` in a `finally:` block.
  - It writes log files into `./logs/<date>/` in the current directory.
  - It disables urllib3 SSL warnings.
  - The WebSocket runs with `sslopt={"cert_reqs": ssl.CERT_NONE}`, meaning TLS verification is off.
- **Licence:** there is **no license file**, so by default the code cannot be legally copied. We only re-implement the documented REST contract.
- **Static IP:** per `/docs/Orders`, new static-IP API keys check the source IP **only for place, modify and cancel order**. That does not affect a paper-only app.
- **Indian equity:** native (NSE, BSE, NFO, BFO, MCX, CDS, NCDEX).
- **Cost:** free API. Requires an Angel One trading account, an API key, the client code, the PIN, and a TOTP secret.

### 2.3 TradingAgents (TauricResearch)
- **What it does:** a LangGraph multi-agent LLM pipeline.
  - Analysts: `tradingagents/agents/analysts/{market,news,sentiment,fundamentals}_analyst.py`.
  - Debating researchers: `agents/researchers/bull_researcher.py` and `bear_researcher.py`.
  - Risk debate: `agents/risk_mgmt/{aggressive,conservative,neutral}_debator.py`.
  - Trader: `agents/trader/trader.py`.
- **Ratings:** decisions use a 5-tier scale, Buy, Overweight, Hold, Underweight, Sell (`agents/rating.py`).
- **Dependencies:** `langchain-*`, `langgraph`, `yfinance`, `stockstats` and others (`pyproject.toml`). An LLM provider key is required. `default_config.py` defaults to `"llm_provider": "openai"`.
- **Data:** yfinance or Alpha Vantage (`default_config.py` `data_vendors`), plus Reddit, StockTwits, SEC EDGAR, FRED and Polymarket under `dataflows/vendors/`. India appears only as a benchmark mapping (`".NS": "^NSEI"`, `".BO": "^BSESN"` in `default_config.py`).
- **Backtest:** `tradingagents/backtest.py` says explicitly that it "is not a portfolio simulator".
- **What we borrow:** the deterministic shape of the reasoning only. We produce a structured bull thesis and bear thesis from rule outputs (trend, momentum, volume, risk flags), then a rating on the 5-tier scale. No LLM.
- **Disclaimer:** README line 78: "designed for research purposes ... not intended as financial, investment, or trading advice."

### 2.4 indian-market-mcp (afthabvp)
- **What it does:** an MCP server with about 68 tools (`src/indian_market_mcp/tools/*.py`). Dependencies are `mcp`, `httpx`, `curl-cffi`, `yfinance`, `diskcache` and `pandas`.
- **NSE data:** `sources/nse.py` scrapes `https://www.nseindia.com/api/*` (`quote-equity`, `equity-stockIndices`, `marketStatus`, `option-chain-*`) using `curl_cffi AsyncSession(impersonate="chrome")`. That is browser impersonation against an endpoint not meant for programs. **We will not use this approach** because of terms-of-service and reliability risk.
- **Broker tools:** `tools/trading.py` places **live orders** through `sources/broker/angel.py`. That module uses the smartapi-python SDK with `ANGEL_API_KEY`, `ANGEL_CLIENT_ID`, `ANGEL_PASSWORD` and `ANGEL_TOTP_SECRET` from the environment. Live orders are out of scope for us.
- **Technicals:** `tools/technicals.py` computes RSI with a **simple rolling mean** (`rolling(14).mean()`), not Wilder smoothing. Treat its numbers as approximate. We will implement Wilder RSI.
- **Activity:** last commit 2026-06-08. Small project, 6 stars.

### 2.5 KJStockScreener (85599)
- **What it does:** a Screeni-py-style NSE screener with a Streamlit UI (`src/streamlit_app.py`) and a CLI (`src/kjscreener.py`).
- **Screener rules:** `src/classes/Screener.py` (814 lines) includes `validateMovingAverages`, `validateVolume`, `findBreakout`, `validateConsolidation`, `validateRSI`, `validateInsideBar`, `validateNarrowRange`, `validateVCP`, `findTrend`, `validateMomentum` and `findReversalMA`.
- **Data fetching:** `src/classes/Fetcher.py` takes the universe from NSE archive CSVs, such as `https://archives.nseindia.com/content/equities/EQUITY_L.csv` and `.../content/indices/ind_nifty50list.csv`, `ind_nifty500list.csv`, and so on. Prices come from yfinance (`yfinance==0.2.61` pinned).
- **Optional LLM features:** an "AI native" tab (`src/agents/llm_config.py`, default `openai/gpt-oss-120b`) and Kite (Zerodha) session helpers (`src/agents/kite_session.py`).
- **Heavy dependencies:** `ta-lib`, `scipy`, `joblib` and `nsetools`.
- **What we borrow:** the **rule definitions** (MA-support, volume ratio >= 2.5x, NR4/NR7, consolidation range, breakout) and the NSE archive URLs for index constituents. We reimplement them in pandas and do not depend on ta-lib.

### 2.6 Qlib (microsoft)
- **What it is:** a full quantitative-research platform (`qlib/{data,model,backtest,rl,workflow}`).
- **Dependencies:** `mlflow`, `lightgbm`, `cvxpy`, `redis`, `pymongo`, `gym`, `jupyter` and others (`pyproject.toml`).
- **India support:** `scripts/data_collector/yahoo/collector.py` has `YahooCollectorIN1d` and `YahooCollectorIN1min` collectors. However, `qlib/constant.py` defines only the regions `REG_CN`, `REG_US` and `REG_TW`. The India symbol list in `scripts/data_collector/utils.py` points at `https://www1.nseindia.com/...`, a legacy host (**UNVERIFIED** whether it still resolves).
- **Verdict:** too heavy for a 14 GB laptop alongside our app, and its machine-learning workflow is out of scope.

### 2.7 FinRL (AI4Finance)
- **What it is:** a deep-RL trading framework.
  - Data processors: `finrl/meta/data_processors/processor_{alpaca,ccxt,eodhd,joinquant,quantconnect,sinopac,wrds,yahoofinance}.py`.
  - Paper trading: `finrl/meta/paper_trading/alpaca.py` (Alpaca, US only).
- **Dependencies:** `ray[tune]`, `stable-baselines3`, `elegantrl` (from git), `alpaca-trade-api`, `ccxt`, `wrds` and `selenium`.
- **India support:** no NSE-specific code. `config_tickers.py` has no Nifty or Sensex lists.
- **Repo hygiene:** a stray file `1.66.32` sits at the repo root.
- **Verdict:** reject.

### 2.8 Hermes Agent (NousResearch)
- **What it is:** a general-purpose LLM agent platform ("The agent that grows with you"). It has a CLI, gateway, cron scheduler (`cron/`), skills and plugins.
- **Finance skills:** `optional-skills/finance/` contains `stocks` (Yahoo quotes and history, stdlib only), `dcf-model`, `comps-analysis`, `polymarket` and others.
- **Verdict:** not a trading engine, and it requires an LLM provider (`openai` pinned in `pyproject.toml`). Reject as a dependency.
- **Yahoo fallback evidence:** the stocks skill's `SKILL.md` notes that "Yahoo's endpoint is unofficial and may rate-limit or change". That supports labelling our Yahoo fallback as best-effort. (The raw script fetch was rate-limited by GitHub. **UNVERIFIED**: the exact endpoint the skill uses.)

### 2.9 ai-hedge-fund (virattt)
- **What it is:** an LLM "investor persona" signal system (`hedge_fund/signals/{buffett,munger,graham,lynch,druckenmiller,pead}.py`, `llm_agent.py`). It includes portfolio construction, a deterministic risk stage, paper trading and backtesting.
- **Paid data:** data comes from **`https://api.financialdatasets.ai`**, a paid API that needs `FINANCIAL_DATASETS_API_KEY` (`hedge_fund/README.md`; also optional x402 pay-per-call). It has no NSE coverage in code: grep finds no `.NS` or `NSE`.
- **Ideas worth borrowing** (all reimplemented by us):
  - `hedge_fund/risk/limits.py`, "Risk limits — hard caps the analysts cannot override". It contains `max_position_pct`, `max_gross_exposure`, `max_net_exposure`, `max_drawdown_pct`, `halve_drawdown_pct` and `max_adv_pct`. Exposure removed by a clamp stays in cash and is never redistributed. Each clamp is recorded as a `ClampEvent`.
  - `hedge_fund/brokers/costs.py`: cost = commission + half-spread + square-root market impact, with a no-trade band. Its defaults are for the US, so we replace them with Indian charges.
- **Disclaimer:** README: "educational purposes only ... not intended for real trading".

### 2.10 backtesting.py (kernc)
- **What it is:** an event-driven single-asset backtester (`backtesting/backtesting.py`, `_stats.py`, `lib.py`).
- **Fills:** orders fill at the next bar's open unless `trade_on_close=True` (docstring around line 229 of `backtesting.py`).
- **Statistics:** `_stats.py:compute_stats` covers Sharpe, Max Drawdown, Win Rate, Profit Factor, Expectancy and SQN (lines 150-182).
- **Licence:** **AGPL-3.0-or-later**. See §5.
- **Ideas we borrow, not code:**
  - Default to next-bar-open fills to avoid lookahead.
  - Use the standard metric set. These are textbook formulas and not copyrightable in themselves.

---

## 3. Components selected (as implemented)

| Component | Source of idea / contract | Implementation in this repo |
|---|---|---|
| Angel SmartAPI REST adapter | SmartAPI docs (`/docs/User`, `/docs/Historical`, `/docs/MarketData`, `/docs/RateLimit`, `/docs/Exceptions`, `/docs/Instruments`) | `backend/app/market_data/angelone.py` - own httpx client: login (PIN + TOTP), profile, quote (FULL, 50 tokens/request), candles (chunked per interval limit). Read-only; no order endpoints. |
| SmartAPI WebSocket v2 (LTP mode) | `/docs/WebSocket2` | `backend/app/market_data/angel_ws.py` - optional stream for a <=10-symbol shortlist, TLS verified, reconnect with backoff |
| Instrument master | `/docs/Instruments` (public JSON) | `backend/app/market_data/instruments.py` - cached daily under `data/` |
| Pacing rules | SmartAPI rate-limit table (stricter value where docs disagree) | quotes 1 req/s, candles 1 req/s and 75/min, login 1 req/s (`utils/ratelimit.py`) |
| OpenAlgo REST adapter (optional) | `openalgo/docs/api/*.md`, `restx_api/data_schemas.py` | `backend/app/market_data/openalgo.py` - `/api/v1/{ping,analyzer,quotes,multiquotes,history,funds}` only |
| Yahoo chart fallback | public chart endpoint | `backend/app/market_data/yahoo.py` - labelled DELAYED, honest User-Agent, 5-minute cooldown after HTTP 429 |
| Screener / setup rules | KJStockScreener rule ideas (trend, pullback, breakout, volume) | `backend/app/signals/strategies.py` - reimplemented, deterministic |
| Bull / bear thesis | TradingAgents bull/bear researcher idea | Deterministic bullish / bearish / invalidation lists built from indicator facts (`signals/engine.py`, `signals/scoring.py`); no LLM |
| Non-overridable risk stage | ai-hedge-fund `risk/limits.py` concept | `backend/app/risk/manager.py` - independent; every check recorded in the decision |
| Cost model | ai-hedge-fund cost-model structure | `backend/app/risk/costs.py` - Indian brokerage, STT, exchange txn, SEBI, stamp duty, GST, DP; configurable estimates |
| Backtest metrics | backtesting.py concepts only (no code) | `backend/app/backtesting/engine.py` - same strategy/score/risk/cost code as live |

Not used after verification: NSE index-constituent CSVs (`nsearchives.nseindia.com` refused non-browser clients on 2026-11-04 and we do not impersonate browsers). The universe is a user-editable watchlist validated against Angel's instrument master.

## 4. Components rejected

| Component | Reason |
|---|---|
| smartapi-python SDK | No license file. Hard-coded public IP. TLS verification off on the WebSocket. Writes logs into the working directory. Blocking `requests`. |
| OpenAlgo as embedded code | AGPL-3.0 means copying would trigger copyleft. Also Python >= 3.12 and a large footprint. Used only as an optional external service. |
| backtesting.py as a dependency | AGPL-3.0 (see §5). We also need exact live/backtest parity with our own engine. |
| TradingAgents, ai-hedge-fund, Hermes | Each needs an LLM key. ai-hedge-fund also needs a paid data API. No NSE-native data. Not deterministic. |
| Qlib, FinRL | Heavy dependencies (mlflow, ray, torch-based RL, redis or mongo). US/CN focus. Out of scope. |
| indian-market-mcp NSE scraping | Browser impersonation of nseindia.com (`curl_cffi impersonate="chrome"`): terms-of-service and blocking risk. It also places live orders. |
| ta-lib | Native build dependency. pandas implementations are enough. |

## 5. Licensing considerations

- **AGPL-3.0 (OpenAlgo, backtesting.py).**
  - Importing an AGPL library into our process, or copying its code, makes the combined program subject to AGPL. If we then distribute it, or let users interact with it over a network, we would owe them the full corresponding source under AGPL.
  - For a purely personal, local, undistributed app the practical obligation is small. It still constrains any future sharing or hosting, and it would force the whole app under AGPL.
  - **Decision:** do not import or copy either project.
  - Talking to a separately run OpenAlgo over HTTP is normal arm's-length communication between separate programs. That is generally not considered a derivative work. This is not legal advice.
- **No license (smartapi-python).** All rights are reserved by default. Do not copy code. Implementing the publicly documented REST API is fine.
- **MIT and Apache-2.0 (TradingAgents, Qlib, FinRL, Hermes, ai-hedge-fund, KJStockScreener, indian-market-mcp).** Reuse is permitted with attribution, and Apache-2.0 adds a NOTICE and patent clause. We borrow ideas only. If any snippet is ever copied, keep the copyright notice in a `THIRD_PARTY_NOTICES` file.
- **Data terms.**
  - SmartAPI data is for the account holder's own use.
  - Yahoo's chart endpoint is unofficial. Its terms restrict automated and commercial use. Use it only as a personal, delayed fallback.
  - NSE archive CSVs are public static files. Fetch them politely, once a day.

## 6. Integration architecture (as implemented)

```
 APScheduler (Asia/Kolkata, Mon-Fri, trading days)   + persistent JobRun records + startup catch-up
   startup checks | 11:05 morning research | every N min 09:15-15:30 monitor | 15:35 final review
   16:05 journal  | 16:35 daily report     | 16:45 backup                     | 17:05 evening research
                                   |
 AngelOne (LIVE) -> OpenAlgo (LIVE, optional) -> Yahoo (DELAYED, optional)    [Fixture = SIMULATED, demo/tests only]
                                   v
 MarketDataService: fail-over, retry/backoff, freshness (FRESH/STALE/MARKET_CLOSED/UNAVAILABLE),
                    SQLite candle cache (completed sessions only), quote snapshots, optional WS shortlist
                                   v
 Indicators (SMA/EMA/Wilder RSI/MACD/Wilder ATR/VWAP/RVOL/support-resistance) - causal
                                   v
 Strategies (trend_pullback, breakout_20d) + transparent quality score -> SignalEngine labels
   BUY CANDIDATE / WATCH / NO TRADE / EXIT / DATA UNAVAILABLE (+ bullish, bearish, invalidation)
                                   v
 RiskManager (independent): stop validity, R:R, freshness, market hours, entry window, duplicates,
   max positions, daily loss, penny & liquidity filters, cost-aware sizing, cash/allocation/ADV caps
                                   v
 PaperBroker: simulated fills (slippage, tick), estimated Indian costs, idempotent orders,
   one OPEN position per symbol (DB partial unique index), journal on close
                                   v
 SQLite (WAL, Alembic migrations) <- FastAPI (+ token auth, localhost) <- vanilla-JS dashboard
 Backtester = same Indicators -> Strategies -> Score -> RiskManager -> cost model on stored candles.
```

**Rules that follow from the research (implemented):**
1. Every quote and candle carries its `source` and data kind (LIVE / DELAYED / HISTORICAL / SIMULATED); the risk manager rejects any entry whose quote is not FRESH, so delayed data can never open a paper trade during market hours.
2. SmartAPI sessions end at midnight; the adapter logs in again once per IST day using the TOTP secret the user places in `.env` (opt-in by configuring it) and re-logs once on AG8001/AG8002/HTTP 401/403.
3. Timestamps from every source are converted to tz-aware Asia/Kolkata (SmartAPI ISO +05:30, OpenAlgo epoch-or-ISO, Yahoo epoch).

## 7. Cost classification

| Item | Free software | Free API | Free but rate-limited | Needs broker auth | May incur brokerage or statutory charges | Optional paid |
|---|---|---|---|---|---|---|
| Our app (Python, FastAPI, SQLite, APScheduler, pandas, httpx) | yes | | | | | |
| Angel SmartAPI REST (data) | | yes (docs FAQ) | yes (SmartAPI `/docs/RateLimit`; see §8) | yes (API key, client code, PIN, TOTP) | no for data. Yes only if live orders were placed, which they are not. | |
| Angel One trading account | | | | yes | Account opening and AMC per Angel's tariff (**UNVERIFIED**) | |
| OpenAlgo (self-hosted) | yes (AGPL) | yes | yes (configurable, plus broker limits) | yes (daily broker login) | Only in live mode. We keep Analyzer mode or data-only. | |
| Yahoo chart endpoint | | yes (unofficial) | yes (undocumented, can return 429) | no | no | |
| NSE archive CSVs | | yes | be polite | no | no | |
| Paper broker charges model | yes | | | | Simulated only: brokerage, STT, exchange txn, SEBI, stamp duty, GST | |
| financialdatasets.ai (ai-hedge-fund) | | | | | | yes (rejected) |
| LLM APIs (TradingAgents, Hermes, ai-hedge-fund, KJ AI tab) | | | | | | yes (rejected; app is deterministic) |
| Alpha Vantage (TradingAgents option) | | free tier | yes | no | | paid tiers (rejected) |

## 8. Unverified or contradictory items

- **SmartAPI quote rate limit:** the RateLimit table says `market/v1/quote` allows 10/s, 500/min and 5000/hr. The MarketData page text says "50 symbols in just one request with a rate limit of 1 request per second". **Code to 1 req/s.**
- **SmartAPI candle rate limit:** the RateLimit table says `getCandleData` allows 2/s, 80/min and 5000/hr. A comment in OpenAlgo's `broker/angel/api/data.py` says 3/s. **The current docs say 2/s, so pace at 1 req/s or slower and also respect 80/min.**
- **SmartAPI X-ClientLocalIP, X-ClientPublicIP and X-MACAddress:** whether these are validated is UNVERIFIED. OpenAlgo sends literal placeholder strings. Send real-looking values: local IP, public IP, and the MAC address from `uuid.getnode()`.
- **Rate-limit error format:** the docs say limit-exceeding requests "fail and returns 403 Access denied because of exceeding rate limit". OpenAlgo also handles 429. An exact JSON error code for rate limiting is not documented (UNVERIFIED).
- **OpenAlgo `/history` timestamp:** docs show an ISO string, while the Angel code path returns epoch seconds. Handle both.
- **OpenAlgo API rate limit default:** 10/s in code, 100/s in `.sample.env`, 50/s in the docs.
- **hermes-agent stocks script endpoint:** not verified, because GitHub rate-limited the raw fetch.
- **Qlib legacy NSE URL:** whether `www1.nseindia.com` still works is not verified.
