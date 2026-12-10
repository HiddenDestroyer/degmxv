# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Edge statistics: PSR, DSR, MinTRL, bootstrap, Monte Carlo (checked against known properties)."""
import math

import numpy as np
import pytest

from app.backtesting import validation as v


def _normal(n, mu, sd, seed=1):
    return list(np.random.default_rng(seed).normal(mu, sd, n))


def test_moments_match_numpy_definitions():
    r = _normal(500, 0.1, 1.0)
    m = v.moments(r)
    a = np.asarray(r)
    assert m["sr"] == pytest.approx(a.mean() / a.std())
    assert m["skew"] == pytest.approx(((a - a.mean()) ** 3).mean() / a.std() ** 3)
    assert m["kurt"] == pytest.approx(((a - a.mean()) ** 4).mean() / a.std() ** 4)
    assert v.moments([1.0, 1.0, 1.0]) is None  # zero variance: no Sharpe
    assert v.moments([1.0]) is None


def test_psr_is_half_at_threshold_and_monotone():
    r = _normal(200, 0.05, 1.0)
    sr = v.moments(r)["sr"]
    assert v.psr(r, sr) == pytest.approx(0.5)
    assert v.psr(r, sr - 0.1) > 0.5 > v.psr(r, sr + 0.1)
    # Hand computation for a normal-ish sample
    m = v.moments(r)
    expect = 0.5 * (1 + math.erf(m["sr"] * math.sqrt(m["n"] - 1)
                                 / math.sqrt(1 - m["skew"] * m["sr"] + (m["kurt"] - 1) / 4 * m["sr"] ** 2) / math.sqrt(2)))
    assert v.psr(r) == pytest.approx(expect)


def test_min_track_record_reaches_target_confidence():
    """By construction PSR(0) at T = MinTRL equals 1 - alpha (same SR, skew, kurtosis)."""
    r = _normal(300, 0.15, 1.0, seed=3)
    m = v.moments(r)
    t = v.min_track_record(r, alpha=0.05)
    den = math.sqrt(1 - m["skew"] * m["sr"] + (m["kurt"] - 1) / 4 * m["sr"] ** 2)
    from statistics import NormalDist
    assert NormalDist().cdf(m["sr"] * math.sqrt(t - 1) / den) == pytest.approx(0.95)
    assert v.min_track_record(_normal(300, -0.2, 1.0)) is None  # negative Sharpe: never


def test_expected_max_sharpe_matches_simulation():
    """SR0 approximates E[max of N standard normals] scaled by sqrt(Var)."""
    rng = np.random.default_rng(0)
    for n in (10, 100):
        sim = rng.standard_normal((20000, n)).max(axis=1).mean()
        assert v.expected_max_sharpe(n, 1.0) == pytest.approx(sim, rel=0.05)
    assert v.expected_max_sharpe(1, 1.0) == 0.0
    assert v.expected_max_sharpe(50, 0.0) == 0.0


def test_dsr_is_stricter_with_more_trials():
    r = _normal(250, 0.12, 1.0, seed=5)
    p = v.psr(r)
    d10, d100 = v.dsr(r, 10, 0.01), v.dsr(r, 100, 0.01)
    assert p > d10 > d100
    assert v.dsr(r, 1, 0.01) == pytest.approx(p)


def test_bootstrap_ci_contains_mean_and_resamples_days():
    pnls = [10, -5, 8, -3, 12, -6, 4, -2] * 5
    days = [f"d{i // 2}" for i in range(len(pnls))]
    ci = v.bootstrap_mean_ci(pnls, days, n_boot=4000)
    assert ci["low"] < ci["mean"] < ci["high"] and ci["days"] == 20
    assert ci["mean"] == pytest.approx(np.mean(pnls))
    # Reproducible with the fixed seed
    assert v.bootstrap_mean_ci(pnls, days, n_boot=4000) == ci
    single = v.bootstrap_mean_ci([1.0, 2.0], ["d", "d"])
    assert single["low"] is None  # one day: no interval


def test_monte_carlo_risk_bounds():
    pnls = [-10.0] * 5 + [12.0] * 5
    mc = v.monte_carlo_risk(pnls, n_paths=1000)
    assert mc["actual_max_drawdown"] == pytest.approx(50.0)  # losses first in this order
    assert 10.0 <= mc["max_drawdown_p50"] <= mc["max_drawdown_p95"] <= 50.0
    assert 1 <= mc["losing_streak_p50"] <= mc["losing_streak_p95"] <= 5


def test_trial_key_ignores_fees_but_not_strategy_params():
    a = v.trial_key("s", {"target_r_multiple": 2.0, "fees": {"x": 1}}, ["B", "A"])
    b = v.trial_key("s", {"target_r_multiple": 2.0, "fees": {"x": 2}}, ["A", "B"])
    c = v.trial_key("s", {"target_r_multiple": 2.5, "fees": {"x": 1}}, ["A", "B"])
    assert a == b != c


def test_validate_verdicts():
    neg = [{"net_pnl": -8.0 + (i % 3), "gross_pnl": 1.0, "return_pct": -0.3 + (i % 3) * 0.04,
            "date": f"2026-11-{i % 28 + 1:02d}"} for i in range(40)]
    out = v.validate(neg)
    assert out["verdict"].startswith("NEGATIVE EDGE AFTER COSTS")
    assert out["costs_per_trade"] == pytest.approx(np.mean([1.0 - t["net_pnl"] for t in neg]), abs=0.01)
    few = neg[:5]
    few[0] = dict(few[0], net_pnl=30.0, return_pct=1.2)
    assert v.validate(few)["verdict"].startswith(("TOO FEW", "NEGATIVE"))
    assert v.validate([])["verdict"].startswith("NO TRADES")
    two = [dict(neg[0], date="2026-11-01"), dict(neg[1], date="2026-11-02")]
    assert v.validate(two)["verdict"].startswith("TOO FEW")  # never a verdict from 2 trades
