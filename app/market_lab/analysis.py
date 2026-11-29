"""Conditional forward-return analysis with multiple-testing control and a sealed holdout.

For every behaviour and horizon (5, 15, 30, 60, 120 minutes) the lab measures, per event DAY (events on one day are averaged first, because
overlapping events are not independent): the excess forward move over a time-of-day matched baseline, and the NET move after costs.
Multiple-testing: every (behaviour x horizon) p-value of a run forms one family; Benjamini-Hochberg q-values decide discovery. The best horizon
is chosen on the DISCOVERY window only and then judged ONCE on the holdout (the last 30% of sessions, never used to choose anything).

VERDICTS  LEAD (discovery q <= 0.10, holdout same sign with p <= 0.10, net of costs > 0, >= 60% of years positive, >= 100 event days)
          PROMISING (discovery q <= 0.10 but holdout not confirmed or sample thin)   WEAK (nominal p <= 0.05 only)
          UNDERPOWERED (< 100 event days)   REJECTED (everything else). REJECTED results are saved: knowing what is not there is a result.
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from app.objective_engine.bootstrap import bootstrap_mean_lower

HORIZONS = (5, 15, 30, 60, 120)
HOLDOUT_FRAC = 0.30
MIN_EVENT_DAYS = 100
FDR_Q = 0.10


def _pval_t(t: float, n: int) -> float:
    if not math.isfinite(t) or n < 3:
        return 1.0
    try:
        from scipy import stats
        return float(2.0 * stats.t.sf(abs(t), df=n - 1))
    except Exception:
        from app.objective_engine.mathkit import norm_cdf
        return float(2.0 * (1.0 - norm_cdf(abs(t))))


def benjamini_hochberg(p: np.ndarray) -> np.ndarray:
    p = np.asarray(p, dtype=float)
    n = p.size
    if n == 0:
        return p
    order = np.argsort(p)
    ranked = p[order] * n / (np.arange(n) + 1)
    q = np.minimum.accumulate(ranked[::-1])[::-1]
    out = np.empty(n)
    out[order] = np.minimum(q, 1.0)
    return out


def _bar_minutes(idx: pd.DatetimeIndex) -> float:
    d = np.diff(idx.values[:5000]).astype("timedelta64[s]").astype(float)
    d = d[d > 0]
    return float(np.median(d) / 60.0) if d.size else 1.0


def forward_table(P, pos: np.ndarray, horizons=HORIZONS) -> Dict[int, np.ndarray]:
    """Signed-free forward move in points (exit close - entry close) for each event; NaN when the exit leaves the session."""
    c = P.bars["c"].to_numpy()
    day = P.bars["day"].to_numpy()
    rth = P.bars["rth"].to_numpy()
    step = _bar_minutes(P.bars.index)
    n = len(c)
    out = {}
    for h in horizons:
        hb = max(int(round(h / step)), 1)
        ex = pos + hb
        ok = ex < n
        r = np.full(pos.size, np.nan)
        e = np.minimum(ex, n - 1)
        good = ok & (day[e] == day[pos]) & rth[e]
        r[good] = c[e[good]] - c[pos[good]]
        out[h] = r
    return out


def baselines(P, horizons=HORIZONS, every: int = 5) -> Dict[int, dict]:
    """Time-of-day matched unconditional mean move and mean |move| for each horizon (30-minute buckets), from every ``every``-th RTH bar."""
    rth_pos = np.nonzero(P.bars["rth"].to_numpy())[0][::every]
    fw = forward_table(P, rth_pos, horizons)
    bucket = (P.bars["mod"].to_numpy()[rth_pos] // 30).astype(int)
    out = {}
    for h, r in fw.items():
        s = pd.DataFrame({"b": bucket, "r": r, "a": np.abs(r)}).dropna()
        g = s.groupby("b")
        out[h] = {"mean": g["r"].mean().to_dict(), "abs": g["a"].mean().to_dict(), "overall": float(s["r"].mean()) if len(s) else 0.0, "overall_abs": float(s["a"].mean()) if len(s) else 0.0}
    return out


def _day_series(P, events: pd.DataFrame, fw: np.ndarray, base: dict, cost_points: float, kind: str, dept: str = "") -> pd.DataFrame:
    pos = events["pos"].to_numpy()
    d = events["dir"].to_numpy().astype(float)
    bucket = (P.bars["mod"].to_numpy()[pos] // 30).astype(int)
    if dept == "temporal":
        # a time-of-day behaviour is ABOUT the time of day: matching on it would erase the effect, so it is measured against the all-session drift
        b_mean = np.full(pos.size, base["overall"]); b_abs = np.full(pos.size, base["overall_abs"])
    else:
        b_mean = np.array([base["mean"].get(int(x), base["overall"]) for x in bucket])
        b_abs = np.array([base["abs"].get(int(x), base["overall_abs"]) for x in bucket])
    if kind == "vol":
        excess = np.abs(fw) - b_abs
        net = np.abs(fw) - b_abs                 # no trade is implied: 'net' is the same, costs are not applicable
    else:
        excess = d * (fw - b_mean)
        net = d * fw - cost_points
    df = pd.DataFrame({"day": P.bars["day"].to_numpy()[pos], "excess": excess, "net": net, "raw": d * fw}).dropna()
    return df.groupby("day").mean()


def _stats(x: np.ndarray, seed: int) -> dict:
    n = int(x.size)
    if n < 3:
        return {"n_days": n, "mean": None, "t": None, "p": 1.0}
    sd = float(x.std(ddof=1))
    t = float(x.mean() / (sd / math.sqrt(n))) if sd > 0 else 0.0
    return {"n_days": n, "mean": float(x.mean()), "sd": sd, "t": t, "p": _pval_t(t, n), "hit_rate": float((x > 0).mean())}


def analyse_department(P, events: pd.DataFrame, *, cost_points: float, base: Dict[int, dict], horizons=HORIZONS, seed: int = 7) -> List[dict]:
    if events is None or len(events) == 0:
        return []
    sess_days = np.array(sorted(P.sessions.index))
    cutoff = sess_days[int(len(sess_days) * (1 - HOLDOUT_FRAC)) - 1] if len(sess_days) > 20 else sess_days[-1]
    rows = []
    for (beh, kind), ev in events.groupby(["behavior", "kind"]):
        ev = ev.reset_index(drop=True)
        fwd = forward_table(P, ev["pos"].to_numpy(), horizons)
        per_h = {}
        for h in horizons:
            ds = _day_series(P, ev, fwd[h], base[h], cost_points, kind, str(ev['dept'].iloc[0]))
            disc = ds[ds.index <= cutoff]
            hold = ds[ds.index > cutoff]
            per_h[h] = {"discovery": _stats(disc["excess"].to_numpy(), seed), "net_discovery": _stats(disc["net"].to_numpy(), seed),
                        "holdout": _stats(hold["excess"].to_numpy(), seed), "net_holdout": _stats(hold["net"].to_numpy(), seed), "_ds": ds}
        rows.append({"behavior": beh, "kind": kind, "dept": ev["dept"].iloc[0], "n_events": int(len(ev)), "per_h": per_h, "cutoff": str(pd.Timestamp(cutoff).date())})
    return rows


def finalize(P, rows: List[dict], *, seed: int = 7, cost_points: float = 0.0) -> List[dict]:
    """Apply BH-FDR across the whole family and assign verdicts. Mutates nothing it was given; returns JSON-safe findings."""
    fam = [(i, h, r["per_h"][h]["discovery"]["p"]) for i, r in enumerate(rows) for h in r["per_h"]]
    q = benjamini_hochberg(np.array([p for _, _, p in fam])) if fam else np.array([])
    qmap = {(i, h): q[k] for k, (i, h, _) in enumerate(fam)}
    out = []
    for i, r in enumerate(rows):
        best_h = min(r["per_h"], key=lambda h: r["per_h"][h]["discovery"]["p"])
        pb = r["per_h"][best_h]
        d, nd, ho, nh = pb["discovery"], pb["net_discovery"], pb["holdout"], pb["net_holdout"]
        qv = float(qmap[(i, best_h)])
        sign_disc = (d["mean"] or 0.0) > 0
        hold_ok = ho["mean"] is not None and ((ho["mean"] > 0) == sign_disc) and ho["p"] <= 0.10 and (ho["n_days"] >= 30)
        net_ok = (nd["mean"] or 0.0) > 0 and (nh["mean"] or 0.0) > 0 if r["kind"] == "drift" else True
        ds = pb["_ds"]
        yr = ds.groupby(ds.index.year)["net" if r["kind"] == "drift" else "excess"].agg(["mean", "count"])
        yr = yr[yr["count"] >= 10]
        yrs_pos = float((yr["mean"] > 0).mean()) if len(yr) else None
        lo = bootstrap_mean_lower(ds["excess"].to_numpy(), one_sided=0.95, seed=seed) if len(ds) >= 20 else None
        regimes = {}
        vr = P.sessions["vol_regime"].reindex(ds.index)
        for g in (0, 1, 2):
            m = (vr == g).to_numpy()
            if m.sum() >= 15:
                regimes[str(g)] = {"n_days": int(m.sum()), "mean_excess": float(ds["excess"].to_numpy()[m].mean()), "mean_net": float(ds["net"].to_numpy()[m].mean())}
        n_days = int(len(ds))
        reasons = []
        if n_days < MIN_EVENT_DAYS:
            verdict = "UNDERPOWERED"; reasons.append(f"only {n_days} event days (need {MIN_EVENT_DAYS})")
        elif qv <= FDR_Q and sign_disc and hold_ok and net_ok and (yrs_pos is None or yrs_pos >= 0.6):
            verdict = "LEAD"
        elif qv <= FDR_Q and sign_disc:
            verdict = "PROMISING"
            if not hold_ok: reasons.append("not confirmed on the untouched holdout")
            if not net_ok: reasons.append("does not survive costs")
            if yrs_pos is not None and yrs_pos < 0.6: reasons.append(f"positive in only {yrs_pos:.0%} of years")
        elif d["p"] <= 0.05:
            verdict = "WEAK"; reasons.append(f"nominal p = {d['p']:.3f} but q = {qv:.2f} after correcting for {len(fam)} tests")
        else:
            verdict = "REJECTED"; reasons.append(f"no measurable effect (p = {d['p']:.2f}, q = {qv:.2f})")
        out.append({"behavior": r["behavior"], "dept": r["dept"], "kind": r["kind"], "n_events": r["n_events"], "event_days": n_days, "best_horizon_min": int(best_h),
                    "discovery": d, "net_discovery": nd, "holdout": ho, "net_holdout": nh, "q_value": qv, "years_positive": yrs_pos, "excess_lower95": (lo or {}).get("lower"),
                    "regimes": regimes, "verdict": verdict, "reasons": reasons, "family_size": len(fam), "cost_points": cost_points, "holdout_starts_after": r["cutoff"],
                    "horizons": {int(h): {"p": v["discovery"]["p"], "mean": v["discovery"]["mean"]} for h, v in r["per_h"].items()}})
    return out
