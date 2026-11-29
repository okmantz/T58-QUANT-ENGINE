"""run_objective_suite: one call measures a strategy against Objectives A, B and C and returns three scorecards.

ORDER (document section 11): B first (it yields ENP_H, the value of a funded account), A next (ROES needs V_f and the cost per pass),
C last. Each objective gets its own sealed chronological holdout (A 20%, B 25%, C 30%). Costs are stressed at 1.5x (A, B) and 2x (C).

INPUT: a ``DayPaths`` (build it with ``adapters.days_from_trades`` / ``days_from_daily_pnl``) and a ``FirmProfile``. Nothing here reads files.
"""
from __future__ import annotations

import math
from typing import Callable, Dict, Optional, Sequence

import numpy as np

from . import mathkit as M
from .bootstrap import get_effort
from .daypath import DayPaths
from .firm import FirmProfile
from .objective_a import evaluate_a, evaluate_a_stress
from .objective_b import evaluate_b, evaluate_b_stress, fold_replay_b, walk_forward_folds
from .objective_c import evaluate_c, evaluate_c_stress
from .plateau import plateau_test
from .regimes import labels_for_dates, regime_from_pnl
from .scorecard import scorecard_a, scorecard_b, scorecard_c

HOLDOUT_FRAC = {"A": 0.20, "B": 0.25, "C": 0.30}
EMBARGO_DAYS = 10


def _split(days: DayPaths, frac: float):
    return days.split_chronological(frac, EMBARGO_DAYS)


def regime_labels(dev: DayPaths, groups: int, market_close=None) -> tuple:
    """``(labels, source)``. Document 9.2: trailing 20-day realised VOLATILITY ranked against an expanding history. The MARKET's volatility is used
    when a daily close series is supplied; otherwise the strategy's own P&L volatility is the labelled fallback (it is circular: the days a
    strategy makes or loses most are the days it is most volatile)."""
    if market_close is not None:
        lab = labels_for_dates(dev.dates, market_close, groups)
        if lab is not None and (lab >= 0).sum() >= 80:
            return lab, "market"
    return regime_from_pnl(dev.close, groups), "strategy_pnl"


