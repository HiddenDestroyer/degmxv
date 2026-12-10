# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Is the edge real, or luck? Statistics for judging a strategy after costs.

Everything here is plain numpy + ``statistics.NormalDist`` (no scipy). Formulas:

* Probabilistic Sharpe Ratio (Bailey & Lopez de Prado, 2012):
  ``PSR(SR*) = Phi((SR - SR*) * sqrt(T - 1) / sqrt(1 - g3*SR + (g4 - 1)/4 * SR^2))``
  where SR is the per-observation Sharpe ratio, T the number of observations,
  g3 the skewness and g4 the raw (non-excess) kurtosis of the returns.
* Deflated Sharpe Ratio (Bailey & Lopez de Prado, 2014): ``DSR = PSR(SR0)`` with
  ``SR0 = sqrt(Var[SR_n]) * ((1 - gamma) * Phi^-1(1 - 1/N) + gamma * Phi^-1(1 - 1/(N e)))``,
  the Sharpe ratio expected from the *best* of N unskilled trials (gamma = Euler's constant).
  N and Var[SR_n] come from the ``trials`` table, which logs every backtest variant run.
* Minimum Track Record Length (Bailey & Lopez de Prado, 2012):
  ``MinTRL = 1 + (1 - g3*SR + (g4 - 1)/4 * SR^2) * (z_alpha / (SR - SR*))^2``.
  By construction PSR(SR*) evaluated at T = MinTRL equals 1 - alpha (unit-tested).
* Day-block bootstrap of the mean P&L per trade: same-day trades share market
  conditions, so whole days are resampled, not single trades.
* Monte Carlo reshuffle of trade order: total P&L never changes, so this measures
  risk (drawdown, losing streaks), not edge.

All Sharpe ratios here are *per trade* and not annualised.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from statistics import NormalDist

import numpy as np

_N = NormalDist()
EULER_GAMMA = 0.5772156649015329
MIN_TRADES_TO_JUDGE = 30  # needed before a positive verdict
MIN_TRADES_FOR_ANY_VERDICT = 10
MIN_DAYS_FOR_ANY_VERDICT = 5

# Runtime settings that do not change which trades a backtest takes. They are left out
# of the trial hash so that, e.g., a fee correction does not count as a new strategy variant.
_NON_STRATEGY_KEYS = {"fees", "telegram_alerts", "watchlist", "stale_quote_seconds", "monitoring_interval_min",
                      "auto_paper_trade", "allow_overnight", "starting_capital"}


def _clean(x) -> np.ndarray:
    a = np.asarray([v for v in x if v is not None], dtype=float)
    return a[np.isfinite(a)]


def moments(returns) -> dict | None:
    """Per-observation mean, std (population), Sharpe, skewness and raw kurtosis."""
    r = _clean(returns)
    if len(r) < 2:
        return None
    mu, sd = float(r.mean()), float(r.std())
    if sd <= 1e-12:
        return None
    z = (r - mu) / sd
    return {"n": len(r), "mean": mu, "std": sd, "sr": mu / sd,
            "skew": float((z ** 3).mean()), "kurt": float((z ** 4).mean())}


def _sr_denominator(sr: float, skew: float, kurt: float) -> float:
    v = 1 - skew * sr + (kurt - 1) / 4 * sr ** 2
    return math.sqrt(v) if v > 0 else float("nan")


def psr(returns, sr_star: float = 0.0) -> float | None:
    m = moments(returns)
    if m is None or m["n"] < 3:
        return None
    den = _sr_denominator(m["sr"], m["skew"], m["kurt"])
    if not math.isfinite(den):
        return None
    return _N.cdf((m["sr"] - sr_star) * math.sqrt(m["n"] - 1) / den)


def expected_max_sharpe(n_trials: int, var_sr: float) -> float:
    """Sharpe ratio the best of ``n_trials`` zero-skill variants would show by chance."""
    if n_trials <= 1 or not (var_sr > 0):
        return 0.0
    a = _N.inv_cdf(1 - 1 / n_trials)
    b = _N.inv_cdf(1 - 1 / (n_trials * math.e))
    return math.sqrt(var_sr) * ((1 - EULER_GAMMA) * a + EULER_GAMMA * b)


def dsr(returns, n_trials: int, var_sr: float) -> float | None:
    return psr(returns, expected_max_sharpe(n_trials, var_sr))


def min_track_record(returns, sr_star: float = 0.0, alpha: float = 0.05) -> float | None:
    """Trades needed before PSR(sr_star) can reach 1 - alpha. None if SR <= sr_star
    (no track record length is enough when the observed Sharpe is not above the bar)."""
    m = moments(returns)
    if m is None or m["sr"] <= sr_star:
        return None
    den = _sr_denominator(m["sr"], m["skew"], m["kurt"])
    if not math.isfinite(den):
        return None
    return 1 + den ** 2 * (_N.inv_cdf(1 - alpha) / (m["sr"] - sr_star)) ** 2


def bootstrap_mean_ci(pnls, days, n_boot: int = 10_000, conf: float = 0.95, seed: int = 7) -> dict | None:
    """Confidence interval for the mean P&L per trade, resampling whole days."""
    pairs = [(p, d) for p, d in zip(pnls, days) if p is not None and math.isfinite(p)]
    if len(pairs) < 2:
        return None
    by_day: dict = defaultdict(list)
    for p, d in pairs:
        by_day[d].append(p)
    sums = np.array([sum(v) for v in by_day.values()])
    counts = np.array([len(v) for v in by_day.values()])
    mean = float(sums.sum() / counts.sum())
    if len(sums) < 2:
        return {"mean": mean, "low": None, "high": None, "days": len(sums), "conf": conf}
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(sums), size=(n_boot, len(sums)))
    means = sums[idx].sum(axis=1) / counts[idx].sum(axis=1)
    lo, hi = np.quantile(means, [(1 - conf) / 2, 1 - (1 - conf) / 2])
    return {"mean": mean, "low": float(lo), "high": float(hi), "days": len(sums), "conf": conf}


