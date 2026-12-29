"""Per-strategy stop / target sweep. Signals are generated once; only the protective stop and target distances are scaled.
Pre-registered rule: pick on DEV (2020-23) the pair with the best total-R / max-drawdown at DOUBLE costs that also beats the current
setting in BOTH DEV halves; then read VAL (2024-26) once. Adopt only if VAL total R and R/DD both rise AND the paired daily difference is
more than one standard error above zero."""
import os
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
WORK = os.path.join(HERE, "work")                  # trade books and run outputs (not committed)
os.makedirs(os.path.join(WORK, "books"), exist_ok=True)

import sys, json, time
sys.path.insert(0, REPO)
import numpy as np, pandas as pd
from app.bots import runner
from app.bots.signals import load_strategy, _generate, strategy_timeframe_minutes, with_clock
from app.bots.engine import instrument_costs

STRATS = {  # file: symbol
    "CompressionORB_ES_5m_v1": "ES", "ContextDriveLongBracket_NQ_1m_v1": "NQ", "ContextDriveLong_NQ_1m_v2": "NQ", "DTR_NQ_3m_v1": "NQ",
    "GapTrend_GC_1m_v1": "GC", "IndRuleA_NQ_30m_v1": "NQ", "IndRule_NQ_15m_v1": "NQ", "LiquiditySweepReclaim_NQ_5m_v1": "NQ",
    "ORB15Compression_ES_1m_v1": "ES", "ORB15Compression_NQ_1m_v1": "NQ", "ORB30Trend_NQ_1m_v1": "NQ", "ORBCompression_ESNQ_15m_v1": "NQ",
    "ORB_Playbook_NQ_5m_v1": "NQ", "OpenDrive_NQ_5m_v1": "NQ", "PriorDayBreak_GC_1m_v1": "GC", "TimeOfDayMomentum_NQ_1m_v1": "NQ",
    "TrendMomentum_NQ_5m_v1": "NQ", "VWAPPullback_NQ_1m_v1": "NQ"}
MS = [0.7, 0.85, 1.0, 1.2, 1.4]
MT = [0.75, 1.0, 1.33, 1e9]          # 1e9 = no target (exit on the strategy's own signal or the stop)

def trades_for(o, h, l, c, ns, sig_ns, sig, stop, tp, ms, mt, cost_pts):
    """One position at a time: enter at the first 1m open at/after the signal bar's close, exit on stop, target or signal change."""
    at = np.searchsorted(ns, sig_ns, side="left")
    change = np.flatnonzero(np.diff(np.r_[0, sig]) != 0)
    out = []
    for j, i in enumerate(change):
        d = int(sig[i])
        if d == 0 or not stop[i] > 0:
            continue
        e = at[i]
        if e >= len(o):
            break
        end_i = change[j + 1] if j + 1 < len(change) else len(sig) - 1
        x = min(at[end_i], len(o) - 1)
        if x <= e:
            continue
        px = o[e]; sd = stop[i] * ms; td = tp[i] * mt if tp[i] > 0 and mt < 1e8 else None
        sl = px - d * sd
        lo, hi = l[e:x], h[e:x]
        hit_s = np.flatnonzero(lo <= sl) if d > 0 else np.flatnonzero(hi >= sl)
        ks = hit_s[0] if hit_s.size else 1 << 60
        kt = 1 << 60
        if td is not None:
            target = px + d * td
            hit_t = np.flatnonzero(hi >= target) if d > 0 else np.flatnonzero(lo <= target)
            if hit_t.size:
                kt = hit_t[0]
        if ks <= kt and ks < 1 << 60:
            op = o[e + ks]; fill = min(sl, op) if d > 0 else max(sl, op)
            if ks == 0:
                fill = sl
        elif kt < 1 << 60:
            fill = target
        else:
            fill = o[x]
        out.append((ns[e], (d * (fill - px) - cost_pts) / sd))
    return out

