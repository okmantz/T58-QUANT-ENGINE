"""Objective C -- Net Profit (document sections 5, 8.4, 10.3).

C asks whether the edge is real, survives costs and persists out of sample. Firm rules are deliberately absent; the scarce resource is
STATISTICAL EVIDENCE, not drawdown buffer, so C carries the strictest validation of the three. The optimisation target is the out-of-sample
net Calmar ratio (annualised net return / maximum drawdown), then position size is scaled until the drawdown budget (20% of K by default)
is used: Calmar does not change when size is scaled, so it ranks edge quality and sizing follows.
"""
from __future__ import annotations

import math
from typing import Optional, Sequence

import numpy as np

from . import mathkit as M
from .bootstrap import bootstrap_mean_lower, draw_block_indices, get_effort, rng_for
from .daypath import DayPaths
from .diagnostics import day_stats, equity_path_mdd, mc_path_mdd, trade_stats
from .objective_b import walk_forward_folds

MDD_BUDGET_FRAC = 0.20          # f_dd: Monte Carlo 95th-percentile max drawdown must stay within this share of K
YEAR_DAYS = 252


def _split(days: DayPaths, oos: Optional[DayPaths], oos_frac: float, embargo_days: int) -> tuple:
    if oos is not None:
        return days, oos, "explicit_holdout"
    is_d, oos_d = days.split_chronological(oos_frac, embargo_days)
    return is_d, oos_d, "chronological_split"


def _sharpe_block(dp: DayPaths, K: float, rf_daily: float = 0.0) -> dict:
    r = dp.close / K
    sr = M.sharpe_daily(r, rf_daily)
    return {"sr_daily": sr, "sr_annual": M.annualize_sharpe(sr), "t_stat": M.sharpe_t_stat(sr, dp.n_days), "n_days": dp.n_days}


def mc_one_year(days: DayPaths, K: float, *, paths: int, seed: int, length: int = YEAR_DAYS) -> dict:
    """Day-block bootstrap of one year: P(1-year net profit > 0) and the 95th-percentile intraday-marked max drawdown (document 9.1)."""
    rng = rng_for(seed, 31)
    idx = draw_block_indices(rng, days.n_days, length, paths)
    net = days.close[idx].sum(axis=1)
    mdd = mc_path_mdd(days, idx)
    return {"p_profit_1y": float((net > 0).mean()), "mdd95": float(np.quantile(mdd, 0.95)), "mdd95_frac": float(np.quantile(mdd, 0.95) / K),
            "mdd_median": float(np.median(mdd)), "net_median": float(np.median(net)), "paths": int(paths), "length": int(length)}


def size_multiplier_for_budget(days: DayPaths, K: float, *, budget_frac: float = MDD_BUDGET_FRAC, paths: int = 3000, seed: int = 7) -> dict:
    """Largest position-size multiplier whose MC 95th-percentile max drawdown fits ``budget_frac`` x K (document 11, step 6). Size scales P&L
    linearly, so one simulation gives the answer exactly: k = budget / mdd95."""
    r = mc_one_year(days, K, paths=paths, seed=seed)
    if r["mdd95"] <= 0:
        return {"multiplier": math.inf, "mdd95_at_1x": 0.0, **r}
    return {"multiplier": float(budget_frac * K / r["mdd95"]), "mdd95_at_1x": r["mdd95"], **r}


