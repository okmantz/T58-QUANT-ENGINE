"""Regression tests for the 2026-11-28 audit fixes of the objective-engine upgrade."""
from __future__ import annotations

import dataclasses
import math

import numpy as np
import pandas as pd
import pytest

from app.backtest.engine import Trade
from app.objective_engine.adapters import days_from_trades, firm_from_rules
from app.objective_engine.compliance import violation_counts
from app.objective_engine.firm import REFERENCE_FIRM
from app.objective_engine.regimes import labels_for_dates
from app.objective_engine.suite import run_objective_suite
from app.objectives import champion_rank_key
from app.optimize.refinement import compute_fitness
from app.prop.simulator import PropRules


def _trades(n_days=300, per_day=2, mu=30.0, seed=3, overnight_every=0):
    r = np.random.default_rng(seed)
    days = pd.bdate_range("2023-01-02", periods=n_days, tz="UTC")
    out, eq = [], 50000.0
    for i, d in enumerate(days):
        for k in range(per_day):
            e = d + pd.Timedelta(hours=14 + 2 * k)
            x = e + pd.Timedelta(minutes=30)
            if overnight_every and i % overnight_every == 0 and k == 1:
                x = e + pd.Timedelta(hours=20)          # crosses the 17:00 Chicago session roll
            pnl = float(r.normal(mu / per_day, 180))
            eq += pnl
            out.append(Trade(entry_time=e, exit_time=x, direction=1, entry_price=4000.0, exit_price=4000.0 + pnl / 50, size=1.0, pnl=pnl, pnl_pct=pnl / 50000,
                             exit_reason="tp", commission=4.5, equity_after=eq, initial_risk=150.0, worst_price=4000.0 - abs(pnl) / 50 - 1,
                             mfe_price=4000.0 + abs(pnl) / 50 + 1))
    return out


class _Stub:
    pass


@pytest.mark.parametrize("metric", ["objective_a_roes", "objective_b_enp", "objective_c_calmar"])
def test_objective_fitness_is_finite_with_rules(metric):
    v = compute_fitness({}, None, _Stub(), metric, trades=_trades(), prop_rules=PropRules())
    assert v is not None and math.isfinite(v) and v > -1e8


def test_objective_c_fitness_needs_no_prop_rules():
    v = compute_fitness({}, None, _Stub(), "objective_c_calmar", trades=_trades())
    assert math.isfinite(v)


def test_violations_are_computed_and_fail_flat_by_close():
    tr = _trades(overnight_every=10)
    firm = dataclasses.replace(REFERENCE_FIRM, flat_by_close=True)
    dp = days_from_trades(tr, firm=firm)
    assert int(dp.violations.sum()) >= 25
    clean = days_from_trades(_trades(), firm=firm)
    assert int(clean.violations.sum()) == 0
    # a firm that does not demand flat-by-close ignores the same holds
    off = dataclasses.replace(REFERENCE_FIRM, flat_by_close=False)
    assert int(days_from_trades(tr, firm=off).violations.sum()) == 0


def test_violation_counts_contract_cap_and_news_window():
    tr = _trades(n_days=40, per_day=1)
    firm = dataclasses.replace(REFERENCE_FIRM, flat_by_close=False, max_contracts=0, news_windows="08:00-09:10")
    dp = days_from_trades(tr)
    counts, detail = violation_counts(tr, firm, dp.dates)
    assert detail["news_windows"] > 0 and counts.sum() == detail["news_windows"] + detail["flat_by_close"] + detail["max_contracts"]


def test_from_prop_rules_maps_new_fields():
    f = firm_from_rules(PropRules())
    assert f.payout_cap_frac_of_profit in (None, 0.0) or f.payout_cap_frac_of_profit > 0
    assert isinstance(f.news_windows, str) and isinstance(f.payout_pins_floor_to_lock, bool)


def test_b_halves_have_two_regime_groups_and_scorecard_has_b7b():
    tr = _trades()
    firm = firm_from_rules(PropRules())
    dp = days_from_trades(tr, firm=firm)
    res = run_objective_suite(dp, firm, objectives=("B",), effort="standard", seed=3)
    ids = [g["id"] for g in res["B"]["scorecard"]["gates"]]
    assert "B7" in ids and "B7b" in ids


def test_b7b_is_insufficient_for_daily_series_without_trades():
    from app.objective_engine.adapters import days_from_daily_pnl
    s = np.random.default_rng(1).normal(40, 200, 400)
    dates = (np.datetime64("2023-01-02") + np.arange(400)).astype("datetime64[D]")
    dp = days_from_daily_pnl(s, dates)
    res = run_objective_suite(dp, firm_from_rules(PropRules()), objectives=("B",), effort="standard", seed=3)
    g = {x["id"]: x for x in res["B"]["scorecard"]["gates"]}
    assert g["B7b"]["status"] != "PASS"


def test_market_regimes_align_and_are_reported_for_a():
    tr = _trades()
    firm = firm_from_rules(PropRules())
    dp = days_from_trades(tr, firm=firm)
    mk = pd.Series(4000 + np.cumsum(np.random.default_rng(1).normal(0, 20, dp.n_days)), index=pd.DatetimeIndex(dp.dates))
    lab = labels_for_dates(dp.dates, mk, 3)
    assert lab is not None and lab.size == dp.n_days and set(np.unique(lab)) <= {-1, 0, 1, 2}
    res = run_objective_suite(dp, firm, objectives=("A",), effort="standard", seed=3, market_close=mk)
    assert res["meta"]["regime_source"] == "market"
    assert (res["A"]["result"].get("regimes") or {}).get("rows")


def test_strategy_pnl_regime_fallback_is_disclosed():
    tr = _trades()
    firm = firm_from_rules(PropRules())
    res = run_objective_suite(days_from_trades(tr, firm=firm), firm, objectives=("C",), effort="standard", seed=3)
    assert res["meta"]["regime_source"] == "strategy_pnl"
    assert any("circular" in d for d in res["meta"]["disclosures"])


def test_net_rank_key_measured_beats_legacy_and_lengths_match():
    legacy = {"net_objective": 5000.0, "edge_lb_r": 0.1}
    measured = {"objective_eval": {"objective": "C", "primary": 0.5}, "edge_lb_r": 0.0}
    k_l, k_m = champion_rank_key("NET", legacy), champion_rank_key("NET", measured)
    assert k_m > k_l
    assert len(champion_rank_key("NET", {})) == len(k_l)


def test_funded_payout_cap_fraction_reduces_payouts():
    from app.objective_engine.objective_b import evaluate_b
    tr = _trades(n_days=500, mu=120.0)
    f0 = dataclasses.replace(firm_from_rules(PropRules()), payout_cap_frac_of_profit=0.0)
    f1 = dataclasses.replace(f0, payout_cap_frac_of_profit=0.2)
    dp = days_from_trades(tr)
    a = evaluate_b(dp, f0, effort="standard", seed=5)
    b = evaluate_b(dp, f1, effort="standard", seed=5)
    assert b["enp_h"] <= a["enp_h"] + 1e-6
