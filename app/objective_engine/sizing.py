"""Per-objective position sizing (document section 11, step 6, and the closing lesson of section 10.4).

    "Sweep position size separately for each objective. A maximizes ROES. B picks the size where ruin stays at or below 25% on the
     post-payout buffer. C sizes to a 95th-percentile drawdown of 20% of K. Size is part of the verdict."

The same signals run with MORE contracts for A, FEWER for B and sized to a drawdown budget for C. This module scales the day records by a size
multiplier ``k`` (``DayPaths.scaled``: P&L, excursions and costs all scale linearly with contracts) and re-measures each objective's own
rule engine at every size. Each objective has its own feasibility rule, built only from gates the document defines, and its own pick:

  A  feasible: P_pass >= floor, P(daily-loss breach) <= 10%, DLX <= 0.8, P(timeout) <= 20% (when the firm sets a limit)    pick: max ROES
  B  feasible: P_FP >= 50%, S(90) >= 65%, ruin <= 25% on the post-payout buffer, DLX <= 0.6, P(DLL in 90d) <= 15%,
               E[net payouts] >= 2 x account cost                                                                           pick: max ENP_H
  C  feasible: MC 95th-percentile max drawdown <= 20% of K and q99 daily loss <= 25% of the drawdown budget                  pick: largest size
     (Calmar does not change with size, so C uses the whole drawdown budget, no more)

A sweep is a SCREENING measurement (small path counts, no two-layer bounds): it chooses a size, it never produces a verdict. Run the full
suite on ``days.scaled(best_size)`` to get the verdict at that size. The contract cap is respected through ``max_scale``.
"""
from __future__ import annotations

import math
from typing import Callable, Dict, Optional, Sequence

import numpy as np

from . import mathkit as M
from .daypath import DayPaths
from .firm import FirmProfile

SIZE_GRID = (0.25, 0.35, 0.5, 0.7, 1.0, 1.4, 2.0, 2.8, 4.0)
MDD_BUDGET_FRAC = 0.20
REFINE_STEPS = 6


def max_scale_from_cap(firm: FirmProfile, peak_contracts: float = 1.0) -> Optional[float]:
    """Largest size multiplier that keeps the peak open contracts within the firm's cap (None when the firm has no cap)."""
    if firm.max_contracts and peak_contracts and peak_contracts > 0:
        return float(firm.max_contracts) / float(peak_contracts)
    return None


def _grid(grid: Sequence[float], max_scale: Optional[float]) -> list:
    g = sorted({round(float(x), 6) for x in grid if x > 0})
    if max_scale is not None:
        g = [x for x in g if x <= max_scale + 1e-9]
        if max_scale > 0 and (not g or max_scale - g[-1] > 1e-6):
            g.append(round(float(max_scale), 6))
    return g


def _row(size: float, metrics: dict, fails: list) -> dict:
    return dict(size=float(size), feasible=not fails, fails=fails, **metrics)


# --------------------------------------------------------------------------------------------------------------------------- A
def _measure_a(days: DayPaths, firm: FirmProfile, k: float, v_f: float, paths: int, seed: int) -> dict:
    from .objective_a import pass_point
    d = days.scaled(k)
    o = pass_point(d, firm, paths=paths, seed=seed)
    parts = o["roes_parts"]
    floor = M.pass_floor(parts["c_attempt"], v_f)
    roes = (o["p_pass"] * v_f / parts["c_attempt"]) if parts["c_attempt"] > 0 else math.inf
    dlx = M.dlx(d.daily_losses(), firm.daily_loss_limit) if firm.daily_loss_limit else 0.0
    fails = []
    if o["p_pass"] < floor:
        fails.append("P_pass below floor")
    if firm.daily_loss_limit:
        if o["p_daily_breach"] > 0.10:
            fails.append("daily-loss breach > 10%")
        if dlx > 0.8:
            fails.append("DLX > 0.8")
    if firm.max_days and o["p_timeout"] > 0.20:
        fails.append("timeout > 20%")
    return _row(k, {"p_pass": o["p_pass"], "roes": roes, "p_floor": floor, "e_days": o["e_days_to_exit"], "p_daily_breach": o["p_daily_breach"], "dlx": dlx,
                    "c_pass": parts["c_pass"], "metric": roes}, fails)


def sweep_a(days: DayPaths, firm: FirmProfile, *, v_f: Optional[float] = None, grid: Sequence[float] = SIZE_GRID, max_scale: Optional[float] = None,
            paths: int = 3000, seed: int = 7) -> dict:
    vf = float(v_f if v_f is not None else firm.funded_value)
    sizes = _grid(grid, max_scale)
    rows = [_measure_a(days, firm, k, vf, paths, seed) for k in sizes]
    feas = [r for r in rows if r["feasible"]]
    best = max(feas, key=lambda r: (r["roes"], -r["size"])) if feas else None
    if best is not None:                                           # refine between the best point's neighbours
        i = sizes.index(best["size"])
        lo, hi = sizes[max(i - 1, 0)], sizes[min(i + 1, len(sizes) - 1)]
        for k in np.linspace(lo, hi, 7)[1:-1]:
            k = round(float(k), 4)
            if k in sizes or (max_scale is not None and k > max_scale + 1e-9):
                continue
            r = _measure_a(days, firm, k, vf, paths, seed)
            rows.append(r)
            if r["feasible"] and r["roes"] > best["roes"]:
                best = r
        rows.sort(key=lambda r: r["size"])
    return _finish("A", "maximize ROES inside the A hard gates", rows, best, v_f=vf, max_scale=max_scale)