def walk_forward_c(is_days: DayPaths, K: float, *, folds: int = 6, min_oos: int = 60) -> dict:
    fl = walk_forward_folds(is_days.n_days, min_oos=min_oos, folds=folds, min_is=120)
    rows = []
    for (is_end, a, b) in fl:
        ins = is_days.slice(0, is_end); o = is_days.slice(a, b)
        is_ann = ins.close.mean() * YEAR_DAYS / K
        oos_ann = o.close.mean() * YEAR_DAYS / K
        dd = equity_path_mdd(o)["mdd_dollars"] / K
        rows.append({"is_days": ins.n_days, "oos_days": o.n_days, "is_ann": float(is_ann), "oos_ann": float(oos_ann), "net": float(o.close.sum()), "profitable": bool(o.close.sum() > 0),
                     "max_dd_frac": float(dd)})
    n = len(rows)
    if n == 0:
        return {"n_folds": 0, "folds": [], "wfe": None, "share_profitable": None, "max_fold_dd_ratio": None}
    mis = float(np.mean([r["is_ann"] for r in rows])); mos = float(np.mean([r["oos_ann"] for r in rows]))
    return {"n_folds": n, "folds": rows, "wfe": M.walk_forward_efficiency(mos, mis), "mean_is_ann": mis, "mean_oos_ann": mos,
            "share_profitable": sum(r["profitable"] for r in rows) / n,
            "max_fold_dd_ratio": max(r["max_dd_frac"] for r in rows) / MDD_BUDGET_FRAC}


def regime_net(days: DayPaths, labels: Optional[np.ndarray], groups: int = 3) -> dict:
    if labels is None or labels.size != days.n_days:
        return {"available": False}
    rows = []
    for g in range(groups):
        m = labels == g
        rows.append({"regime": g, "n_days": int(m.sum()), "net": float(days.close[m].sum()) if m.any() else 0.0})
    prof = sum(1 for r in rows if r["n_days"] >= 20 and r["net"] > 0)
    usable = sum(1 for r in rows if r["n_days"] >= 20)
    return {"available": True, "regimes": rows, "n_profitable": prof, "n_usable": usable}


