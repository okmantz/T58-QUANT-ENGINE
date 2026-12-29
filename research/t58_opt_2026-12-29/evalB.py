import os
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
WORK = os.path.join(HERE, "work")                  # trade books and run outputs (not committed)
os.makedirs(os.path.join(WORK, "books"), exist_ok=True)
import sys, time, numpy as np
sys.path.insert(0, REPO)
from fast import *
from app.objective_engine.daypath import DayPaths
from app.objective_engine.firm import from_prop_rules
from app.objective_engine.suite import run_objective_suite
from app.prop.presets import get_preset

FIRM = from_prop_rules(get_preset("lucid_50k").to_prop_rules(), name="lucid_50k")

def daypaths(trades, sessions):
    idx = {d: i for i, d in enumerate(sessions)}
    n = len(sessions)
    close, high, low, mdd, ntr, cost = (np.zeros(n) for _ in range(6))
    ts = sorted((t for t in trades if t[0] in idx), key=lambda t: t[2])
    run = {}
    for d, p, x, e in ts:
        i = idx[d]; c = close[i] + p; close[i] = c
        high[i] = max(high[i], c); low[i] = min(low[i], c); mdd[i] = max(mdd[i], high[i] - c); ntr[i] += 1
    tp = np.array([t[1] for t in ts])
    dp = DayPaths(np.array(sessions, "datetime64[D]"), close, high, low, mdd, ntr.astype(int), cost, np.zeros(n, int), "closed_only",
                  tp, np.minimum(tp, 0), np.maximum(tp, 0), np.zeros(len(tp)), np.array([idx[t[0]] for t in ts], int), {"builder": "books"})
    dp.validate()
    return dp

def suite(trades, sessions, obj, effort="screening", seed=7, v_f=None):
    f = FIRM if v_f is None else FIRM.with_(funded_value=v_f)
    return run_objective_suite(daypaths(trades, sessions), f, objectives=obj, effort=effort, seed=seed, v_f_source="manual" if v_f else "from_B",
                               trial_log_complete=False)