def stats(tr, lo, hi):
    r = np.array([v for t, v in tr if lo <= t < hi])
    if len(r) < 30:
        return dict(n=int(len(r)), total=0.0, mean=0.0, rdd=0.0)
    eq = np.cumsum(r); dd = float((np.maximum.accumulate(np.maximum(eq, 0)) - eq).max())
    return dict(n=int(len(r)), total=round(float(eq[-1]), 1), mean=round(float(r.mean()), 4), rdd=round(float(eq[-1] / max(dd, 1e-9)), 3))

def day_diff(a, b, lo, hi):
    def by(tr):
        s = {}
        for t, v in tr:
            if lo <= t < hi:
                s[t // 86_400_000_000_000] = s.get(t // 86_400_000_000_000, 0.0) + v
        return s
    x, y = by(a), by(b)
    days = sorted(set(x) | set(y))
    d = np.array([y.get(k, 0.0) - x.get(k, 0.0) for k in days])
    if len(d) < 30 or d.std() == 0:
        return 0.0
    return round(float(d.mean() / (d.std(ddof=1) / np.sqrt(len(d)))), 2)

T = lambda s: pd.Timestamp(s, tz="UTC").value
DEV, MID, VAL, END = T("2020-01-01"), T("2022-01-01"), T("2024-01-01"), T("2027-01-01")

def run(name):
    sym = STRATS[name]
    strat = load_strategy(f"python/{name}.py")
    df = runner.load_history(sym)
    idx, sig, stop, tp = _generate(strat, with_clock(df, sym))
    tf = strategy_timeframe_minutes(strat)
    close = idx + pd.Timedelta(minutes=tf)
    if close.tz is None:
        close = close.tz_localize("UTC")
    sig_ns = close.as_unit("ns").asi8
    ts = pd.DatetimeIndex(df["timestamp"])
    if ts.tz is None:
        ts = ts.tz_localize("UTC")
    ns = ts.as_unit("ns").asi8
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    cost = instrument_costs(sym)
    print(name, "costs", cost, "tf", tf, flush=True)
    return o, h, l, c, ns, sig_ns, np.nan_to_num(sig).astype(int), np.nan_to_num(stop), np.nan_to_num(tp), cost

if __name__ == "__main__":
    for name in sys.argv[1:]:
        t0 = time.time()
        try:
            o, h, l, c, ns, sig_ns, sig, stop, tp, cost = run(name)
            one = 2 * cost.slip + 2 * cost.comm_micro / cost.pv_micro          # slippage both fills + micro commission, in points
            sym = STRATS[name]
            books = {(a, b): trades_for(o, h, l, c, ns, sig_ns, sig, stop, tp, a, b, 2 * one) for a in MS for b in (MT if (tp > 0).any() else [1.0])}
            base = books[(1.0, 1.0)]
            bd, b1, b2 = stats(base, DEV, VAL), stats(base, DEV, MID), stats(base, MID, VAL)
            best = None
            for k, tr in books.items():
                s, s1, s2 = stats(tr, DEV, VAL), stats(tr, DEV, MID), stats(tr, MID, VAL)
                if k != (1.0, 1.0) and s["rdd"] > bd["rdd"] * 1.05 and s["total"] > bd["total"] and s1["total"] > b1["total"] and s2["total"] > b2["total"]:
                    if best is None or s["rdd"] > best[1]["rdd"]:
                        best = (k, s, tr)
            res = dict(name=name, symbol=STRATS[name], n_grid=len(books), dev_base=bd, val_base=stats(base, VAL, END), stop_in_signals=bool((stop > 0).any()))
            if best:
                k, s, tr = best
                v, vb = stats(tr, VAL, END), res["val_base"]
                tstat = day_diff(base, tr, VAL, END)
                res.update(pick=dict(stop_mult=k[0], target_mult=k[1]), dev_pick=s, val_pick=v, val_t=tstat,
                           adopt=bool(v["total"] > vb["total"] and v["rdd"] > vb["rdd"] and tstat > 1.0 and v["total"] > 0))
            json.dump(res, open(os.path.join(WORK, f"strat_{name}.json"), "w"))
            print(json.dumps(res), round(time.time() - t0), "s", flush=True)
        except Exception as e:  # noqa: BLE001
            print(name, "ERROR", type(e).__name__, e, flush=True)
