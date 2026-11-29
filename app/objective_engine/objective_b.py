"""Objective B -- Funded Payout (document sections 4, 8.3, 10.2).

B is a race, a drain and a survival test in sequence: reach an eligible payout balance, withdraw, then keep surviving on a SMALLER cushion.
The optimisation target is ENP_H, the expected net payouts inside H trading days (default 120): earlier payouts fall inside the horizon more
often, repeat payouts add terms, ruin removes every later term. P_FP and the survival rates are reported beside it, not folded into it.
Everything here simulates the firm's payout rules (minimum balance, winning days, consistency, cap, split, fees) day by day.
"""
from __future__ import annotations

import math
from typing import Optional

import numpy as np

from . import mathkit as M
from .bootstrap import Effort, bootstrap_mean_lower, draw_block_indices, get_effort, rng_for, two_layer
from .daypath import DayPaths
from .diagnostics import day_stats, trade_stats
from .firm import FirmProfile
from .rules import FundedOutcome, simulate_funded

H_DEFAULT = 120
FUNDED_PATH_DAYS = 150          # document 7.1: paths of >= 150 days with payout logic
RUIN_HORIZON_FACTOR = 1.0


def funded_point(days: DayPaths, firm: FirmProfile, *, paths: int, seed: int, stream: int = 11, length: int = FUNDED_PATH_DAYS,
                 start_pool: Optional[np.ndarray] = None) -> FundedOutcome:
    rng = rng_for(seed, stream)
    idx = draw_block_indices(rng, days.n_days, length, paths, start_pool=start_pool)
    return simulate_funded(days, idx, firm, horizon=length)


def _post_buffer(out: FundedOutcome, firm: FirmProfile) -> float:
    """Smallest realistic post-payout buffer (the 5th percentile across every payout observed). Falls back to the activation buffer D."""
    b = out.buffer_after[np.isfinite(out.buffer_after)]
    if b.size == 0:
        return float(firm.drawdown)
    return float(np.quantile(b, 0.05))


def pass_stats(out: FundedOutcome, H: int) -> dict:
    return {"p_fp": float((out.payout_day[:, 0] > 0).mean()), "p_fp_H": out.p_payout(1, H), "s90": out.survival(90), "enp_h": out.enp(H),
            "p_two_H": out.p_payout(2, H), "e_payouts_H": float(out.n_payouts(H).mean()), "breach": 1.0 - out.survival(out.horizon),
            "p_dll90": float(out.daily_breach_by_90.mean())}


