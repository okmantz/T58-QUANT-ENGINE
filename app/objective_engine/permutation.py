"""Selection-bias controls that need the market: the permutation test (document 9.2) and the random-entry baselines (analysis doc, 6.5).

PERMUTATION TEST. "Shuffle entry signals in time and ask how often random timing matches the result." Every trade keeps its direction, size and
holding period; only its ENTRY BAR is redrawn uniformly over the bars where it fits. The statistic is net P&L after the trade's own cost.
``p = (1 + #{random >= observed}) / (1 + n_perm)``. A second, stricter null keeps each trade's time of day (``same_time_of_day``): it asks
whether the strategy beats random entries placed at the SAME hours, which removes any credit for merely trading when the market drifts.
"""
from __future__ import annotations

from typing import Optional, Sequence

import numpy as np
import pandas as pd

from .bootstrap import rng_for


def _trade_vectors(trades: Sequence, bars: pd.DataFrame, point_value: float) -> dict:
    idx = bars.index
    cl = bars["close"].to_numpy(dtype=float)
    ent = np.array([pd.Timestamp(t.entry_time) for t in trades], dtype="datetime64[ns]") if len(trades) else np.array([], dtype="datetime64[ns]")
    exi = np.array([pd.Timestamp(t.exit_time) for t in trades], dtype="datetime64[ns]") if len(trades) else np.array([], dtype="datetime64[ns]")
    iv = idx.tz_convert("UTC").tz_localize(None).values if idx.tz is not None else idx.values
    def to_naive(a):
        out = []
        for t in a:
            ts = pd.Timestamp(t)
            if ts.tzinfo is not None and idx.tz is not None:
                ts = ts.tz_convert("UTC").tz_localize(None)
            elif ts.tzinfo is not None:
                ts = ts.tz_localize(None)
            out.append(ts.to_datetime64())
        return np.array(out, dtype="datetime64[ns]")
    ent_i = np.searchsorted(iv, to_naive([t.entry_time for t in trades]))
    exi_i = np.searchsorted(iv, to_naive([t.exit_time for t in trades]))
    ent_i = np.clip(ent_i, 0, len(cl) - 1); exi_i = np.clip(exi_i, 0, len(cl) - 1)
    direction = np.array([float(getattr(t, "direction", 1) or 1) for t in trades])
    size = np.array([float(getattr(t, "size", 1.0) or 1.0) for t in trades])
    cost = np.array([float(getattr(t, "commission", 0.0) or 0.0) for t in trades])
    pnl = np.array([float(t.pnl) for t in trades])
    return {"cl": cl, "ent": ent_i, "exi": exi_i, "dir": direction, "dollars": size * point_value, "cost": cost, "pnl": pnl, "iv": iv}


def permutation_test(trades: Sequence, bars: pd.DataFrame, *, point_value: float, n_perm: int = 2000, seed: int = 7, same_time_of_day: bool = False,
                     slippage_per_trade: float = 0.0) -> dict:
    """Random-timing permutation test. Returns ``{p, observed, null_mean, null_sd, n_perm, n_trades, mode}``."""
    n = len(trades)
    if n < 20:
        return {"p": None, "n_trades": n, "reason": "fewer than 20 trades"}
    v = _trade_vectors(trades, bars, point_value)
    cl = v["cl"]; hold = np.maximum(v["exi"] - v["ent"], 1); nb = cl.size
    observed = float(v["pnl"].sum())
    rng = rng_for(seed, 41, int(same_time_of_day))
    cost = v["cost"] + slippage_per_trade
    stats = np.empty(n_perm)
    if same_time_of_day:
        # candidate entry bars: those whose minute-of-day equals the trade's own minute-of-day
        mod = (pd.DatetimeIndex(v["iv"]).hour * 60 + pd.DatetimeIndex(v["iv"]).minute).to_numpy()
        tod = mod[v["ent"]]
        order = np.argsort(mod, kind="stable"); sorted_mod = mod[order]
        lo = np.searchsorted(sorted_mod, tod, side="left"); hi = np.searchsorted(sorted_mod, tod, side="right")
        for b in range(n_perm):
            pick = (lo + (rng.random(n) * (hi - lo)).astype(int)).clip(0, nb - 1)
            e = order[np.minimum(pick, nb - 1)]
            x = np.minimum(e + hold, nb - 1)
            stats[b] = float(np.sum(v["dir"] * (cl[x] - cl[e]) * v["dollars"] - cost))
    else:
        maxstart = np.maximum(nb - 1 - hold, 1)
        for b in range(n_perm):
            e = (rng.random(n) * maxstart).astype(int)
            x = e + hold
            stats[b] = float(np.sum(v["dir"] * (cl[x] - cl[e]) * v["dollars"] - cost))
    p = (1.0 + float((stats >= observed).sum())) / (1.0 + n_perm)
    return {"p": float(p), "observed": observed, "null_mean": float(stats.mean()), "null_sd": float(stats.std()), "null_q95": float(np.quantile(stats, 0.95)),
            "n_perm": int(n_perm), "n_trades": n, "mode": "same_time_of_day" if same_time_of_day else "any_time"}


def random_entry_baseline(trades: Sequence, bars: pd.DataFrame, *, point_value: float, n_perm: int = 500, seed: int = 7) -> dict:
    """Baseline 1 of the adversarial lab: random entries with identical holding periods and directions. Returns the strategy's net P&L next to
    the distribution of the random-entry net P&L and the share of baselines the strategy beats."""
    r = permutation_test(trades, bars, point_value=point_value, n_perm=n_perm, seed=seed)
    if r.get("p") is None:
        return r
    r["beats_share"] = 1.0 - (r["p"] * (1 + n_perm) - 1) / n_perm
    return r
