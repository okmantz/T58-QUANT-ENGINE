"""Market Regime Router: decide which strategy family may trade today, from information available BEFORE the session.

Regimes come from the prior sessions only (trend efficiency, realised-range rank, gap size). The router is evaluated against the SAME underlying
strategies without routing; a router that does not beat 'always on' out of sample is rejected -- otherwise it is just another overfit strategy.
"""
from __future__ import annotations

from typing import Dict, Optional

import numpy as np
import pandas as pd

STATES = ("directional_expansion", "stable_rotation", "volatility_compression", "unstable")


def classify(sessions: pd.DataFrame, lookback: int = 5) -> pd.Series:
    """One label per session, decided from data through the PRIOR close."""
    s = sessions
    rng = s["range"].shift(1)
    net = (s["rth_close"] - s["rth_open"]).shift(1).abs()
    eff = (net.rolling(lookback).sum() / rng.rolling(lookback).sum()).clip(0, 1)          # 1 = trending, 0 = rotational
    vr = s["vol_regime"]
    gap = (s["gap"].abs() / s["atr14"]).clip(0, 5)
    lab = pd.Series("stable_rotation", index=s.index)
    lab[(eff >= 0.45) & (vr >= 1)] = "directional_expansion"
    lab[(vr == 0)] = "volatility_compression"
    lab[(vr == 2) & (eff < 0.25) | (gap > 2.0)] = "unstable"
    lab[(vr < 0) | eff.isna()] = "unknown"
    return lab


def evaluate_router(daily: Dict[str, pd.Series], mapping: Dict[str, Optional[str]], labels: pd.Series, *, split: float = 0.7) -> dict:
    """``daily``: strategy name -> daily P&L. ``mapping``: state -> strategy name that may trade in it (None = stand down). Compares the routed
    stream with always-on equal-weight, in-sample and out-of-sample (the mapping must be chosen BEFORE looking at the out-of-sample half)."""
    idx = sorted(set().union(*[set(v.index) for v in daily.values()]) & set(labels.index))
    lab = labels.reindex(idx)
    df = pd.DataFrame({k: v.reindex(idx).fillna(0.0) for k, v in daily.items()})
    always = df.mean(axis=1)
    routed = pd.Series(0.0, index=idx)
    for state, strat in mapping.items():
        if strat is None or strat not in df.columns:
            continue
        m = lab == state
        routed[m] = df.loc[m, strat]
    k = int(len(idx) * split)

    def stats(x: pd.Series):
        sd = x.std()
        e = x.cumsum()
        return {"net": float(x.sum()), "sharpe_daily": float(x.mean() / sd) if sd > 0 else 0.0, "max_drawdown": float((e.cummax() - e).max()), "active_share": float((x != 0).mean())}

    out = {"in_sample": {"routed": stats(routed.iloc[:k]), "always_on": stats(always.iloc[:k])}, "out_of_sample": {"routed": stats(routed.iloc[k:]), "always_on": stats(always.iloc[k:])}}
    o = out["out_of_sample"]
    out["beats_always_on_oos"] = bool(o["routed"]["sharpe_daily"] > o["always_on"]["sharpe_daily"] * 1.05 and o["routed"]["max_drawdown"] <= o["always_on"]["max_drawdown"] * 1.1)
    out["state_counts"] = lab.value_counts().to_dict()
    return out