# --------------------------------------------------------------------------------------------------------------------------- B
def _measure_b(days: DayPaths, firm: FirmProfile, k: float, paths: int, seed: int) -> dict:
    from .objective_a import pass_point
    from .objective_b import FUNDED_PATH_DAYS, H_DEFAULT, _post_buffer, funded_point, pass_stats
    d = days.scaled(k)
    pp = pass_point(d, firm, paths=min(paths, 3000), seed=seed, stream=3)
    c_pass = pp["roes_parts"]["c_pass"]
    if not math.isfinite(c_pass):
        c_pass = float(firm.eval_fee_fixed + 12 * firm.monthly_fee)
    out = funded_point(d, firm, paths=paths, seed=seed, length=max(FUNDED_PATH_DAYS, H_DEFAULT))
    ps = pass_stats(out, H_DEFAULT)
    st = d.stats()
    ruin = M.ruin_probability(st["mu_d"], st["sigma_d"], _post_buffer(out, firm))
    c_acct = firm.account_cost(c_pass, funded_days=H_DEFAULT)
    enp = out.enp(H_DEFAULT)
    dlx = M.dlx(d.daily_losses(), firm.daily_loss_limit) if firm.daily_loss_limit else 0.0
    fails = []
    if ps["p_fp"] < 0.50:
        fails.append("P_FP < 50%")
    if ps["s90"] < 0.65:
        fails.append("S(90) < 65%")
    if ruin > 0.25:
        fails.append("ruin > 25%")
    if firm.daily_loss_limit:
        if dlx > 0.6:
            fails.append("DLX > 0.6")
        if ps["p_dll90"] > 0.15:
            fails.append("daily-loss breach (90d) > 15%")
    if c_acct > 0 and enp < 2.0 * c_acct:
        fails.append("ENP_H < 2 x account cost")
    return _row(k, {"p_fp": ps["p_fp"], "s90": ps["s90"], "ruin": ruin, "enp_h": enp, "c_acct": c_acct, "dlx": dlx, "p_daily_breach_90": ps["p_dll90"],
                    "metric": enp}, fails)


def sweep_b(days: DayPaths, firm: FirmProfile, *, grid: Sequence[float] = SIZE_GRID, max_scale: Optional[float] = None, paths: int = 2000, seed: int = 7) -> dict:
    sizes = _grid(grid, max_scale)
    rows = [_measure_b(days, firm, k, paths, seed) for k in sizes]
    feas = [r for r in rows if r["feasible"]]
    best = max(feas, key=lambda r: (r["enp_h"], -r["size"])) if feas else None
    if best is not None:                                           # ruin is monotone in size: bisect the edge above the best point
        i = sizes.index(best["size"])
        if i + 1 < len(sizes) and not rows[i + 1]["feasible"]:
            lo, hi = best["size"], sizes[i + 1]
            for _ in range(REFINE_STEPS):
                mid = round((lo + hi) / 2.0, 4)
                r = _measure_b(days, firm, mid, paths, seed)
                rows.append(r)
                if r["feasible"]:
                    lo = mid
                    if r["enp_h"] >= best["enp_h"]:
                        best = r
                else:
                    hi = mid
        rows.sort(key=lambda r: r["size"])
    return _finish("B", "largest ENP_H with ruin <= 25% on the post-payout buffer", rows, best, max_scale=max_scale)


