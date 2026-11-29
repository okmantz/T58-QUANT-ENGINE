"""Rule-engine, evaluator and scorecard tests (PDF sections 7-10)."""
import numpy as np
import pytest

from app.objective_engine.adapters import days_from_daily_pnl
from app.objective_engine.bootstrap import draw_block_indices, rng_for
from app.objective_engine.daypath import DayPaths
from app.objective_engine.firm import REFERENCE_FIRM as F
from app.objective_engine.objective_a import evaluate_a
from app.objective_engine.rules import FAIL_DD, PASS, simulate_evaluation
from app.objective_engine.scorecard import V_FAIL, V_INSUF, scorecard_a
from app.objective_engine.suite import run_objective_suite


def _synth(mu, sd, n=1500, seed=5):
    x = np.random.default_rng(seed).normal(mu, sd, n)
    x = x - x.mean() + mu
    return days_from_daily_pnl(x, np.datetime64("2020-01-01") + np.arange(n))


def test_sprinter_matches_pdf_closed_form():
    a = evaluate_a(_synth(40, 400), F, effort="full", seed=3, with_replay=False)
    assert abs(a["p_pass"] - 0.718) < 0.02          # PDF close-only simulation 71.7%, closed form 68.9%


def test_grinder_matches_pdf():
    a = evaluate_a(_synth(25, 150), F, effort="full", seed=3, with_replay=False)
    assert abs(a["p_pass"] - 0.988) < 0.015


def test_zero_edge_pass_probability_is_D_over_T_plus_D():
    a = evaluate_a(_synth(0, 300, n=3000), F, effort="full", seed=1, with_replay=False)
    assert abs(a["p_pass"] - 2000 / 5000) < 0.04


def test_intraday_trailing_breach_uses_the_low():
    # one day closes +100 but dips -2500 intraday: static drawdown D=2000 must be breached by the LOW, not the close
    z = np.zeros(10)
    dp = DayPaths(np.datetime64("2020-01-01") + np.arange(10), z + 100, z + 150, z - 2500, z + 2600, np.ones(10, dtype=int), z, np.zeros(10, dtype=int), "trade_excursion")
    idx = np.arange(10)[None, :]
    out = simulate_evaluation(dp, idx, F.with_(daily_loss_limit=None), horizon=10)
    assert out.code[0] == FAIL_DD
    # with the firm's $1,500 daily limit the same dip is a DAILY-loss failure first
    from app.objective_engine.rules import FAIL_DAILY
    assert simulate_evaluation(dp, idx, F, horizon=10).code[0] == FAIL_DAILY


def test_scorecard_cannot_pass_below_standard_effort():
    dp = _synth(60, 300, n=1200)
    r = run_objective_suite(dp, F, effort="fast", seed=1, n_trials=5)
    for o in "ABC":
        assert r[o]["scorecard"]["verdict"] != "PASS"      # fast effort never qualifies


def test_decisive_fail_beats_insufficient():
    dp = _synth(-30, 400, n=800)
    r = run_objective_suite(dp, F, effort="fast", seed=1)
    assert r["A"]["scorecard"]["verdict"] == V_FAIL
    assert r["A"]["scorecard"]["score"] <= 59


def test_seed_reproducible():
    dp = _synth(40, 400, n=600)
    a1 = evaluate_a(dp, F, effort="fast", seed=9, with_replay=False)["p_pass"]
    a2 = evaluate_a(dp, F, effort="fast", seed=9, with_replay=False)["p_pass"]
    assert a1 == a2