def _max_drawdown_rows(paths: np.ndarray) -> np.ndarray:
    eq = np.concatenate([np.zeros((paths.shape[0], 1)), np.cumsum(paths, axis=1)], axis=1)
    return (np.maximum.accumulate(eq, axis=1) - eq).max(axis=1)


def _longest_losing_streak(pnls: np.ndarray) -> int:
    best = cur = 0
    for p in pnls:
        cur = cur + 1 if p < 0 else 0
        best = max(best, cur)
    return best


def monte_carlo_risk(pnls, n_paths: int = 2000, seed: int = 7) -> dict | None:
    """Reshuffle trade order: range of max drawdown and losing streak (Rs, trades)."""
    a = _clean(pnls)
    if len(a) < 2:
        return None
    rng = np.random.default_rng(seed)
    paths = rng.permuted(np.tile(a, (n_paths, 1)), axis=1)
    dd = _max_drawdown_rows(paths)
    streaks = np.array([_longest_losing_streak(row) for row in paths[: min(n_paths, 500)]])
    return {"actual_max_drawdown": float(_max_drawdown_rows(a[None, :])[0]),
            "max_drawdown_p50": float(np.quantile(dd, 0.5)), "max_drawdown_p95": float(np.quantile(dd, 0.95)),
            "actual_losing_streak": _longest_losing_streak(a),
            "losing_streak_p50": int(np.quantile(streaks, 0.5)), "losing_streak_p95": int(np.quantile(streaks, 0.95)),
            "paths": n_paths}