def run_objective_suite(days: DayPaths, firm: FirmProfile, *, objectives: Sequence[str] = ("A", "B", "C"), effort="full", seed: int = 7, K: Optional[float] = None,
                        v_f_source: str = "from_B", n_trials: Optional[int] = None, trial_log_complete: Optional[bool] = None, holdout_uses: int = 0,
                        permutation_p: Optional[float] = None, plateau_metric: Optional[Callable[[str, dict], float]] = None, base_params: Optional[dict] = None,
                        plateau_keys: Optional[Sequence[str]] = None, holdout: Optional[DayPaths] = None, zero_cost_confirmed: bool = False,
                        market_close=None, progress: Optional[Callable[[str], None]] = None) -> dict:
    """Return ``{"A": {...}, "B": {...}, "C": {...}, "meta": {...}}``; each objective holds ``result`` (measurements), ``stress`` and ``scorecard``.

    ``plateau_metric(objective, params) -> float`` re-measures the primary metric at neighbour parameters (the caller owns re-running the backtest).
    ``holdout`` lets the caller pass a single sealed holdout used for every objective instead of the chronological splits.
    ``market_close`` (a Series: one close per session, indexed by session date) makes the regime tests use MARKET volatility (document 9.2)."""
    say = progress or (lambda s: None)
    eff = get_effort(effort)
    K = float(K if K is not None else firm.start_balance)
    flags = {"holdout_uses": holdout_uses, "trial_log_complete": trial_log_complete, "zero_cost_confirmed": zero_cost_confirmed}
    out: Dict[str, dict] = {"meta": {"effort": eff.to_dict(), "seed": seed, "firm": firm.to_dict(), "firm_profile_id": firm.profile_id, "K": K,
                                     "path_quality": days.path_quality, "n_days": days.n_days, "n_trades": days.n_trade_total, "disclosures": []}}
    if days.path_quality == "closed_only":
        out["meta"]["disclosures"].append("Day records hold closed P&L only: intraday drawdown and daily-loss exposure are UNDERSTATED for trailing and daily-loss rules. "
                                          "Provide per-trade excursions or bars for a marked-to-market test.")
    if "fees: assumed" in (firm.notes or ""):
        out["meta"]["disclosures"].append("Evaluation and funded-account fees are ASSUMED (no fee row for this firm): ROES, cost per pass and account cost are only as good as those fees. Enter the real fees in the firm profile.")
    if days.meta.get("sessions_derived"):
        out["meta"]["disclosures"].append("Session days were derived from weekdays between the first and last trade; pass the tested window's session list for exact active-day rates.")
    want = [o for o in ("A", "B", "C") if o in objectives]

    def plat(obj: str):
        if plateau_metric is None or not base_params:
            return None
        say(f"{obj}: plateau test")
        return plateau_test(lambda p: plateau_metric(obj, p), base_params, keys=plateau_keys)

    b_res = None
    c_pass = None
    reg_sources: set = set()
    # ---------------- B
    if "B" in want:
        say("B: funded payout simulation")
        dev, oo = (days, holdout) if holdout is not None else _split(days, HOLDOUT_FRAC["B"])
        reg, reg_src = regime_labels(dev, 2, market_close)          # B's test is HALVES of the volatility split (document 9.2), not terciles
        reg_sources.add(reg_src)
        # cost per pass comes from A's development-window evaluation (never from the holdout)
        from .objective_a import pass_point
        pp = pass_point(dev, firm, paths=min(eff.paths, 6000), seed=seed, stream=3)
        c_pass = pp["roes_parts"]["c_pass"]
        b_res = evaluate_b(dev, firm, effort=eff, seed=seed, eval_cost_per_pass=c_pass if math.isfinite(c_pass) else None, oos=oo, regime_labels=reg)
        stress = evaluate_b_stress(dev, firm, 1.5, effort=eff, seed=seed, eval_cost_per_pass=c_pass if math.isfinite(c_pass) else None)
        folds = fold_replay_b(dev, firm, walk_forward_folds(dev.n_days))
        sc = scorecard_b(b_res, firm, folds=folds, plateau=plat("B"), stress=stress, flags=flags)
        out["B"] = {"result": b_res, "stress": stress, "folds": folds, "scorecard": sc}
    # ---------------- A
    if "A" in want:
        say("A: evaluation simulation")
        dev, oo = (days, holdout) if holdout is not None else _split(days, HOLDOUT_FRAC["A"])
        if v_f_source == "from_B" and b_res is not None and b_res["enp_h"] > 0:
            v_f, src = float(b_res["enp_h"]), "ENP_H from Objective B (expected net payouts over %d days)" % b_res["H"]
        else:
            v_f, src = float(firm.funded_value), "firm profile funded_value (manual)"
        reg_a, reg_src_a = regime_labels(dev, 3, market_close)
        reg_sources.add(reg_src_a)
        a_res = evaluate_a(dev, firm, effort=eff, seed=seed, v_f=v_f, v_f_source=src, oos=oo, regime_labels=reg_a, regime_source=reg_src_a)
        stress = evaluate_a_stress(dev, firm, 1.5, v_f, effort=eff, seed=seed)
        sc = scorecard_a(a_res, firm, plateau=plat("A"), stress=stress, flags=flags)
        out["A"] = {"result": a_res, "stress": stress, "scorecard": sc}
    # ---------------- C
    if "C" in want:
        say("C: net profit validation")
        dev, oo = (days, holdout) if holdout is not None else _split(days, HOLDOUT_FRAC["C"])
        whole = dev.concat(oo) if holdout is not None else days
        reg, reg_src_c = regime_labels(dev, 3, market_close)
        reg_sources.add(reg_src_c)
        n = int(n_trials) if n_trials is not None else 1
        c_res = evaluate_c(dev, K, effort=eff, seed=seed, oos=oo, n_trials=n, permutation_p=permutation_p, regime_labels=reg)
        stress = evaluate_c_stress(dev, K, 2.0, effort=eff, seed=seed, oos=oo, n_trials=n, permutation_p=permutation_p, regime_labels=reg)
        fl = dict(flags)
        sc = scorecard_c(c_res, plateau=plat("C"), stress=stress, flags=fl)
        out["C"] = {"result": c_res, "stress": stress, "scorecard": sc}
    out["meta"]["regime_source"] = ("strategy_pnl" if "strategy_pnl" in reg_sources else "market") if reg_sources else None
    if out["meta"]["regime_source"] == "strategy_pnl":
        out["meta"]["disclosures"].append("Volatility regimes were ranked on the strategy's own P&L volatility (no market series supplied). Pass the market's daily closes "
                                          "for the document's regime test: strategy-P&L regimes are circular.")
    out["summary"] = {o: {"verdict": out[o]["scorecard"]["verdict"], "score": out[o]["scorecard"]["score"], "headline": out[o]["scorecard"]["headline"]} for o in want}
    out["best_fit"] = best_objective(out)
    return out


def best_objective(res: dict) -> dict:
    """Which objective the strategy is best suited to: a PASS beats INSUFFICIENT beats FAIL; ties break on the T58 score."""
    rank = {"PASS": 2, "INSUFFICIENT EVIDENCE": 1, "FAIL": 0}
    cands = [(rank[res[o]["scorecard"]["verdict"]], res[o]["scorecard"]["score"], o) for o in ("A", "B", "C") if o in res]
    if not cands:
        return {"objective": None}
    cands.sort(reverse=True)
    top = cands[0]
    return {"objective": top[2], "verdict": [k for k, v in rank.items() if v == top[0]][0], "score": top[1]}
