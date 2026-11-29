"""Optimiser fitness per objective (the primary metric of each scorecard, at screening effort).

objective_a_roes  : ROES = P_pass x V_f / C_attempt from the rule-faithful evaluation simulation (day-block bootstrap, screening effort)
objective_b_enp   : ENP_H = expected net payouts within 120 days on the funded simulation, docked when S(90) < 65% or post-payout ruin > 25%
objective_c_calmar: OOS net Calmar on a chronological holdout, docked for a thin sample or a drawdown above 20% of capital

All three share one rule: a candidate with no usable evidence scores -inf, never 0, and a smooth edge term breaks ties among candidates whose
primary metric is flat at zero so the search always has a slope (it is capped well below any real difference in the primary metric).
"""
from __future__ import annotations

import math
from typing import Optional, Sequence

import numpy as np

from . import mathkit as M
from .adapters import days_from_trades, firm_from_rules
from .objective_a import pass_point
from .objective_b import funded_point, pass_stats, _post_buffer
from .objective_c import YEAR_DAYS
from .diagnostics import equity_path_mdd

MIN_TRADES = 15
_GRAD_CAP = 0.2
SEED = 11


def _edge_gradient(days) -> float:
    st = days.stats()
    if st["sigma_d"] <= 0:
        return -_GRAD_CAP
    return _GRAD_CAP * math.tanh(3.0 * st["mu_d"] / st["sigma_d"])


def _capital_from_trades(trades) -> float:
    """Capital base of a trade list with no firm attached: the balance before the first trade (equity_after - pnl); 50,000 when unreadable."""
    try:
        t = trades[0]
        k = float(t.equity_after) - float(t.pnl)
        return k if k > 0 else 50_000.0
    except Exception:  # noqa: BLE001
        return 50_000.0


def objective_fitness(trades: Sequence, prop_rules, objective: str, *, paths: int = 1500, firm=None, K: Optional[float] = None) -> float:
    needs_rules = objective in ("A", "B")        # C is judged on the strategy alone (firm rules are deliberately absent, PDF section 5)
    if trades is None or len(trades) < MIN_TRADES or (needs_rules and prop_rules is None and firm is None):
        return float("-inf")
    try:
        firm = firm or firm_from_rules(prop_rules)
        days = days_from_trades(list(trades), firm=firm if needs_rules else None)
        if days.n_days < 20:
            return float("-inf")
        if objective == "A":
            p = pass_point(days, firm, paths=paths, seed=SEED)
            roes = p["roes_parts"]["roes"]
            roes = roes if math.isfinite(roes) else 0.0
            if p["p_rule"] > 0:
                roes *= 0.0
            return roes + _edge_gradient(days)
        if objective == "B":
            o = funded_point(days, firm, paths=paths, seed=SEED)
            ps = pass_stats(o, 120)
            enp = ps["enp_h"]
            st = days.stats()
            ruin = M.ruin_probability(st["mu_d"], st["sigma_d"], _post_buffer(o, firm)) if st["mu_d"] > 0 else 1.0
            pen = 1.0
            if ps["s90"] < 0.65:
                pen *= max(ps["s90"], 0.0) / 0.65
            if ruin > 0.25:
                pen *= max(0.0, 1.0 - (ruin - 0.25) / 0.75)
            return enp * pen + _edge_gradient(days)   # dollars of expected net payouts inside H
        if objective in ("C", "NET"):
            K = float(K or (firm.start_balance if prop_rules is not None or firm is not None else _capital_from_trades(trades)))
            cut = int(days.n_days * 0.70)
            oos = days.slice(cut, days.n_days)
            if oos.n_days < 20:
                return float("-inf")
            mdd = equity_path_mdd(oos)["mdd_dollars"]
            ann = (oos.close.sum() / K) * (YEAR_DAYS / oos.n_days)
            cal = M.calmar(ann, max(mdd, 1e-9) / K) if mdd > 0 else (ann * 10.0 if ann > 0 else 0.0)
            cal = min(cal, 25.0)
            if len(trades) < 100:
                cal *= len(trades) / 100.0
            return cal + _edge_gradient(days)
    except Exception:
        return float("-inf")
    return float("-inf")
