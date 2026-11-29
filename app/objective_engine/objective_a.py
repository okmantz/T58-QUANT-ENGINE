"""Objective A -- Evaluation Pass (document sections 3, 8.2, 10.1).

A is a race: reach +T before touching -D or any other rule line, fast and cheap. The decisive quantity is the pass probability from a
rule-faithful simulation of whole trading days; win rate, profit factor and EV only describe the trades that feed it. The optimisation
target is ROES = P_pass x V_f / C_attempt, where time enters through the monthly fee.
"""
from __future__ import annotations

import math
from typing import Optional

import numpy as np

from . import mathkit as M
from .bootstrap import EFFORT_FULL, Effort, draw_block_indices, get_effort, rng_for, two_layer
from .daypath import DayPaths
from .diagnostics import day_stats, equity_path_mdd, trade_stats
from .firm import FirmProfile
from .rules import PASS, replay_start_indices, simulate_evaluation

DEFAULT_HORIZON = 400          # trading days a path may run when the firm sets no time limit
UNRESOLVED_WARN = 0.02


def horizon_for(firm: FirmProfile, horizon: Optional[int] = None) -> int:
    if firm.max_days:
        return int(firm.max_days)
    return int(horizon or DEFAULT_HORIZON)


def _core(days: DayPaths, firm: FirmProfile, idx: np.ndarray, L: int) -> dict:
    out = simulate_evaluation(days, idx, firm, horizon=L)
    s = out.summary()
    s["roes_parts"] = M.roes(s["p_pass"], firm.funded_value, firm.eval_fee_fixed, firm.monthly_fee, s["e_days_to_exit"])
    return s


def pass_point(days: DayPaths, firm: FirmProfile, *, paths: int, seed: int, stream: int = 1, horizon: Optional[int] = None,
               start_pool: Optional[np.ndarray] = None) -> dict:
    """Point estimate of the evaluation on ``paths`` day-block bootstrap paths."""
    L = horizon_for(firm, horizon)
    rng = rng_for(seed, stream)
    idx = draw_block_indices(rng, days.n_days, L, paths, start_pool=start_pool)
    s = _core(days, firm, idx, L)
    s["horizon"] = L
    return s


def pass_bounds(days: DayPaths, firm: FirmProfile, v_f: float, *, outer: int, inner: int, seed: int, stream: int = 2,
                horizon: Optional[int] = None) -> dict:
    L = horizon_for(firm, horizon)

    def stat(idx):
        out = simulate_evaluation(days, idx, firm, horizon=L)
        s = out.summary()
        c_att = firm.attempt_cost(s["e_days_to_exit"])
        r = (s["p_pass"] * v_f / c_att) if c_att > 0 else math.inf
        return {"p_pass": s["p_pass"], "e_days": s["e_days_to_exit"], "p_dll": s["p_daily_breach"], "roes": r,
                "p_timeout": s["p_timeout"], "median_days": s["median_days_to_pass"]}

    tl = two_layer(days.n_days, L, stat, outer=outer, inner=inner, seed=seed, stream=stream)
    return tl


def rolling_start(days: DayPaths, firm: FirmProfile, *, horizon: Optional[int] = None, stride: int = 1) -> dict:
    """Rolling-start replay (9.2): an evaluation started on EVERY historical day, real sequence, frozen parameters. Rows whose history ends
    before the attempt resolves are excluded and counted, never scored as fails."""
    L = horizon_for(firm, horizon)
    n = days.n_days
    if n < 20:
        return {"pass_rate": None, "n_starts": 0, "n_resolved": 0, "coverage": 0.0}
    idx, valid = replay_start_indices(n, min(L, n), stride)
    out = simulate_evaluation(days, idx, firm, horizon=min(L, n), valid_len=valid)
    v = out.valid_mask()
    nres = int(v.sum())
    if nres == 0:
        return {"pass_rate": None, "n_starts": int(idx.shape[0]), "n_resolved": 0, "coverage": 0.0}
    return {"pass_rate": float((out.code[v] == PASS).mean()), "n_starts": int(idx.shape[0]), "n_resolved": nres, "coverage": nres / idx.shape[0],
            "median_days_to_pass": float(np.median(out.exit_day[v][out.code[v] == PASS])) if (out.code[v] == PASS).any() else None,
            "p_daily_breach": float(out.daily_breach[v].mean()), "violations": int((out.code[v] == 6).sum())}


def pass_by_regime(days: DayPaths, firm: FirmProfile, labels: np.ndarray, *, paths: int, seed: int, horizon: Optional[int] = None, source: str = "") -> dict:
    """Document 9.2: "A reports P_pass by regime, because evaluations are short and can land in any of them" (report only, never a gate). An
    evaluation is started on days of one volatility regime; the path then runs on."""
    rows = []
    for g in sorted({int(x) for x in labels if x >= 0}):
        pool = np.nonzero(labels == g)[0]
        if pool.size < 40:
            continue
        o = pass_point(days, firm, paths=paths, seed=seed, stream=21 + g, horizon=horizon, start_pool=pool)
        rows.append({"regime": g, "n_days": int(pool.size), "p_pass": o["p_pass"], "roes": o["roes_parts"]["roes"], "e_days": o["e_days_to_exit"]})
    return {"source": source, "rows": rows, "spread_pts": (max(r["p_pass"] for r in rows) - min(r["p_pass"] for r in rows)) * 100.0 if len(rows) >= 2 else None}


