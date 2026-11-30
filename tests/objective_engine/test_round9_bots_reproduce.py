"""The round-9 bots (research/t58_final_bots/round9) score through THIS repo's objective engine exactly as the research report says.

Each bot's shipped day records (``daypaths.npz``: bar-marked daily close / high / low / max drawdown, and the trade table) are scored at full effort with the research seed;
the headline numbers must equal the ones in ``summary.json`` and no hard gate may fail. The ES close series the research run fed the regime splits is not shipped, so the
regime-dependent gates run without it; none of the headline numbers read it. A11 / B13 / C5 / C13 (plateau and permutation) are the gates the engine cannot rate on a stream
built from day records; the research report runs them separately and says so."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app.objective_engine.compliance import apply_firm_rules
from app.objective_engine.daypath import DayPaths
from app.objective_engine.firm import from_prop_rules
from app.objective_engine.suite import run_objective_suite
from app.prop.presets import get_preset

R9 = Path(__file__).resolve().parents[2] / "research" / "t58_final_bots" / "round9"
SEED, N_TRIALS = 2027, 19_497                        # research seed; 16,313 trials in rounds 1-8 plus 3,184 in round 9
EXPECTED_UNRATED = {"BOT-A": {"A11"}, "BOT-B": {"B13"}, "BOT-C": {"C5", "C13"}}
SUMMARY = json.loads((R9 / "summary.json").read_text())


class _Trade:
    """One trade for the rule replay (compliance.violation_counts reads entry_time, exit_time and contracts)."""
    __slots__ = ("entry_time", "exit_time", "contracts")

    def __init__(self, e, x, c):
        self.entry_time, self.exit_time, self.contracts = e, x, c


def _firm():
    return from_prop_rules(get_preset("lucid_50k").to_prop_rules(), name="lucid_50k")


def _load(bot: str):
    z = np.load(R9 / bot / "daypaths.npz", allow_pickle=False)
    dp = DayPaths(z["dates"].astype("datetime64[D]"), z["close"], z["high"], z["low"], z["maxdd"], z["n_trades"].astype(int), z["cost"], z["violations"].astype(int),
                  "bar_marked", z["t_pnl"], z["t_mae"], z["t_mfe"], z["t_cost"], z["t_day"].astype(int), {"builder": "r9dp"})
    dp.validate()
    if bot != "BOT-C":                                # A and B: replay the firm's flat-by-close and contract-cap rules against the real trade list (10 micros = 1 mini)
        tz = "America/New_York"
        en = pd.DatetimeIndex(z["t_entry"].astype("datetime64[ns]")).tz_localize(tz)
        ex = pd.DatetimeIndex(z["t_exit"].astype("datetime64[ns]")).tz_localize(tz)
        dp = apply_firm_rules(dp, [_Trade(a, b, n / 10.0) for a, b, n in zip(en, ex, z["t_n"].astype(float))], _firm())
    return dp


def _score(bot: str):
    obj = bot[-1]
    f = _firm()
    kw = {}
    if bot == "BOT-A":
        f = f.with_(funded_value=SUMMARY[bot]["summary"]["v_f"])      # A's funded value is set from B's expected net payouts
    if bot == "BOT-C":
        kw["K"] = 100_000.0
    res = run_objective_suite(_load(bot), f, objectives=obj, effort="full", seed=SEED, n_trials=N_TRIALS, market_close=None, permutation_p=None, trial_log_complete=True, **kw)
    return res[obj]


def _hard_fails(card) -> list:
    return [g["id"] for g in card["gates"] if g.get("status") == "FAIL" and g.get("kind") == "hard"]


def _unrated(card) -> set:
    return {g["id"] for g in card["gates"] if g.get("status") == "INSUFFICIENT"}


@pytest.mark.parametrize("bot", ["BOT-A", "BOT-B", "BOT-C"])
def test_shipped_day_records_are_a_clean_2581_session_stream(bot):
    z = np.load(R9 / bot / "daypaths.npz", allow_pickle=False)
    d = z["dates"]
    assert d.size == 2581 and str(d[0]) == "2016-11-24" and str(d[-1]) == "2026-11-20" and (np.diff(d.astype("int64")) > 0).all()
    for k in ("close", "high", "low", "maxdd", "n_trades", "cost", "violations"):
        assert z[k].shape == d.shape and np.isfinite(z[k]).all(), k
    assert (z["high"] >= z["close"] - 1e-9).all() and (z["low"] <= z["close"] + 1e-9).all() and (z["maxdd"] >= -1e-9).all()
    n = z["t_pnl"].size
    assert n > 1000 and all(z[k].shape == (n,) for k in ("t_mae", "t_mfe", "t_cost", "t_day"))
    assert int(z["n_trades"].sum()) == n
    if bot != "BOT-C":                                # C also holds Gate 27 across sessions, so it ships no entry / exit times to replay firm rules against
        assert all(z[k].shape == (n,) for k in ("t_entry", "t_exit", "t_n")) and (z["t_exit"] >= z["t_entry"]).all()


def test_bot_a_reproduces_the_research_numbers():
    res = _score("BOT-A")
    card, r, want = res["scorecard"], res["result"], SUMMARY["BOT-A"]["summary"]
    assert _hard_fails(card) == [] and _unrated(card) == EXPECTED_UNRATED["BOT-A"]
    assert r["p_pass"] == pytest.approx(want["p_pass"], abs=2e-3) and r["median_days_to_pass"] == want["median_days_to_pass"]
    assert r["roes"] == pytest.approx(want["roes"], rel=1e-2) and r["p_daily_loss_breach"] == pytest.approx(want["p_daily_loss_breach"], abs=2e-3)
    assert r["e_days_to_exit"] / r["p_pass"] == pytest.approx(want["T_f"], rel=1e-2)          # the round-9 target: expected trading days to funded
    assert r["e_days_to_exit"] / r["p_pass"] < 38.1                                           # beats the best earlier legs (round-8 BOT-A at $400)
    assert r["oos"]["ratio"] == pytest.approx(want["oos_ratio"], abs=1e-2) and r["oos"]["ratio"] >= 0.8       # holdout retention gate


def test_bot_b_reproduces_the_research_numbers():
    res = _score("BOT-B")
    card, r, want = res["scorecard"], res["result"], SUMMARY["BOT-B"]["summary"]
    assert _hard_fails(card) == [] and _unrated(card) == EXPECTED_UNRATED["BOT-B"]
    assert r["enp_h"] == pytest.approx(want["enp_h"], abs=5.0) and r["p_fp"] == pytest.approx(want["p_fp"], abs=2e-3) and r["S90"] == pytest.approx(want["S90"], abs=2e-3)
    assert r["median_days_to_first_payout"] == want["median_days_to_first_payout"]
    assert r["ruin_closed_form"] == pytest.approx(want["ruin_closed_form"], abs=2e-3)
    assert r["enp_h"] > 1220.0                                                                # beats the best earlier legs (round-8 BOT-A at $200)
    assert r["oos"]["enp_h"] == pytest.approx(want["oos_enp_h"], abs=5.0)


def test_bot_c_reproduces_the_research_numbers():
    res = _score("BOT-C")
    card, r, want = res["scorecard"], res["result"], SUMMARY["BOT-C"]["summary"]
    assert _hard_fails(card) == [] and _unrated(card) == EXPECTED_UNRATED["BOT-C"]
    assert r["net_profit"] == pytest.approx(want["net_profit"], abs=5.0) and r["pf_net"] == pytest.approx(want["pf_net"], abs=2e-3)
    assert r["pf_net_2x"] == pytest.approx(want["pf_net_2x"], abs=2e-3) and r["cagr"] == pytest.approx(want["cagr"], abs=1e-3)
    assert r["oos"]["calmar"] == pytest.approx(want["oos_calmar"], abs=2e-2) and r["oos"]["calmar"] > 2.15      # beats round-6 bot-pass legs at $500
    assert r["mc"]["mdd95_frac"] == pytest.approx(want["mdd95_frac"], abs=5e-3) and r["mc"]["mdd95_frac"] < 0.20