# --------------------------------------------------------------------------------------------------------------------------- C
def sweep_c(days: DayPaths, K: float, *, grid: Sequence[float] = SIZE_GRID, max_scale: Optional[float] = None, paths: int = 3000, seed: int = 7) -> dict:
    """Drawdown, daily-loss tail and net profit scale LINEARLY with size, so one Monte Carlo at 1x answers every size exactly: k_max = budget / mdd95.
    The sweep rows are that one simulation scaled; no re-simulation noise can make a bigger size look safer than a smaller one."""
    from .objective_c import MDD_BUDGET_FRAC as C_BUDGET, mc_one_year, size_multiplier_for_budget
    base = size_multiplier_for_budget(days, K, budget_frac=MDD_BUDGET_FRAC, paths=paths, seed=seed)
    mc1 = mc_one_year(days, K, paths=paths, seed=seed)
    q99_1 = float(np.quantile(days.daily_losses(), 0.99)) if days.n_days else 0.0
    net_1 = float(days.close.sum())
    limits = {"drawdown": base["multiplier"]}
    if q99_1 > 0:
        limits["daily-loss tail"] = 0.25 * C_BUDGET * K / q99_1
    binding = min(limits, key=limits.get)
    k_max = limits[binding]
    if max_scale is not None and max_scale < k_max:
        k_max, binding = max_scale, "contract cap"
    sizes = sorted(set(_grid(grid, max_scale)) | ({round(k_max, 4)} if math.isfinite(k_max) and k_max > 0 else set()))
    rows = []
    for k in sizes:
        tail = k * q99_1 / (C_BUDGET * K)
        fails = []
        if k * mc1["mdd95_frac"] > MDD_BUDGET_FRAC + 1e-12:
            fails.append("MC 95th pct drawdown > 20% of K")
        if tail > 0.25 + 1e-12:
            fails.append("q99 daily loss > 25% of budget")
        rows.append(_row(k, {"mdd95_frac": k * mc1["mdd95_frac"], "p_profit_1y": mc1["p_profit_1y"], "q99_over_budget": tail, "net_profit": k * net_1,
                             "return_on_capital_per_year": M.return_on_capital(k * net_1, K, days.n_days), "metric": k}, fails))
    feas = [r for r in rows if r["feasible"]]
    best = max(feas, key=lambda r: r["size"]) if feas else None
    out = _finish("C", "largest size with MC 95th-percentile drawdown <= 20% of K", rows, best, max_scale=max_scale, K=K)
    out["binding_limit"] = binding
    out["k_max"] = None if not math.isfinite(k_max) else float(k_max)
    out["notes"].insert(0, "Sizing C is exact, not a search: drawdown scales linearly with size, so size = 20%% of K / 95th-percentile drawdown at 1x (limit set by: %s)." % binding)
    return out


# ------------------------------------------------------------------------------------------------------------------------ shared
def _finish(obj: str, rule: str, rows: list, best: Optional[dict], **extra) -> dict:
    out = {"objective": obj, "rule": rule, "rows": rows, "best_size": best["size"] if best else None, "best": best, "feasible": best is not None,
           "screening": True, "notes": [], **{k: v for k, v in extra.items() if v is not None}}
    if best is None:
        smallest = rows[0] if rows else None
        out["notes"].append("No tested size meets this objective's gates%s. The strategy does not fit this objective at any size on the grid; "
                            "shrinking further cannot fix a missing edge." % (" (smallest tested: %s x)" % smallest["size"] if smallest else ""))
    elif best["size"] >= max(r["size"] for r in rows) - 1e-9:
        out["notes"].append("The best size is the top of the tested range: the real limit may be the firm's contract cap or the grid, not risk.")
    out["notes"].append("Screening estimate (reduced path counts, no lower bounds). Run the full suite on the scaled strategy to get the verdict at this size.")
    return out


def size_sweep(days: DayPaths, firm: FirmProfile, *, objectives: Sequence[str] = ("A", "B", "C"), K: Optional[float] = None, v_f: Optional[float] = None,
               peak_contracts: float = 1.0, grid: Sequence[float] = SIZE_GRID, seed: int = 7, paths: int = 2000,
               progress: Optional[Callable[[str], None]] = None) -> Dict[str, dict]:
    """``{"A": ..., "B": ..., "C": ..., "meta": ...}``. ``peak_contracts`` is the most contracts the tested strategy held at once (size 1.0)."""
    say = progress or (lambda s: None)
    K = float(K if K is not None else firm.start_balance)
    cap = max_scale_from_cap(firm, peak_contracts)
    out: Dict[str, dict] = {"meta": {"seed": int(seed), "paths": int(paths), "K": K, "max_scale": cap, "grid": list(_grid(grid, cap)), "n_days": days.n_days}}
    if "B" in objectives:
        say("sizing B")
        out["B"] = sweep_b(days, firm, grid=grid, max_scale=cap, paths=paths, seed=seed)
    if "A" in objectives:
        say("sizing A")
        vf = v_f
        if vf is None and "B" in out and out["B"]["best"] is not None and out["B"]["best"]["enp_h"] > 0:
            vf = float(out["B"]["best"]["enp_h"])               # document section 11: V_f comes from B's ENP_H
        out["A"] = sweep_a(days, firm, v_f=vf, grid=grid, max_scale=cap, paths=max(paths, 2000), seed=seed)
    if "C" in objectives:
        say("sizing C")
        out["C"] = sweep_c(days, K, grid=grid, max_scale=cap, paths=paths, seed=seed)
    sizes = {o: out[o]["best_size"] for o in ("A", "B", "C") if o in out}
    out["meta"]["best_sizes"] = sizes
    have = [v for v in sizes.values() if v is not None]
    if len(have) >= 2 and max(have) / min(have) >= 1.25:
        out["meta"]["lesson"] = "The objectives want different sizes (%s): one strategy, three size settings. Each scorecard should be read at its own size." % ", ".join(
            "%s %.2fx" % (o, v) for o, v in sizes.items() if v is not None)
    return out
