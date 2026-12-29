"""Pre-registered greedy search. Selection uses DEV only; VAL is read once per objective for the single DEV winner."""
import os
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
WORK = os.path.join(HERE, "work")                  # trade books and run outputs (not committed)
os.makedirs(os.path.join(WORK, "books"), exist_ok=True)

import json, sys
from functools import lru_cache
import numpy as np, pickle
from fast import *
from evalB import daypaths, suite, FIRM

LEGS = ["CDL_NQ","ORB15C_NQ","ORB15C_ES","IR_NQ","OD_NQ","PDLB_GC","TOD10_NQ","CDL_ES","OD_ES","CORB_ES","ORB30T_NQ","VWPB_NQ","GAP_GC","CDLB_NQ"]
FILTERABLE = ["CDL_NQ","ORB15C_NQ","ORB15C_ES","OD_NQ","CDL_ES"]
S = {"dev": sessions_between(*DEV), "val": sessions_between(*VAL)}
BASE = {
 "A": dict(legs={"CDL_NQ":1,"ORB15C_NQ":1,"ORB15C_ES":1,"IR_NQ":1,"OD_NQ":1,"PDLB_GC":0.25,"TOD10_NQ":0.25}, filt={}, risk=450, day_stop=450, day_lock=None, max_open=2),
 "B": dict(legs={"CDL_NQ":1,"ORB15C_NQ":1,"ORB15C_ES":1,"IR_NQ":1,"OD_NQ":1,"PDLB_GC":0.25}, filt={}, risk=250, day_stop=450, day_lock=800, max_open=2),
 "C": dict(legs={"CDL_NQ":0.392,"ORB15C_NQ":0.642,"CDLB_NQ":0.47,"OD_NQ":0.564,"IR_NQ":2.0}, filt={}, risk=1000, day_stop=None, day_lock=None, max_open=50),
}
G27 = None
def g27():
    global G27
    if G27 is None:
        G27 = [(t["day"], float(t["pnl"]), __import__("pandas").Timestamp(t["exit_time"]).value, 0) for t in pickle.load(open(B + "G27_f.pkl", "rb"))]
    return G27

def trades(obj, c, stress=0.0):
    rows = merge(c["legs"], c["filt"])
    kw = dict(risk=c["risk"], max_open=c["max_open"], day_stop=c["day_stop"], day_lock=c["day_lock"], cost_mult=stress)
    if obj == "C":
        return take(rows, cap=400, max_per_day=50, **kw) + g27()
    return take(rows, **kw)

def measure(obj, c, win, stress=0.0, v_f=None, effort="screening"):
    s = S[win]; tr = trades(obj, c, stress)
    if obj == "C":
        close, low = days_of(tr, s)
        eq = np.cumsum(close); peak = np.maximum.accumulate(np.maximum(eq, 0))
        mdd = float((peak - eq).max()); net = float(eq[-1]); yrs = len(s) / 252
        sh = float(close.mean() / close.std() * np.sqrt(252))
        return dict(net=round(net), mdd=round(mdd), calmar=round(net / yrs / mdd, 3), sharpe=round(sh, 3))
    if obj == "A":
        a = suite(tr, s, ("A",), effort, v_f=v_f or 2000.0)["A"]["result"]
        return dict(p_pass=round(a["p_pass"], 4), T_f=round(a["e_days_to_exit"] / max(a["p_pass"], 1e-9), 1), roes=round(a["roes"], 2), med=a["median_days_to_pass"])
    b = suite(tr, s, ("B",), effort)["B"]["result"]
    return dict(enp=round(b["enp_h"]), p_fp=round(b["p_fp"], 4), S90=round(b["S90"], 4), med=b["median_days_to_first_payout"], pf=round(b.get("pf_net") or 0, 3))

def better(obj, m, b):
    """Pareto rule fixed before the search: the primary number must improve and the guard numbers must not get worse."""
    if obj == "A":
        return m["T_f"] < b["T_f"] * 0.985 and m["p_pass"] >= b["p_pass"] - 0.005 and m["roes"] >= b["roes"]
    if obj == "B":
        return m["enp"] > b["enp"] * 1.015 and m["p_fp"] >= b["p_fp"] - 0.005 and m["S90"] >= b["S90"] - 0.005
    return m["calmar"] > b["calmar"] * 1.015 and m["net"] >= b["net"] and m["mdd"] <= b["mdd"] * 1.0

def score(obj, m):
    return -m["T_f"] if obj == "A" else m["enp"] if obj == "B" else m["calmar"]

def neighbours(obj, c):
    def mod(**kw):
        d = dict(c); d.update(kw); return d
    ws = [0, 0.25, 0.5, 1.0] if obj != "C" else [0, 0.25, 0.5, 1.0, 1.5, 2.0]
    for k in LEGS:
        cur = c["legs"].get(k, 0)
        for w in ws:
            if abs(w - cur) > 1e-9:
                legs = dict(c["legs"]); legs[k] = w
                yield f"{k} weight {cur}->{w}", mod(legs={a: b for a, b in legs.items() if b > 0})
    for k in FILTERABLE:
        if c["legs"].get(k, 0) > 0:
            cur = c["filt"].get(k, "f"); f = dict(c["filt"]); f[k] = "u" if cur == "f" else "f"
            yield f"{k} filter {cur}->{f[k]}", mod(filt=f)
    if obj == "C":
        for m in (0.75, 0.9, 1.1, 1.25):
            yield f"all weights x{m}", mod(legs={a: round(b * m, 4) for a, b in c["legs"].items()})
        return
    for key, vals in (("risk", [200, 250, 300, 350, 400, 450, 500, 550, 600]), ("day_stop", [300, 450, 600, 900, None]),
                      ("day_lock", [500, 600, 800, 1200, 1600, None]), ("max_open", [1, 2, 3])):
        for v in vals:
            if v != c[key]:
                yield f"{key} {c[key]}->{v}", mod(**{key: v})

def search(obj, steps=4):
    cur = BASE[obj]; base = measure(obj, cur, "dev"); base_s = measure(obj, cur, "dev", 1.0)
    log, tried = [], 0
    cm, cms = base, base_s
    for step in range(steps):
        best = None
        for name, cand in neighbours(obj, cur):
            tried += 1
            m = measure(obj, cand, "dev")
            if not better(obj, m, cm) or (best and score(obj, m) <= score(obj, best[2])):
                continue
            ms = measure(obj, cand, "dev", 1.0)
            if score(obj, ms) > score(obj, cms):
                best = (name, cand, m, ms)
        if not best:
            break
        log.append((best[0], best[2], best[3])); cur, cm, cms = best[1], best[2], best[3]
        print(obj, "step", step + 1, best[0], best[2], flush=True)
    out = dict(obj=obj, tried=tried, base=BASE[obj], winner=cur, steps=log)
    for win in ("dev", "val"):
        for st in (0.0, 1.0):
            out[f"{win}{'_stress' if st else ''}"] = dict(base=measure(obj, BASE[obj], win, st, effort="full"), winner=measure(obj, cur, win, st, effort="full"))
    json.dump(out, open(os.path.join(WORK, f"search_{obj}.json"), "w"), indent=1)
    for k in ("dev", "dev_stress", "val", "val_stress"):
        print(obj, k, out[k], flush=True)
    print(obj, "tried", tried)

if __name__ == "__main__":
    search(sys.argv[1])
