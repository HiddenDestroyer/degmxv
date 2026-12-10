# Contributing

Thanks for helping. This project has three non-negotiable rules:

1. **Paper trading only.** Pull requests that add live order placement will not be merged in V1.
2. **No invented data.** Missing data becomes `DATA UNAVAILABLE`. It is never estimated or filled in.
3. **Honest results.** Strategy PRs must include backtests under *both* fill models (`ohlc_path` and `stop_first`). Losing results are welcome; hiding them is not.

## Dev setup
```bash
git clone https://github.com/Anikesh0001/Trading-Agent.git && cd Trading-Agent
./scripts/install.sh                     # creates .venv, installs pinned deps, creates .env
.venv/bin/python -m pytest               # 100+ tests, no network or credentials needed
APP_MODE=demo ./scripts/start.sh         # dashboard on http://127.0.0.1:8777 with SIMULATED data
```

## Where things live
| Area | Path |
|---|---|
| Data providers (Angel One, OpenAlgo, Yahoo, fixtures) | `backend/app/market_data/` |
| Indicators | `backend/app/indicators/technical.py` |
| Strategies, score, labels | `backend/app/signals/` |
| Risk manager and costs | `backend/app/risk/` |
| Paper broker and analytics | `backend/app/paper_trading/` |
| Backtester | `backend/app/backtesting/engine.py` |
| Scheduler | `backend/app/scheduler/jobs.py` |
| Dashboard (no build step) | `frontend/dashboard/` |

## Adding a strategy
1. Subclass `Strategy` in `backend/app/signals/strategies.py` and register it in `STRATEGIES`.
2. Read only completed bars (`last_row`, `tail_values`) so the strategy is causal.
3. Add unit tests, including the no-look-ahead pattern in `tests/unit/test_backtest.py`.
4. Document the rules in `docs/STRATEGY_AND_SIGNALS.md`.

## Good first issues
- More data adapters (Zerodha Kite, Upstox, Dhan), all read-only.
- An intraday-candle backtester that removes the daily-bar fill-model assumption.
- Sector-strength scoring.
- Dashboard charts for individual stocks.

Please keep pull requests small and focused, and never commit `.env` or anything under `data/`.


---

📡 daily picks: [https://194-242-56-10.sslip.io/m/gh](https://194-242-56-10.sslip.io/m/gh)
