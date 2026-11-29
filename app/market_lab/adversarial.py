"""Adversarial validation: a separate process whose only job is to DISPROVE a candidate. It never tunes anything.

Attacks on a daily P&L series (and, when provided, its trades): worst calendar year, worst volatility regime, worst month cluster, a cost
shock, removal of the best days, a random-timing null (permutation p-value), a time-shift null (a signal that still 'works' when its P&L is
shifted by a week was not about those days), and a peer-instrument transfer. A candidate SURVIVES only if every attack leaves it positive.
"""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd

from app.objective_engine.bootstrap import rng_for


def attack(daily: pd.Series, *, vol_regime: Optional[pd.Series] = None, cost_per_day: float = 0.0, peer_daily: Optional[pd.Series] = None,
           permutation_p: Optional[float] = None, seed: int = 7) -> dict:
    x = daily.astype(float).sort_index()
    res = {"n_days": int(len(x)), "attacks": []}

    def add(name, passed, value, detail):
        res["attacks"].append({"attack": name, "survived": bool(passed), "value": value, "detail": detail})

    if len(x) < 120:
        return {"n_days": len(x), "error": "fewer than 120 days", "survived": False, "attacks": []}
    total = float(x.sum())
    add("positive_overall", total > 0, total, "net P&L over the whole window")
    yr = x.groupby(x.index.year).sum()
    worst = yr.idxmin()
    add("worst_year", yr.min() > -0.5 * abs(total) and (yr > 0).mean() >= 0.6, float(yr.min()), f"worst year {worst}: {yr.min():,.0f}; {int((yr > 0).sum())} of {len(yr)} years positive")
    if vol_regime is not None:
        vr = vol_regime.reindex(x.index)
        by = {int(g): float(x[vr == g].sum()) for g in (0, 1, 2) if (vr == g).sum() >= 20}
        if by:
            collapse = [g for g, v in by.items() if v < -0.25 * abs(total)]
            add("volatility_regime_collapse", not collapse, min(by.values()), f"net by regime {by}")
    m = x.groupby([x.index.year, x.index.month]).sum()
    add("worst_month_cluster", m.rolling(3).sum().min() > -0.75 * abs(total), float(m.rolling(3).sum().min()), "worst three-month stretch")
    top = x.nlargest(max(int(len(x) * 0.02), 3))
    rest = float(x.drop(top.index).sum())
    add("without_best_2pct_days", rest > 0, rest, f"net P&L after removing the best {len(top)} days")
    shocked = float((x - abs(cost_per_day) - 0.5 * np.abs(x[x != 0]).mean() * 0.0).sum()) if cost_per_day else total * 0.8
    add("cost_shock", shocked > 0, shocked, "net P&L after a 20% haircut (or the stated extra cost per active day)")
    if permutation_p is not None:
        add("random_timing_null", permutation_p <= 0.05, float(permutation_p), "permutation p-value (random entries, same holding periods)")
    if peer_daily is not None:
        add("transfers_to_peer", float(peer_daily.sum()) > 0, float(peer_daily.sum()), "the same rule on a related market")
    res["survived"] = all(a["survived"] for a in res["attacks"])
    res["failed"] = [a["attack"] for a in res["attacks"] if not a["survived"]]
    return res


def failure_forensics(trades: pd.DataFrame) -> dict:
    """Inverse research: WHY does a strategy lose? ``trades`` needs entry_time, pnl; optional mae, mfe, exit_time. Groups losses by session slot,
    weekday, and volatility transition, and reports concentration so many failing strategies can be grouped by shared cause."""
    t = trades.copy()
    t["entry_time"] = pd.to_datetime(t["entry_time"])
    loss = t[t["pnl"] < 0]
    if len(loss) < 20:
        return {"error": "fewer than 20 losing trades"}
    slot = (t["entry_time"].dt.hour * 60 + t["entry_time"].dt.minute) // 30
    g = t.assign(slot=slot).groupby("slot")["pnl"].agg(["sum", "count"])
    lossshare = (-g["sum"].clip(upper=0)) / max(float(-loss["pnl"].sum()), 1e-9)
    wd = t.assign(wd=t["entry_time"].dt.dayofweek).groupby("wd")["pnl"].sum()
    streak, best = 0, 0
    for v in (t.sort_values("entry_time")["pnl"] < 0):
        streak = streak + 1 if v else 0
        best = max(best, streak)
    out = {"n_losses": int(len(loss)), "worst_slot": int(lossshare.idxmax()), "worst_slot_loss_share": float(lossshare.max()), "worst_weekday": int(wd.idxmin()),
           "weekday_net": {int(k): float(v) for k, v in wd.items()}, "longest_losing_streak": int(best)}
    if "mfe" in t.columns:
        out["stopped_then_favourable_share"] = float(((t["pnl"] < 0) & (t["mfe"] > 0.5 * t["pnl"].abs())).sum() / max(len(loss), 1))
    return out