def trial_key(strategy: str, params: dict, symbols) -> str:
    p = {k: v for k, v in (params or {}).items() if k not in _NON_STRATEGY_KEYS}
    blob = json.dumps({"strategy": strategy, "params": p, "symbols": sorted(symbols or [])},
                      sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def _r(x, nd=4):
    return round(x, nd) if isinstance(x, float) and math.isfinite(x) else x


def validate(trades: list[dict], n_trials: int = 1, var_sr: float = 0.0) -> dict:
    """Full edge report for a list of trades.

    Each trade dict needs ``net_pnl``, ``gross_pnl``, ``return_pct`` (net % of position
    value) and ``date`` (session date, used for day-block bootstrap).
    """
    rets = [t.get("return_pct") for t in trades]
    net = [t.get("net_pnl") for t in trades]
    gross = [t.get("gross_pnl") for t in trades]
    days = [t.get("date") for t in trades]
    m = moments(rets)
    sr0 = expected_max_sharpe(n_trials, var_sr)
    out = {
        "trades": len(trades),
        "sharpe_per_trade": _r(m["sr"]) if m else None,
        "skew": _r(m["skew"]) if m else None,
        "kurtosis": _r(m["kurt"]) if m else None,
        "psr": _r(psr(rets)),
        "n_trials": n_trials,
        "sr_expected_max_by_luck": _r(sr0),
        "dsr": _r(psr(rets, sr0)),
        "min_track_record_trades": (math.ceil(v) if (v := min_track_record(rets)) is not None else None),
        "net_per_trade_ci": _round_ci(bootstrap_mean_ci(net, days)),
        "gross_per_trade_ci": _round_ci(bootstrap_mean_ci(gross, days)),
        "costs_per_trade": (round(sum(g - n for g, n in zip(gross, net) if g is not None and n is not None)
                                  / len(trades), 2) if trades else None),
        "monte_carlo": _round_mc(monte_carlo_risk(net)),
    }
    out["verdict"] = verdict(out)
    return out


def _round_ci(ci: dict | None) -> dict | None:
    if not ci:
        return ci
    return {k: (round(v, 2) if isinstance(v, float) and k != "conf" else v) for k, v in ci.items()}


def _round_mc(mc: dict | None) -> dict | None:
    return {k: (round(v, 2) if isinstance(v, float) else v) for k, v in mc.items()} if mc else mc


def verdict(v: dict) -> str:
    n = v["trades"]
    ci = v.get("net_per_trade_ci") or {}
    lo, hi = ci.get("low"), ci.get("high")
    need = v.get("min_track_record_trades")
    if n == 0:
        return "NO TRADES: nothing to judge yet."
    if n < MIN_TRADES_FOR_ANY_VERDICT or (ci.get("days") or 0) < MIN_DAYS_FOR_ANY_VERDICT:
        return (f"TOO FEW TRADES TO JUDGE ({n} trades on {ci.get('days') or 0} days); a range built from so little "
                f"data is not meaningful.")
    if hi is not None and hi < 0:
        return (f"NEGATIVE EDGE AFTER COSTS: the 95% range for net P&L per trade is entirely below zero "
                f"(Rs {lo} to Rs {hi}, {n} trades).")
    if n < MIN_TRADES_TO_JUDGE:
        more = f"; at the current Sharpe about {need} trades would be needed" if need else \
            "; the observed Sharpe is not above zero, so no number of trades would confirm an edge"
        return f"TOO FEW TRADES TO JUDGE ({n} < {MIN_TRADES_TO_JUDGE}){more}."
    if lo is not None and lo > 0 and (v.get("dsr") or 0) >= 0.95:
        return (f"EVIDENCE OF EDGE AFTER COSTS: net P&L per trade Rs {lo} to Rs {hi} (95%), "
                f"deflated Sharpe {v['dsr']} over {v['n_trials']} trial(s). Still not a guarantee.")
    return (f"NO EVIDENCE OF EDGE AFTER COSTS: net P&L per trade Rs {lo} to Rs {hi} (95%) includes zero "
            f"or the deflated Sharpe ({v.get('dsr')}) is below 0.95.")