def evaluate_a(days: DayPaths, firm: FirmProfile, *, effort="full", seed: int = 7, v_f: Optional[float] = None, v_f_source: str = "firm_profile",
               oos: Optional[DayPaths] = None, horizon: Optional[int] = None, with_replay: bool = True, skip_bounds_if_hopeless: bool = True,
               regime_labels: Optional[np.ndarray] = None, regime_source: str = "") -> dict:
    """Full Objective-A measurement of ``days`` (the development window) under ``firm``. Returns a JSON-safe dict (see keys below)."""
    eff: Effort = get_effort(effort)
    vf = float(v_f if v_f is not None else firm.funded_value)
    L = horizon_for(firm, horizon)
    firm_v = firm.with_(funded_value=vf)
    point = pass_point(days, firm_v, paths=eff.paths, seed=seed, horizon=L)
    parts = point["roes_parts"]
    floor = M.pass_floor(parts["c_attempt"], vf)
    res: dict = {"objective": "A", "effort": eff.to_dict(), "seed": int(seed), "horizon_days": L, "v_f": vf, "v_f_source": v_f_source,
                 "firm_profile_id": firm.profile_id, "path_quality": days.path_quality, "n_days": days.n_days, "n_trades": days.n_trade_total,
                 "point": {k: v for k, v in point.items() if k != "roes_parts"}, "p_pass": point["p_pass"], "e_days_to_exit": point["e_days_to_exit"],
                 "median_days_to_pass": point["median_days_to_pass"], "roes": parts["roes"], "c_attempt": parts["c_attempt"], "c_pass": parts["c_pass"],
                 "p_pass_floor": floor, "p_daily_loss_breach": point["p_daily_breach"], "p_timeout": point["p_timeout"],
                 "p_unresolved": point["p_unresolved"], "p_rule_violation": point["p_rule"], "p_blocked_after_target": point["p_blocked_after_target"],
                 "notes": []}
    if point["p_unresolved"] > UNRESOLVED_WARN:
        res["notes"].append(f"{point['p_unresolved']:.1%} of paths were still unresolved after {L} days; they count as non-passes and as {L} days of fees.")
    # --- lower bound (two-layer). A strategy whose POINT estimate is already below the floor cannot have a lower bound above it.
    hopeless = skip_bounds_if_hopeless and point["p_pass"] < floor
    if hopeless:
        res["bounds"] = None
        res["p_pass_lower"] = None
        res["p_pass_lower_upper_limit"] = point["p_pass"]
        res["bounds_skipped"] = "point estimate already below the pass-probability floor"
        res["roes_lower"] = None
    else:
        tl = pass_bounds(days, firm_v, vf, outer=eff.outer, inner=eff.inner, seed=seed, horizon=L)
        res["bounds"] = {k: tl[k] for k in ("outer", "inner", "q", "seed", "block", "lower", "upper", "median")}
        res["p_pass_lower"] = tl["lower"]["p_pass"]
        res["roes_lower"] = tl["lower"]["roes"]
        res["p_dll_upper"] = tl["upper"]["p_dll"]
        res["bounds_skipped"] = None
    res["bounds_qualifies"] = bool(eff.qualifies and not hopeless) or bool(hopeless)
    # --- DLX and daily-loss exposure from the real day records
    if firm.daily_loss_limit:
        res["dlx"] = M.dlx(days.daily_losses(), firm.daily_loss_limit)
        res["p_day_breach_empirical"] = float((days.low <= -firm.daily_loss_limit).mean())
    else:
        res["dlx"] = 0.0
    res["rule_violation_days"] = int(days.violations.sum())
    res["active_rate"] = days.active_rate
    # --- replay vs MC (a large gap signals model error or regime dependence)
    if with_replay:
        res["replay"] = rolling_start(days, firm_v, horizon=L)
        rp = res["replay"].get("pass_rate")
        res["replay_gap_pts"] = None if rp is None else abs(rp - point["p_pass"]) * 100.0
    # --- out-of-sample retention
    if oos is not None and oos.n_days >= 20:
        o = pass_point(oos, firm_v, paths=min(eff.paths, 6000), seed=seed, stream=5, horizon=L)
        res["oos"] = {"n_days": oos.n_days, "p_pass": o["p_pass"], "ratio": (o["p_pass"] / point["p_pass"]) if point["p_pass"] > 0 else None,
                      "roes": o["roes_parts"]["roes"], "p_daily_loss_breach": o["p_daily_breach"]}
    # --- P_pass by volatility regime (report only)
    if regime_labels is not None and regime_labels.size == days.n_days and (regime_labels >= 0).sum() >= 80:
        res["regimes"] = pass_by_regime(days, firm_v, regime_labels, paths=min(eff.paths, 4000), seed=seed, horizon=L, source=regime_source)
    # --- closed form (screening only) for transparency
    st = days.stats()
    if st["sigma_d"] > 0:
        res["closed_form"] = {"p_pass": M.pass_probability_closed(st["mu_d"], st["sigma_d"], firm.profit_target, firm.drawdown),
                              "e_days": M.expected_days_to_exit(st["mu_d"], st["sigma_d"], firm.profit_target, firm.drawdown, firm.min_trading_days),
                              "min_edge_for_35pct": M.min_edge_for_target(0.35, st["sigma_d"], firm.profit_target, firm.drawdown)}
    res["diagnostics"] = {"days": day_stats(days, firm), "trades": trade_stats(days), "worst_marked_drawdown": equity_path_mdd(days)}
    return res


def evaluate_a_stress(days: DayPaths, firm: FirmProfile, m: float, v_f: float, *, effort="full", seed: int = 7, horizon: Optional[int] = None) -> dict:
    """The A hard gates re-measured at ``m`` x costs (1.5 for A, document 9.1). Same seed and effort as the base run."""
    d2 = days.with_cost_multiplier(m)
    r = evaluate_a(d2, firm, effort=effort, seed=seed, v_f=v_f, horizon=horizon, with_replay=True)
    r["cost_multiplier"] = m
    return r
