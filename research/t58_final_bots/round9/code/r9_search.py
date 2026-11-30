"""Round 9 random search for objectives A and B (dev window only). Factory process: builds day files, writes scoring jobs.
Candidate = leg weights (0 / .25 / .5 / 1 on the positive-on-dev pool), arbiter (max_open, one per instrument), round-6 prior-day entry
filters on or off, a day stop and (B) a day profit lock, and a size subset. Every candidate x size is logged in research/r9/trials.csv."""
import sys, json, time, os
sys.path.insert(0, "/mnt/project-files/t58-final-bots/code")
import numpy as np
import r6, book, r9dp, r9c, r9legs as RL
import r9_jobs as J
POOL = ["NOISEB_NQ", "ORB15C_NQ", "CDL_NQ", "CDLB_NQ", "CDL_ES", "OD_NQ", "IR_NQ", "LSR_NQ", "TOD10_NQ", "ORB15N_NQ", "IRA_ES", "ORBC15_ES",
        "ORB15C_ES", "PDLB_GC", "ORBC15_NQ", "TOMR_NQ_23_0.5"]
FSPEC = json.load(open("/mnt/project-files/t58-final-bots/final/BOT-A/params_r6.json"))["fspec"]
SIZES = {"A": [200, 250, 300, 400, 500], "B": [125, 150, 200, 250, 300]}
OUT = "/home/claude/r9tmp"
_B = {}
def legbook(k, filt):
    key = (k, filt)
    if key not in _B:
        b = RL.get(k) if k in RL.GRID else r9c.leg(k)
        if filt and k in FSPEC: b = r6.fapply(b, FSPEC[k])
        _B[key] = b
    return _B[key]

def sample(rng, obj):
    nl = int(rng.integers(4, 11))
    legs = list(rng.choice(POOL, nl, replace=False))
    w = {k: float(rng.choice([0.25, 0.5, 1.0], p=[.25, .35, .4])) for k in legs}
    return {"obj": obj, "legs": w, "order": legs, "max_open": int(rng.choice([2, 3, 4])), "one_per_inst": bool(rng.random() < 0.7),
            "filt": bool(rng.random() < 0.5),
            "day_stop": [None, 300, 450, 600, 800][int(rng.integers(0, 5))],
            "day_lock": ([None, 500, 800, 1200][int(rng.integers(0, 4))] if obj == "B" else None)}

SEEDS = {"A59": json.load(open("/mnt/project-files/t58-final-bots/final/BOT-A/params_r6.json")),
         "A8": json.load(open("/mnt/project-files/t58-final-bots/final/BOT-A/params.json"))}
def mutate(rng, obj):
    """Local move around a baseline's legs (round 6 A59 or round 8 A): drop / add / reweight legs, new arbiter and governors."""
    base = SEEDS[str(rng.choice(list(SEEDS)))]
    w = {k: float(v) for k, v in base["legs"].items() if v > 0}
    for _ in range(int(rng.integers(1, 4))):
        mv = rng.random()
        if mv < 0.4:
            k = str(rng.choice([x for x in POOL if x not in w])); w[k] = float(rng.choice([0.25, 0.5, 1.0]))
        elif mv < 0.6 and len(w) > 3:
            w.pop(str(rng.choice(list(w))))
        else:
            k = str(rng.choice(list(w))); w[k] = float(rng.choice([0.25, 0.5, 1.0]))
    c = sample(rng, obj); c["legs"] = w; c["order"] = list(w); c["filt"] = bool(rng.random() < 0.7)
    c["max_open"] = int(rng.choice([2, 2, 3, 4]))
    return c

def book_of(c):
    parts = [(legbook(k, c["filt"]), c["legs"][k], j) for j, k in enumerate(c["order"])]
    return book.merge(parts, max_open=c["max_open"], max_per_day=6, one_per_inst=c["one_per_inst"], hedge_guard=True)

def build_files(cid, c, sizes, ES):
    bk = book_of(c); P = r9dp.prep(bk, sessions=ES); paths = []
    for r in sizes:
        dp = r9dp.build_fast(P, float(r), 40, day_stop=c["day_stop"], day_lock=c["day_lock"])
        p = f"{OUT}/{cid}_r{r}.npz"; r9dp.save(p, dp, cid=cid, risk=r); paths.append((r, p))
    return paths

if __name__ == "__main__":
    obj, n, seed = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    rng = np.random.default_rng(seed); ES = book.mats("ES")["days"]
    cands = {}; jobs = []; rows = []
    v_f = float(sys.argv[4]) if len(sys.argv) > 4 else None
    t = time.time()
    for i in range(n):
        cid = f"{obj}9-{seed}-{i:04d}"; c = mutate(rng, obj) if rng.random() < 0.5 else sample(rng, obj); cands[cid] = c
        for r, p in build_files(cid, c, SIZES[obj], ES):
            rows.append(("search_" + obj, cid, r, "dev", ""))
            jobs.append({"path": p, "obj": "AB", "effort": "screening", "seed": 7, "hi": J.DEV_HI, "v_f": v_f, "cid": cid, "risk": r})
    J.log_trials(rows); nt = J.n_trials()
    for j in jobs: j["n_trials"] = nt
    json.dump(cands, open(f"{J.R9}/cands_{obj}_{seed}.json", "w"))
    json.dump(jobs, open(f"{J.R9}/jobs_{obj}_{seed}.json", "w"))
    print(json.dumps({"cands": n, "jobs": len(jobs), "secs": time.time() - t}))
