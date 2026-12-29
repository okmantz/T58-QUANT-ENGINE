import os
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
WORK = os.path.join(HERE, "work")                  # trade books and run outputs (not committed)
os.makedirs(os.path.join(WORK, "books"), exist_ok=True)
import pickle, numpy as np, pandas as pd, sys
B = os.path.join(WORK, "books") + os.sep
SYM = {"NQ": 0, "ES": 1, "GC": 2}
def load(key, filt="f"):
    rows = []
    for t in pickle.load(open(f"{B}{key}_{filt}.pkl", "rb")):
        micros = t["qty"] * (10 if t["kind"] == "mini" else 1)
        rows.append((pd.Timestamp(t["entry_time"]).value, pd.Timestamp(t["exit_time"]).value, t["day"], t["symbol"], 1 if t["side"] == "long" else -1,
                     float(t["pnl"]) / micros, 1000.0 / (micros + 0.5 * (10 if t["kind"] == "mini" else 1)), key))
    return rows
def merge(legs, filt):
    """legs: {key: weight} in priority order."""
    out = []
    for pr, (k, w) in enumerate(legs.items()):
        if w > 0:
            out += [(e, x, d, SYM[s], side, ppm, rpc, pr, w) for (e, x, d, s, side, ppm, rpc, _k) in load(k, filt.get(k, "f"))]
    out.sort(key=lambda r: (r[0], r[7]))
    return out
def take(rows, risk, max_open=2, day_stop=450, day_lock=None, max_per_day=6, cap=40, hedge=True, cost_mult=0.0):
    """Arbitrate the merged book; returns list of (day, pnl, exit_ns, entry_ns). cost_mult: extra cost per micro as a multiple of $1.50 (stress)."""
    out, open_, day, closed, n = [], [], None, [], 0
    for e, x, d, s, side, ppm, rpc, pr, w in rows:
        if d != day:
            day, closed, n = d, [], 0
        open_ = [o for o in open_ if o[0] > e]
        real = sum(p for (xx, p) in closed if xx <= e)
        if (day_stop and real <= -day_stop) or (day_lock and real >= day_lock) or n >= max_per_day or len(open_) >= max_open:
            continue
        if any(o[1] == s for o in open_):
            continue
        if hedge and s < 2 and any(o[1] < 2 and o[2] != side for o in open_):
            continue
        q = min(int(risk * w / rpc), cap - sum(o[3] for o in open_))
        if q <= 0:
            continue
        p = q * (ppm - 1.5 * cost_mult)
        open_.append((x, s, side, q)); closed.append((x, p)); n += 1
        out.append((d, p, x, e))
    return out
def days_of(trades, sessions):
    idx = {d: i for i, d in enumerate(sessions)}
    close = np.zeros(len(sessions)); low = np.zeros(len(sessions))
    by = {}
    for d, p, x, e in trades:
        by.setdefault(d, []).append((x, p))
    for d, l in by.items():
        if d not in idx:
            continue
        c = 0.0; lo = 0.0
        for x, p in sorted(l):
            c += p; lo = min(lo, c)
        close[idx[d]] = c; low[idx[d]] = lo
    return close, low
def eval_A(close, low, target=3000, mll=2000, dll=1200, lock=100, fee=1.0):
    """An attempt started on every session; P(pass), days per attempt, T_f = expected sessions of attempting per pass."""
    n = len(close); res = []
    for s in range(n - 60):
        eq = 0.0; floor = -mll; k = s; out = None
        while k < n:
            day = close[k]
            worst = eq + low[k]
            if worst <= floor: out = 0; break
            if low[k] <= -dll: day = max(day, -dll) if low[k] <= -dll else day; day = -dll
            eq += day
            if eq <= floor: out = 0; break
            if eq >= target: out = 1; break
            floor = max(floor, min(eq - mll, lock))
            k += 1
        if out is not None:
            res.append((out, k - s + 1))
    r = np.array(res, float)
    p = r[:, 0].mean(); dpa = r[:, 1].mean()
    return dict(p_pass=round(p, 4), days_per_attempt=round(dpa, 2), T_f=round(dpa / p, 2) if p else 1e9, n=len(res),
                med_pass=float(np.median(r[r[:, 0] == 1, 1])) if p else None)
def sessions_between(lo, hi):
    days = set()
    for k in ("OD_NQ", "OD_ES"):
        for t in pickle.load(open(f"{B}{k}_{'u' if k=='OD_NQ' else 'f'}.pkl", "rb")):
            days.add(t["day"])
    bd = pd.bdate_range(lo, hi)
    return [str(x.date()) for x in bd]
DEV = ("2020-03-02", "2023-12-29")
VAL = ("2024-01-02", "2026-02-27")
