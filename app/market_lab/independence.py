"""Strategy Independence Engine: are two strategies genuinely different, especially when it matters (when they lose)?

Input: daily P&L series (aligned by date). Output: pairwise Pearson, Spearman, downside correlation (both lose), drawdown-overlap, regime
correlation, return overlap, trade-time overlap, and the scorecard targets |rho| <= 0.30 and downside <= 0.40. A diversification that vanishes in
the strategies' bad days is reported as NOT independent, whatever the full-sample correlation says.
"""
from __future__ import annotations

from typing import Dict, Optional

import numpy as np
import pandas as pd

RHO_MAX = 0.30
DOWNSIDE_MAX = 0.40


def _align(a: pd.Series, b: pd.Series) -> pd.DataFrame:
    return pd.concat([a.rename("a"), b.rename("b")], axis=1).fillna(0.0)


def _dd(x: pd.Series) -> pd.Series:
    e = x.cumsum()
    return (e.cummax() - e)


def pair(a: pd.Series, b: pd.Series, *, regimes: Optional[pd.Series] = None, a_times: Optional[pd.DataFrame] = None, b_times: Optional[pd.DataFrame] = None) -> dict:
    d = _align(a, b)
    n = len(d)
    if n < 60:
        return {"n_days": n, "error": "fewer than 60 shared days"}
    pear = float(d["a"].corr(d["b"]))
    spear = float(d["a"].corr(d["b"], method="spearman"))
    lose = (d["a"] < 0) | (d["b"] < 0)
    both = (d["a"] < 0) & (d["b"] < 0)
    # downside correlation: correlation on days when the PORTFOLIO is below its median (both series' bad regime)
    port = d["a"] + d["b"]
    bad = port <= port.quantile(0.30)
    down = float(d.loc[bad, "a"].corr(d.loc[bad, "b"])) if bad.sum() >= 20 else None
    ddo = (_dd(d["a"]) > 0.5 * _dd(d["a"]).max()) & (_dd(d["b"]) > 0.5 * _dd(d["b"]).max())
    dd_overlap = float(ddo.sum() / max(((_dd(d["a"]) > 0.5 * _dd(d["a"]).max()) | (_dd(d["b"]) > 0.5 * _dd(d["b"]).max())).sum(), 1))
    roll = d["a"].rolling(60).corr(d["b"]).dropna()
    out = {"n_days": n, "pearson": pear, "spearman": spear, "downside": down, "both_lose_share": float(both.sum() / max(lose.sum(), 1)),
           "drawdown_overlap": dd_overlap, "rolling_corr_max": float(roll.max()) if len(roll) else None, "rolling_corr_min": float(roll.min()) if len(roll) else None,
           "return_overlap": float(((d["a"] != 0) & (d["b"] != 0)).mean())}
    if regimes is not None:
        rg = regimes.reindex(d.index)
        out["regime_corr"] = {str(int(g)): float(d.loc[rg == g, "a"].corr(d.loc[rg == g, "b"])) for g in (0, 1, 2) if (rg == g).sum() >= 30}
    if a_times is not None and b_times is not None:
        out["trade_time_overlap"] = _time_overlap(a_times, b_times)
    gates = {"pearson": abs(pear) <= RHO_MAX, "downside": (down is None) or (down <= DOWNSIDE_MAX)}
    if "regime_corr" in out and out["regime_corr"]:
        gates["worst_regime"] = max(abs(v) for v in out["regime_corr"].values()) <= 0.5
    out["gates"] = gates
    out["independent"] = bool(all(gates.values()))
    return out


def _time_overlap(a: pd.DataFrame, b: pd.DataFrame) -> float:
    """Share of strategy A's open time that strategy B is also in a trade. Frames need entry_time / exit_time columns."""
    try:
        ia = pd.IntervalIndex.from_arrays(pd.to_datetime(a["entry_time"]), pd.to_datetime(a["exit_time"]))
        ib = pd.IntervalIndex.from_arrays(pd.to_datetime(b["entry_time"]), pd.to_datetime(b["exit_time"]))
        tot = sum((x.right - x.left).total_seconds() for x in ia) or 1.0
        ov = 0.0
        for x in ia:
            for y in ib[ib.overlaps(x)]:
                ov += max((min(x.right, y.right) - max(x.left, y.left)).total_seconds(), 0.0)
        return float(min(ov / tot, 1.0))
    except Exception:
        return float("nan")


def matrix(series: Dict[str, pd.Series], **kw) -> dict:
    names = list(series)
    pairs = {}
    for i, x in enumerate(names):
        for y in names[i + 1:]:
            pairs[f"{x}|{y}"] = pair(series[x], series[y], **kw)
    return {"names": names, "pairs": pairs, "n_independent_pairs": sum(1 for p in pairs.values() if p.get("independent")), "n_pairs": len(pairs)}


def incremental_value(portfolio: pd.Series, candidate: pd.Series) -> dict:
    """What the candidate adds to an existing portfolio: Sharpe and max drawdown with and without it at equal total risk."""
    d = _align(portfolio, candidate)
    def sh(x): return float(x.mean() / x.std()) if x.std() > 0 else 0.0
    def mdd(x): return float(_dd(x).max())
    scale = d["a"].std() / d["b"].std() if d["b"].std() > 0 else 0.0
    mix = 0.5 * d["a"] + 0.5 * d["b"] * scale
    return {"sharpe_before": sh(d["a"]), "sharpe_after": sh(mix), "mdd_before": mdd(d["a"]), "mdd_after": mdd(mix) / max(mix.std() / d["a"].std(), 1e-9) if mix.std() > 0 else None,
            "adds_value": sh(mix) > sh(d["a"]) * 1.05}