def evaluate_b(days: DayPaths, firm: FirmProfile, *, effort="full", seed: int = 7, H: int = H_DEFAULT, eval_cost_per_pass: Optional[float] = None,
               oos: Optional[DayPaths] = None, regime_labels: Optional[np.ndarray] = None, length: int = FUNDED_PATH_DAYS) -> dict:
    eff: Effort = get_effort(effort)
    length = max(int(length), int(H), 150)
    out = funded_point(days, firm, paths=eff.paths, seed=seed, length=length)
    ps = pass_stats(out, H)
    summ = out.summary(H)
    st = days.stats()
    mu, sd = st["mu_d"], st["sigma_d"]
    d_post = _post_buffer(out, firm)
    ruin_closed = M.ruin_probability(mu, sd, d_post)
    # --- account cost and economics
    c_pass = float(eval_cost_per_pass) if eval_cost_per_pass is not None else _fallback_cost_per_pass(days, firm, eff, seed)
    c_acct = firm.account_cost(c_pass, funded_days=min(length, H))
    enp = out.enp(H)
    totals = np.where((out.payout_day > 0) & (out.payout_day <= H), out.payout_nwp, 0.0).sum(axis=1)
    paid = out.payout_day[:, 0] > 0
    nwp_mean = float(out.payout_nwp[out.payout_day > 0].mean()) if (out.payout_day > 0).any() else 0.0
    res: dict = {"objective": "B", "effort": eff.to_dict(), "seed": int(seed), "H": int(H), "path_days": length, "firm_profile_id": firm.profile_id,
                 "path_quality": days.path_quality, "n_days": days.n_days, "n_trades": days.n_trade_total, "point": summ, "p_fp": ps["p_fp"], "p_fp_H": ps["p_fp_H"],
                 "S30": summ["S30"], "S60": summ["S60"], "S90": summ["S90"], "enp_h": enp, "p_two_plus_H": ps["p_two_H"], "e_payouts_H": ps["e_payouts_H"],
                 "median_days_to_first_payout": summ["median_days_to_first_payout"], "nwp_per_payout": nwp_mean, "d_post": d_post,
                 "ruin_closed_form": ruin_closed, "ruin_mc_breach_by_horizon": 1.0 - out.survival(out.horizon), "c_acct": c_acct, "eval_cost_per_pass": c_pass,
                 "enp_over_account_cost": (enp / c_acct) if c_acct > 0 else math.inf, "rar_b": M.risk_adjusted_return_b(enp, c_acct),
                 "p_cash_positive": float((totals > c_acct).mean()), "p_daily_loss_breach_90": ps["p_dll90"], "eligibility_simulated": True,
                 "unsimulated_rules": [r for r, on in (("news windows (no window list was supplied to replay)", firm.news_window_rule and not firm.news_windows.strip()),
                                                       ("trade list (rules were never replayed against trades)", not days.meta.get("rules_replayed") and days.t_pnl.size > 0
                                                        and (firm.flat_by_close or firm.max_contracts or firm.news_windows.strip()))) if on],
                 "notes": []}
    pf = (out.payout_day[:, 1] > 0) if out.payout_day.shape[1] > 1 else np.zeros(out.n, dtype=bool)
    res["p_next_given_first"] = float(pf.sum() / paid.sum()) if paid.any() else 0.0
    res["payout_frequency_per_month"] = M.payout_frequency_per_month(ps["e_payouts_H"], H)
    # --- lower bounds (two-layer)
    hopeless = ps["p_fp"] < 0.40
    if hopeless:
        res["bounds"] = None; res["p_fp_lower"] = None; res["bounds_skipped"] = "point estimate of P_FP is already below the 40% lower-bound floor"
    else:
        def stat(idx):
            o = simulate_funded(days, idx, firm, horizon=length)
            s = pass_stats(o, H)
            return {"p_fp": s["p_fp"], "s90": s["s90"], "enp_h": s["enp_h"], "breach": s["breach"], "p_dll90": s["p_dll90"]}
        tl = two_layer(days.n_days, length, stat, outer=eff.outer, inner=eff.inner, seed=seed, stream=12)
        res["bounds"] = {k: tl[k] for k in ("outer", "inner", "q", "seed", "block", "lower", "upper", "median")}
        res["p_fp_lower"] = tl["lower"]["p_fp"]; res["s90_lower"] = tl["lower"]["s90"]; res["enp_h_lower"] = tl["lower"]["enp_h"]
        res["breach_upper"] = tl["upper"]["breach"]
        res["bounds_skipped"] = None
    # --- daily-loss exposure, edge, return stability, profit factor
    res["dlx"] = M.dlx(days.daily_losses(), firm.daily_loss_limit) if firm.daily_loss_limit else 0.0
    edge = bootstrap_mean_lower(days.close, one_sided=0.90, seed=seed)
    res["daily_mean"] = edge["mean"]; res["daily_mean_lower90"] = edge["lower"]
    ts = trade_stats(days)
    res["pf_net"] = ts.get("profit_factor_net"); res["expectancy_net"] = ts.get("expectancy_net"); res["cost_per_trade"] = ts.get("cost_per_trade")
    res["trade_level"] = ts.get("n_trades", 0) > 0          # False for a daily-P&L series: no per-trade expectancy or cost exists
    ds = day_stats(days, firm)
    res["worst_month"] = ds.get("worst_month"); res["positive_month_share"] = ds.get("positive_month_share"); res["profit_per_day"] = ds["mu_d"]
    res["diagnostics"] = {"days": ds, "trades": ts}
    # --- ruin on the post-payout buffer: closed form needs mu > 0
    if mu <= 0:
        res["notes"].append("Mean daily P&L is not positive, so there is nothing to withdraw: ruin is certain in the long run.")
    # --- out of sample
    if oos is not None and oos.n_days >= 20:
        o = funded_point(oos, firm, paths=min(eff.paths, 6000), seed=seed, stream=15, length=length)
        po = pass_stats(o, H)
        res["oos"] = {"n_days": oos.n_days, "p_fp": po["p_fp"], "s90": po["s90"], "ratio_p_fp": (po["p_fp"] / ps["p_fp"]) if ps["p_fp"] > 0 else None,
                      "ratio_s90": (po["s90"] / ps["s90"]) if ps["s90"] > 0 else None, "enp_h": po["enp_h"]}
    # --- volatility halves (P_FP must hold 0.8x base in both)
    if regime_labels is not None and regime_labels.size == days.n_days:
        halves = {}
        valid = regime_labels >= 0
        if valid.sum() >= 80:
            kinds = np.unique(regime_labels[valid])
            lo_max = kinds[(len(kinds) - 1) // 2]          # labels come in two groups (calm 0 / volatile 1): split BETWEEN them, never by a median value
            for name, mask in (("calm_half", valid & (regime_labels <= lo_max)), ("volatile_half", valid & (regime_labels > lo_max))):
                pool = np.nonzero(mask)[0]
                if pool.size >= 40:
                    o = funded_point(days, firm, paths=min(eff.paths, 5000), seed=seed, stream=17 + len(halves), length=length, start_pool=pool)
                    halves[name] = {"p_fp": pass_stats(o, H)["p_fp"], "n_days": int(pool.size)}
            res["vol_halves"] = halves
    return res


def _fallback_cost_per_pass(days: DayPaths, firm: FirmProfile, eff: Effort, seed: int) -> float:
    from .objective_a import pass_point
    p = pass_point(days, firm, paths=min(eff.paths, 6000), seed=seed, stream=3)
    c = p["roes_parts"]["c_pass"]
    return float(c) if math.isfinite(c) else float(firm.eval_fee_fixed + 12 * firm.monthly_fee)


def evaluate_b_stress(days: DayPaths, firm: FirmProfile, m: float, *, effort="full", seed: int = 7, H: int = H_DEFAULT,
                      eval_cost_per_pass: Optional[float] = None) -> dict:
    r = evaluate_b(days.with_cost_multiplier(m), firm, effort=effort, seed=seed, H=H, eval_cost_per_pass=eval_cost_per_pass)
    r["cost_multiplier"] = m
    return r


def walk_forward_folds(n_days: int, *, min_oos: int = 40, folds: int = 4, min_is: int = 120) -> list:
    """Anchored (expanding) in-sample window, fixed out-of-sample block (9.2). Returns [(is_end, oos_start, oos_end)] from the END of the data."""
    block = max(min_oos, (n_days - min_is) // max(folds, 1))
    out = []
    end = n_days
    for _ in range(folds):
        start = end - block
        if start < min_is:
            break
        out.append((start, start, end))
        end = start
    return list(reversed(out))


def fold_replay_b(days: DayPaths, firm: FirmProfile, folds: list) -> dict:
    """Fold-level B gates in replay: the real fold sequence runs through the funded rule engine with FROZEN parameters. A fold meets the gates
    when the account is never breached (drawdown or daily loss), net profit is positive, DLX <= 0.6 and the fold's net profit factor >= 1.15."""
    res = []
    for (is_end, a, b) in folds:
        d = days.slice(a, b)
        idx = np.arange(d.n_days)[None, :]
        o = simulate_funded(d, idx, firm, horizon=d.n_days)
        survived = bool(o.breach_day[0] == 0)
        net = float(d.close.sum())
        ts = trade_stats(d)
        pf = ts.get("profit_factor_net", 0.0)
        dlx = M.dlx(d.daily_losses(), firm.daily_loss_limit) if firm.daily_loss_limit else 0.0
        ok = survived and net > 0 and dlx <= 0.6 and pf >= 1.15 and not o.daily_breach[0]
        res.append({"oos_days": d.n_days, "survived": survived, "net": net, "profit_factor": pf, "dlx": dlx, "paid": bool(o.payout_day[0, 0] > 0), "meets_gates": bool(ok)})
    n = len(res)
    return {"folds": res, "n_folds": n, "share_meeting": (sum(r["meets_gates"] for r in res) / n) if n else 0.0}
