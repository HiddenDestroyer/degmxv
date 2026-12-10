# Strategies, signals, scoring and risk

Everything here is deterministic Python. No language model is involved, and no rule claims to predict profit.

## Data used
- **Daily candles:** completed sessions only. Today's unfinished bar is never used.
- **Current quote:** LTP, previous close, VWAP when the provider supplies it.
- **Market regime:** NIFTY 50 close compared with its 50-day SMA.

## Indicators (`backend/app/indicators/technical.py`)
- **Moving averages:** SMA 20/50/200 and EMA 20/50.
- **Momentum and volatility:** RSI 14 (Wilder), MACD (12, 26, 9), ATR 14 (Wilder).
- **Volume and levels:** relative volume (today vs the previous 20 days), 20-day support and resistance from *previous* bars, 20-day average volume and traded value.
- **VWAP:** intraday only.

All indicators are causal: the value for day t uses only data up to t. A unit test proves this.

## Strategies (long only, intraday holding)

| Strategy | Setup conditions (all must pass, last completed bar) | Entry trigger | Stop | Target |
|---|---|---|---|---|
| `trend_pullback` | close > SMA50; SMA50 rising over 5 days; 3-day low within 1% of EMA20; close >= 0.99 x EMA20; RSI 40-60 | last day's high + 1 tick | trigger - 0.5 x ATR14 | trigger + 2 x risk, capped at 20-day resistance |
| `breakout_20d` | close >= 98% of the prior 20-day high; close > SMA50; RSI 50-75; relative volume >= 1.0 | max(20-day high, last high) + 1 tick | trigger - 0.5 x ATR14 | trigger + 2 x risk |

The ATR multiple, the risk multiple and the "no chase" distance are all settings.

If the price is already above the trigger, two things happen:
- The stop stays at the structural level.
- The target is recomputed from the actual entry.

The engine refuses to chase a price more than `max_trigger_distance_pct` (default 1%) above the trigger.

## Quality score (`backend/app/signals/scoring.py`)

The score is a checklist:

`score = 100 x earned weight / weight of checks whose inputs exist`

Checks with missing inputs are excluded, not counted as failures. **It is not a probability of profit.**

| Check | Weight | Full credit | Partial credit |
|---|---|---|---|
| trend_alignment | 20 | close > SMA50 > SMA200 | close > SMA50 only (50%) |
| ema_stack | 10 | EMA20 > EMA50 | - |
| rsi_zone | 15 | RSI 45-65 | RSI 40-45 or 65-70 (50%) |
| macd_momentum | 15 | histogram > 0 (2/3) and rising (1/3) | - |
| relative_volume | 10 | >= 1.2x | 0.8-1.2x (50%) |
| volatility_band | 10 | ATR 1-3.5% of price | - |
| above_vwap | 10 | LTP > intraday VWAP | excluded if VWAP is unknown |
| market_regime | 10 | NIFTY 50 > SMA50 | excluded if unknown |

## Signal labels (`backend/app/signals/labels.py`)

**BUY CANDIDATE.** A paper-trade candidate only, never a live order. Every one of these must hold:
- All setup conditions pass.
- The quote is **FRESH**: the market is open and the quote is no older than `stale_quote_seconds` (default 180 s).
- The price has crossed the trigger, but by no more than 1%.
- Score >= 60.
- Reward/risk >= 1.5.
- The risk manager sized at least 1 share.

**WATCH.** One of two cases applies:
- every setup condition passes and score >= 40; or
- it is a near-miss: at least 75% of conditions pass, score >= 60 and the trend is not DOWN.

And at least one BUY condition is missing:
- the setup is incomplete;
- the trigger has not been crossed;
- the price is too far above the trigger;
- the score is below the buy threshold;
- the risk manager rejected the trade; or
- the market is closed (the setup carries to the next session).

**NO TRADE.** The data is fine, but there is no qualifying setup, the stock fails the penny-price or liquidity filter, or the score is below 40.

**EXIT.** An open paper position hit any one of these:
- the stop-loss;
- the target;
- the square-off time (15:15, since there are no overnight positions);
- a carried-over position from a previous session, which is exited at the first fresh price;
- a manual close from the dashboard.

**DATA UNAVAILABLE.** No decision is made because:
- there are fewer than 60 valid candles;
- an indicator is missing;
- there is no quote; or
- the quote is STALE while the market is open.

Every signal stores its price, timestamp, source and freshness. It also stores the trigger, entry, stop, target, R:R, suggested quantity, estimated costs, strategy, score with breakdown, bullish and bearish reasons, invalidation conditions and risk notes.

## Risk manager (`backend/app/risk/manager.py`)

The risk manager is independent of the strategies. Every paper entry passes through it, whether it comes from the scheduler, a manual scan or the backtester.

**Default limits:**
- Risk per trade: 1% of equity, capped at ₹50.
- Daily loss limit: ₹50.
- One open position.
- At most 90% of equity in one position.
- Price >= ₹50.
- 20-day average traded value >= ₹20 crore.
- Quantity <= 0.1% of the 20-day average volume.
- Slippage: 5 bps on each side.
- No new entries after 14:45.
- Square-off at 15:15.

**Position size:**
1. `qty = risk budget / (entry fill - stop fill)`
   - `risk budget = min(equity x risk %, max ₹ risk, remaining daily-loss allowance)`
   - The fills include slippage.
2. Cap `qty` by available cash, the allocation cap and volume participation.
3. Reduce it until *loss at stop + estimated round-trip costs <= budget*.