def evaluate_c(days: DayPaths, K: float, *, effort="full", seed: int = 7, oos: Optional[DayPaths] = None, oos_frac: float = 0.30, embargo_days: int = 20,
               n_trials: int = 1, trial_sr_var: Optional[float] = None, permutation_p: Optional[float] = None, regime_labels: Optional[np.ndarray] = None,
               folds: int = 6, rf_annual: float = 0.0, exposure_frac: Optional[float] = None) -> dict:
    """Objective-C measurement. ``days`` is the whole available history (development + any holdout) unless ``oos`` is passed separately."""
    eff = get_effort(effort)
    is_d, oos_d, split_kind = _split(days, oos, oos_frac, embargo_days)
    total_days = is_d.n_days + oos_d.n_days
    K = float(K)
    rf_d = rf_annual / YEAR_DAYS / 1.0
    ts = trade_stats(days if oos is None else is_d.concat(oos_d))
    # ---- in-sample statistics
    sh_is = _sharpe_block(is_d, K, rf_d)
    sk, ku = M.skew_kurtosis(is_d.close / K)
    n_min = M.min_days_for_sharpe(sh_is["sr_daily"]) if sh_is["sr_daily"] > 0 else math.inf
    var_src = "ledger" if trial_sr_var is not None else "null_sampling_variance"
    sr_var = trial_sr_var if trial_sr_var is not None else 1.0 / max(is_d.n_days - 1, 1)
    dsr = M.deflated_sharpe(sh_is["sr_daily"], is_d.n_days, sk, ku, max(int(n_trials), 1), sr_var)
    edge = bootstrap_mean_lower(is_d.close, one_sided=0.95, seed=seed)
    ts_is = trade_stats(is_d)
    cost_pt = ts_is.get("cost_per_trade", 0.0)
    e_net = ts_is.get("expectancy_net", 0.0)
    mc = mc_one_year(is_d, K, paths=min(max(eff.paths // 2, 2000), 8000), seed=seed)
    q99 = float(np.quantile(is_d.daily_losses(), 0.99)) if is_d.n_days else 0.0
    # ---- out-of-sample
    sh_oos = _sharpe_block(oos_d, K, rf_d) if oos_d.n_days >= 5 else {"sr_daily": 0.0, "sr_annual": 0.0, "t_stat": 0.0, "n_days": oos_d.n_days}
    mdd_oos = equity_path_mdd(oos_d)["mdd_dollars"] if oos_d.n_days else 0.0
    ann_oos = (oos_d.close.sum() / K) * (YEAR_DAYS / oos_d.n_days) if oos_d.n_days else 0.0
    calmar_oos = M.calmar(ann_oos, mdd_oos / K) if oos_d.n_days else 0.0
    # ---- walk-forward, regimes, monthly consistency, overall return metrics
    wf = walk_forward_c(is_d, K, folds=folds)
    reg = regime_net(is_d if regime_labels is None else is_d, regime_labels[: is_d.n_days] if regime_labels is not None else None)
    ds_all = day_stats(days if oos is None else is_d.concat(oos_d))
    full = days if oos is None else is_d.concat(oos_d)
    eq_end = K + float(full.close.sum())
    res = {
        "objective": "C", "effort": eff.to_dict(), "seed": int(seed), "K": K, "split": split_kind, "n_days_total": total_days, "n_days_is": is_d.n_days,
        "n_days_oos": oos_d.n_days, "oos_fraction": (oos_d.n_days / total_days) if total_days else 0.0, "n_trades": ts.get("n_trades", 0), "path_quality": days.path_quality,
        "net_profit": float(full.close.sum()), "expectancy_net_per_trade": e_net, "cost_per_trade": cost_pt, "e_net_over_cost": (e_net / cost_pt) if cost_pt > 0 else None,
        "daily_mean": edge["mean"], "daily_mean_lower95": edge["lower"], "daily_mean_p_positive": edge["p_positive"],
        "pf_net": ts_is.get("profit_factor_net"), "pf_net_2x": ts_is.get("pf_net_2x"), "pf_net_1.5x": ts_is.get("pf_net_1.5x"),
        "sharpe_is": sh_is, "skew": sk, "kurtosis": ku, "n_min_days": None if not math.isfinite(n_min) else float(n_min),
        "dsr": dict(dsr, v_source=var_src, sr_var=sr_var), "permutation_p": permutation_p, "mc": mc, "q99_daily_loss": q99,
        "q99_daily_loss_over_budget": q99 / (MDD_BUDGET_FRAC * K), "oos": {"sharpe": sh_oos, "calmar": calmar_oos, "ann_return": float(ann_oos), "mdd_dollars": float(mdd_oos),
                                                                            "mdd_frac": float(mdd_oos / K), "net": float(oos_d.close.sum()),
                                                                            "sharpe_ratio_vs_is": (sh_oos["sr_annual"] / sh_is["sr_annual"]) if sh_is["sr_annual"] > 0 else None},
        "walk_forward": wf, "regimes": reg, "sortino_annual": M.sortino(full.close / K, 0.0, annualize=True),
        "roc_annual": M.return_on_capital(float(full.close.sum()), K, full.n_days), "cagr": M.cagr(eq_end, K, full.n_days),
        "recovery_factor": M.recovery_factor(float(full.close.sum()), equity_path_mdd(full)["mdd_dollars"]),
        "positive_month_share": ds_all.get("positive_month_share"), "worst_month": ds_all.get("worst_month"), "exposure": exposure_frac,
        "mdd_full_dollars": equity_path_mdd(full)["mdd_dollars"], "diagnostics": {"trades": ts, "days": ds_all}, "notes": [],
    }
    if split_kind == "chronological_split":
        res["notes"].append("No sealed holdout was supplied: the last %.0f%% of the history was split off chronologically with a %d-day embargo. "
                            "That is only an honest holdout if no parameter was chosen after looking at it." % (oos_frac * 100, embargo_days))
    if int(n_trials) <= 1:
        res["notes"].append("DSR was computed with N = 1 variant: that is only valid if exactly one idea was ever tried. An incomplete trial log disqualifies C.")
    return res


def evaluate_c_stress(days: DayPaths, K: float, m: float = 2.0, **kw) -> dict:
    kw = dict(kw)
    oos = kw.pop("oos", None)
    r = evaluate_c(days.with_cost_multiplier(m), K, oos=(oos.with_cost_multiplier(m) if oos is not None else None), **kw)
    r["cost_multiplier"] = m
    return r
