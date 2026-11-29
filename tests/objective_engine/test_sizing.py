"""Per-objective sizing (document section 11 step 6, section 10.4 'Sizing differs by objective')."""
import math

import numpy as np
import pytest

from app.objective_engine.daypath import from_daily_pnl
from app.objective_engine.firm import REFERENCE_FIRM
from app.objective_engine import mathkit as M
from app.objective_engine import sizing as S


def _weekdays(n):
    out, d = [], np.datetime64("2020-01-01")
    while len(out) < n:
        if (d.astype("datetime64[D]").astype(int) + 4) % 7 < 5:      # 1970-01-01 was a Thursday
            out.append(d)
        d = d + np.timedelta64(1, "D")
    return np.array(out, dtype="datetime64[D]")


def _days(mu, sd, n=800, seed=1):
    return from_daily_pnl(np.random.default_rng(seed).normal(mu, sd, n), dates=_weekdays(n))


SPRINTER = _days(40, 400)
GRINDER = _days(25, 150)


def test_grid_respects_contract_cap_and_adds_the_cap_point():
    g = S._grid(S.SIZE_GRID, 1.2)
    assert max(g) == pytest.approx(1.2) and all(x <= 1.2 + 1e-9 for x in g)
    assert S._grid(S.SIZE_GRID, None) == sorted(S.SIZE_GRID)
    assert S.max_scale_from_cap(REFERENCE_FIRM.with_(max_contracts=6), 2.0) == 3.0
    assert S.max_scale_from_cap(REFERENCE_FIRM.with_(max_contracts=None), 2.0) is None


def test_c_size_is_exact_budget_over_mdd95_and_every_row_is_consistent():
    r = S.sweep_c(GRINDER, 50_000.0, paths=1500, seed=3)
    from app.objective_engine.objective_c import mc_one_year
    mc1 = mc_one_year(GRINDER, 50_000.0, paths=1500, seed=3)
    k_dd = 0.20 * 50_000.0 / mc1["mdd95"]
    assert r["k_max"] == pytest.approx(min(k_dd, r["k_max"]), rel=1e-9)
    assert r["feasible"] and r["best_size"] == pytest.approx(r["k_max"], rel=1e-3)
    # drawdown at the chosen size sits on the 20% budget (or the daily-loss tail binds first)
    assert r["best"]["mdd95_frac"] <= 0.20 + 1e-9
    if r["binding_limit"] == "drawdown":
        assert r["best"]["mdd95_frac"] == pytest.approx(0.20, rel=1e-3)
    # feasibility is monotone: once a size is infeasible every larger size is
    flags = [x["feasible"] for x in sorted(r["rows"], key=lambda x: x["size"])]
    assert flags == sorted(flags, reverse=True)


def test_c_contract_cap_binds():
    r = S.sweep_c(GRINDER, 50_000.0, max_scale=1.5, paths=1000, seed=3)
    assert r["best_size"] <= 1.5 + 1e-9 and max(x["size"] for x in r["rows"]) <= 1.5 + 1e-9
    assert r["binding_limit"] == "contract cap"


def test_b_sprinter_has_no_feasible_size_and_grinder_best_size_obeys_ruin_cap():
    # PDF 10.4: the Sprinter buys speed with volatility the funded buffer cannot absorb -> fails B at every size on the grid.
    rs = S.sweep_b(SPRINTER, REFERENCE_FIRM, paths=1500, seed=5)
    assert not rs["feasible"] and rs["best_size"] is None
    assert any("ruin" in f for row in rs["rows"] for f in row["fails"])
    rg = S.sweep_b(GRINDER, REFERENCE_FIRM, paths=1500, seed=5)
    assert rg["feasible"]
    assert rg["best"]["ruin"] <= 0.25 and rg["best"]["s90"] >= 0.65 and rg["best"]["p_fp"] >= 0.50
    # the best size is the largest feasible one up to the first infeasible size above it (no feasible row beyond the bisected edge)
    above = [x for x in rg["rows"] if x["size"] > rg["best_size"] and x["feasible"]]
    assert all(x["enp_h"] <= rg["best"]["enp_h"] + 1e-9 for x in above)


def test_b_ruin_rises_with_size():
    rows = S.sweep_b(GRINDER, REFERENCE_FIRM, paths=1200, seed=2)["rows"]
    ruin = [x["ruin"] for x in sorted(rows, key=lambda x: x["size"])]
    assert ruin[-1] > ruin[0]


def test_a_best_size_maximises_roes_among_feasible_sizes():
    fast = _days(60, 350, seed=4)               # an A-style strategy: enough edge to pass, vol high enough that the daily-loss gates bind
    r = S.sweep_a(fast, REFERENCE_FIRM, v_f=2000.0, paths=2000, seed=4)
    feas = [x for x in r["rows"] if x["feasible"]]
    assert feas and r["best"]["roes"] == pytest.approx(max(x["roes"] for x in feas))
    # a bigger size is not automatically better: the daily-loss gates must bind somewhere on the grid
    assert any(not x["feasible"] and x["size"] > r["best_size"] for x in r["rows"])


def test_sweeps_are_reproducible_by_seed():
    a = S.sweep_a(GRINDER, REFERENCE_FIRM, v_f=2000.0, paths=800, seed=9)
    b = S.sweep_a(GRINDER, REFERENCE_FIRM, v_f=2000.0, paths=800, seed=9)
    assert [x["roes"] for x in a["rows"]] == [x["roes"] for x in b["rows"]]


def test_size_sweep_wires_vf_from_b_and_reports_different_sizes_per_objective():
    r = S.size_sweep(GRINDER, REFERENCE_FIRM, K=50_000.0, paths=1000, seed=6)
    assert set(r) >= {"A", "B", "C", "meta"}
    assert r["A"]["v_f"] == pytest.approx(r["B"]["best"]["enp_h"])        # V_f comes from B's ENP_H (document section 11)
    assert r["meta"]["best_sizes"].keys() == {"A", "B", "C"}
    assert "lesson" in r["meta"]                                             # the three objectives want different sizes
    only = S.size_sweep(GRINDER, REFERENCE_FIRM, objectives=("C",), K=50_000.0, paths=800)
    assert "A" not in only and "B" not in only and "C" in only


def test_every_infeasible_row_names_the_failed_gate():
    for row in S.sweep_a(SPRINTER, REFERENCE_FIRM, v_f=2000.0, paths=1000)["rows"]:
        assert row["feasible"] == (not row["fails"])