If the quantity reaches zero, the trade is rejected.

**A trade is rejected if any of these hold:**
- invalid stop, or a stop wider than 10%;
- R:R below the minimum;
- penny stock or illiquid;
- quote not FRESH;
- market closed or after the entry cut-off;
- duplicate position or order;
- maximum positions reached;
- daily loss limit hit;
- zero quantity;
- a short (non-BUY) order.

**Protections** (`protections` in settings; each can be switched off by setting it to 0, or all at once with `enabled: false`). They only ever *block* entries, never add risk. The ideas are borrowed from freqtrade's Protections; the code is our own.
- **One entry per day** (`max_entries_per_day = 1`): after the first paper entry of the session, no more that day. The scanner tries the best-scored setup first.
- **Gain must cover costs** (`min_gain_to_cost_multiple = 3`): the expected gross gain at target must be at least 3x the estimated round-trip costs at the sized quantity.
- **Minimum order size** (`min_position_value_inr = 1000`): with the ₹5 minimum brokerage per order, tiny orders pay a large % in charges.
- **StoplossGuard** (`stoploss_guard_count = 2` in `stoploss_guard_days = 5`): pause all new entries after 2 stop-losses within 5 days. Square-offs do not count as stops.
- **LowProfitPairs** (`low_profit_min_trades = 2` in `low_profit_days = 30`): skip a symbol whose recent paper trades (at least 2) lost money net of costs.

The backtester applies the same protections, because it uses the same risk manager. On the 50-symbol, 2-year cached dataset (Dec 2024 to Dec 2026), they cut trades and losses roughly in half for both strategies (for example, breakout_20d: 203 trades and −₹3,123 down to 111 trades and −₹1,736). They did **not** make either strategy profitable: per-trade results stayed negative even before costs.

**Things that never happen:** leverage, margin, F&O, averaging down, martingale, or risk scaling after wins. The absolute ₹ cap keeps risk fixed even as equity grows.

## Transaction costs (`backend/app/risk/costs.py`)

All rates are estimates and are editable in Settings. Defaults for the NSE cash market:
- **Brokerage:** min(₹20, 0.1%) per order, with a ₹5 minimum per order (Angel One tariff, checked Dec 2026). On a ₹2,300 trade the minimum, not 0.1%, sets the brokerage.
- **STT:** intraday 0.025% on the sell side; delivery 0.1% on both sides.
- **Exchange transaction charge:** 0.0030699%.
- **SEBI fee:** 0.0001%.
- **Stamp duty:** intraday 0.003% on buys; delivery 0.015% on buys.
- **GST:** 18% on brokerage, exchange and SEBI charges.
- **DP charge:** ₹20 + GST on delivery sells.

A position that unintentionally survives past its session is costed as delivery. Verify every rate against your broker's current tariff.

## Backtesting (`backend/app/backtesting/engine.py`)

The backtester uses the same strategy, score, risk manager and cost model as live paper trading.

**Execution model:**
- The decision for day t uses bars <= t-1.
- Entry is at max(open, trigger) plus slippage.
- A gap of more than 1% above the trigger is skipped.
- Exit happens the same day:
  - **Stop** if the bar's low touches it. If both stop and target are touched in the same bar, the stop is assumed to come first, which is the conservative choice.
  - **Target** if the bar's high touches it.
  - **Close** otherwise.
- Missing candles are skipped, never filled.

**Reporting:**
- Results are reported for the full period, a 70% in-sample window and a 30% out-of-sample window. The rules are fixed and nothing is fitted.
- The benchmark is NIFTY 50 buy-and-hold when available.
- The exact dataset is saved as gzipped CSV with its SHA-256 for reproducibility.

**Edge check** (`backend/app/backtesting/validation.py`, numpy only). Every backtest result, and the live paper record (`GET /api/validation`, Portfolio tab, evening report), gets:
- **Net and gross P&L per trade with a 95% range**, from a day-block bootstrap (whole days are resampled, because same-day trades are related).
- **Probabilistic Sharpe Ratio (PSR):** the probability that the true per-trade Sharpe ratio is above zero, allowing for skew and fat tails.
- **Deflated Sharpe Ratio (DSR):** PSR against the Sharpe the best of N no-skill variants would show by luck. N is the number of distinct strategy variants ever backtested, logged in the `trials` table (strategy + trade-affecting settings + symbol list; fee corrections and repeat runs do not count as new variants).
- **Minimum track record length:** how many trades the current Sharpe would need before PSR reaches 95%. It is empty when the Sharpe is not above zero, because no number of trades would then confirm an edge.
- **Monte Carlo reshuffle** of trade order: a typical and a bad-case (95%) max drawdown and losing streak. This measures risk only, since total P&L never changes.
- **A plain verdict:** NEGATIVE EDGE / TOO FEW TRADES / NO EVIDENCE / EVIDENCE OF EDGE. "Evidence" needs at least 30 trades, a net 95% range above zero, and DSR >= 0.95.

References: Bailey & López de Prado, "The Sharpe Ratio Efficient Frontier" (2012) and "The Deflated Sharpe Ratio" (2014). The unit tests check the formulas against known properties: PSR is 0.5 at its threshold, PSR at MinTRL trades equals 95%, and the expected-max formula matches simulation within 5%.

**Known biases:**
- Survivorship: today's list of names is used for past dates.
- Daily-bar execution cannot see the intraday order of prices.

Treat results as hypothetical.
