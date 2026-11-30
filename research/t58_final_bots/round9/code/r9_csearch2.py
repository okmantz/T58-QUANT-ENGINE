"""Round 9 objective-C search, pass 2 (dev only). Pass 1 failed C2a (trade PF >= 1.30) at every size that kept MDD95 <= 20%, because
low-PF legs diluted the trade PF. Pass 2 restricts the intraday pool by DEV trade PF (filtered legs where the round-6 filter exists),
weights by shrunk inverse covariance of DEV daily P&L at the C unit ($1,000 risk), and floors the Gate 27 weight at 0 / .5 / .75 / 1."""
import sys, json, time, os, gc
sys.path.insert(0, "/mnt/project-files/t58-final-bots/code")
import numpy as np
import book, r9dp, r9c, r9sleeve as SV, r9_jobs as J
import r9_csearch as C1
OUT = "/home/claude/r9tmp"
ES = book.mats("ES")["days"]; D0 = ES; DEV = D0 < np.datetime64(J.DEV_HI)
POOLS = {"hi": ["CDL_NQ|f", "ORB15C_NQ|f", "CDLB_NQ", "OD_NQ|f", "IR_NQ"],
         "wide": ["CDL_NQ|f", "ORB15C_NQ|f", "CDLB_NQ", "OD_NQ|f", "IR_NQ", "ORBC15_NQ", "TOMR_NQ_23_0.5", "NOISEB_NQ", "CDL_ES|f",
                  "ORB15C_ES|f", "ORBC15_ES"]}
def legcol(k):
    P = r9dp.prep(r9c.leg(k), sessions=ES); d = r9dp.build_fast(P, 1000.0, 400); return d["close"]
def daily(mk):
    out = np.zeros(D0.size); j = np.searchsorted(D0, mk["days"]); ok = (j < D0.size) & (D0[np.minimum(j, D0.size - 1)] == mk["days"])
    out[j[ok]] = mk["clm"][ok, -1]; return out
def sleeve_cols(g27legs, extras):
    tot = 0
    for inst in g27legs: tot = tot + daily(SV.marks(inst, SV.gate27_pos(inst, K=1e5, legs=g27legs, w=1.0, **C1.G27["tuned"])))
    cols, lab = [tot], ["G27"]
    if "on" in extras: cols.append(daily(SV.marks("NQ", SV.overnight_pos("NQ", 1000.0, False)))); lab.append("ONNQ")
    if "tom" in extras:
        cols.append(daily(SV.marks("ES", SV.tom_pos("ES", 1000.0, 2, 3)))); lab.append("TOMES")
        cols.append(daily(SV.marks("NQ", SV.tom_pos("NQ", 1000.0, 1, 4)))); lab.append("TOMNQ")
    return cols, lab
SCALES = (0.5, 0.625, 0.75, 0.875, 1.0, 1.25, 1.5)
if __name__ == "__main__":
    t = time.time(); LC = {}
    for p in POOLS.values():
        for k in p:
            if k not in LC: LC[k] = legcol(k)
    print("legcols", round(time.time() - t), flush=True)
    S = {}
    for pname, pool in POOLS.items():
        for g27legs in (("ES", "GC"), ("ES", "GC", "NQ")):
            for extras in ((), ("tom",), ("on", "tom")):
                sc, sl = sleeve_cols(g27legs, extras)
                A = np.array([LC[k] for k in pool] + sc).T
                for lam in (0.2, 0.6):
                    w = C1.opt(A[DEV], lam); m = w[:len(pool)].max(); w = w / (m if m > 0 else 1); ww = dict(zip(pool + sl, w))
                    for gmin in (0.0, 0.5, 0.75, 1.0):
                        g = max(ww["G27"], gmin) or 0.1
                        cid = f"C9b-{pname}-{''.join(x[0] for x in g27legs)}-{'+'.join(extras) or 'none'}-l{lam}-g{gmin}"
                        S[cid] = {"legs": [(k, round(float(ww[k]), 3)) for k in pool if ww[k] > 1e-3], "max_open": 50, "max_per_day": 50,
                                  "one_per_inst": False, "K": 100_000.0,
                                  "g27": {"params": C1.G27["tuned"], "w": {k: round(float(g), 3) for k in g27legs}},
                                  "night": ([{"inst": "NQ", "risk": round(1000.0 * float(ww["ONNQ"]), 1), "gate": False}] if ww.get("ONNQ", 0) > 1e-3 else []),
                                  "tom": ([{"inst": "ES", "risk": round(1000.0 * float(ww["TOMES"]), 1), "before": 2, "after": 3}] if ww.get("TOMES", 0) > 1e-3 else [])
                                         + ([{"inst": "NQ", "risk": round(1000.0 * float(ww["TOMNQ"]), 1), "before": 1, "after": 4}] if ww.get("TOMNQ", 0) > 1e-3 else [])}
    json.dump(S, open(f"{J.R9}/cands_C2.json", "w"), indent=0); print(len(S), "specs", flush=True)
    rows, jobs = [], []
    for cid, sp in S.items():
        have = all(os.path.exists(f"{OUT}/{cid}_s{int(s*1000)}.npz") for s in SCALES)
        if not have: P = r9dp.prep(r9c.intraday_book(sp), sessions=ES)
        for scl in SCALES:
            p = f"{OUT}/{cid}_s{int(scl*1000)}.npz"
            if not have: dp = r9dp.build_fast(P, 1000.0 * scl, 400, sleeves=r9c.sleeves(sp, scl)); r9dp.save(p, dp, cid=cid, scale=scl); del dp
            rows.append(("search_C2", cid, scl, "dev", "")); jobs.append({"path": p, "obj": "C", "effort": "screening", "seed": 7, "hi": J.DEV_HI, "K": 100_000.0, "cid": cid, "scale": scl})
        r9c._SL.clear(); gc.collect(); print(cid, round(time.time() - t), flush=True)
    J.log_trials(rows); nt = J.n_trials()
    for j in jobs: j["n_trials"] = nt
    json.dump(jobs, open(f"{J.R9}/jobs_C2.json", "w")); print(len(jobs), nt)
