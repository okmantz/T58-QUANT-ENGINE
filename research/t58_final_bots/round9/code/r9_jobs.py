"""Round 9 job helpers: make scoring jobs, log every trial (research/r9/trials.csv), read results. No engine import."""
import json, csv, os, glob, time
R9 = "/mnt/project-files/t58-final-bots/research/r9"
DEV_HI = "2023-11-09"
N_PRIOR = 16313
K_C = 100000.0

def n_trials():
    p = f"{R9}/trials.csv"
    if not os.path.exists(p): return N_PRIOR
    with open(p) as f: return N_PRIOR + max(0, sum(1 for _ in f) - 1)

def log_trials(rows):
    p = f"{R9}/trials.csv"; new = not os.path.exists(p)
    with open(p, "a", newline="") as f:
        w = csv.writer(f)
        if new: w.writerow(["utc", "family", "name", "risk", "window", "note"])
        for r in rows: w.writerow([time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())] + list(r))

def jobs_for(path, window="dev", effort="screening", objs=("AB", "C"), v_f=None, nt=None, seed=7):
    nt = nt or n_trials(); out = []
    for ob in objs:
        j = {"path": path, "obj": ob, "effort": effort, "seed": seed, "n_trials": nt}
        if window == "dev": j["hi"] = DEV_HI
        if "C" in ob: j["K"] = K_C
        if v_f is not None and "A" in ob: j["v_f"] = v_f
        out.append(j)
    return out

def read(path):
    rows = []
    for line in open(path):
        try: rows.append(json.loads(line))
        except Exception: pass
    return rows
