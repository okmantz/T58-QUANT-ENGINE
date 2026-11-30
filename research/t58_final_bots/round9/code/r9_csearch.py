"""Round 9 objective-C candidates (dev window only): leg weights by long-only shrunk inverse covariance of DEV daily P&L (H9-7) over the
positive pool + sleeves held across sessions (H9-2 overnight, H9-4 turn of month, H9-5 Gate 27 variants). Gate 27 weight > 0 always.
Intraday legs run side by side (no shared slot limit: a rule-free account), one weight unit = 1% of K risked a trade at scale 1."""
import sys, json, time
sys.path.insert(0, "/mnt/project-files/t58-final-bots/code")
import numpy as np
import r6, book, r9dp, r9c, r9legs as RL, r9sleeve as SV
import r9_jobs as J
OUT = "/home/claude/r9tmp"
z = np.load("/mnt/project-files/t58-final-bots/round9/pool.npz"); D0 = z["dates"]; X = z["pnl"]; NAMES = list(z["names"])
DEV = D0 < np.datetime64(J.DEV_HI)
POOL = ["NOISEB_NQ", "ORB15C_NQ", "CDL_NQ", "CDLB_NQ", "CDL_ES", "OD_NQ", "IR_NQ", "LSR_NQ", "TOD10_NQ", "ORB15N_NQ", "IRA_ES", "ORBC15_ES",
        "ORB15C_ES", "PDLB_GC", "ORBC15_NQ", "TOMR_NQ_23_0.5"]
G27 = {"tuned": dict(sma=150, vol=40, tgt_pct=1.0, lev=5.0, phase=3), "orig": dict(sma=210, vol=60, tgt_pct=0.5, lev=5.0, phase=3)}

def daily(mk):
    out = np.zeros(D0.size); j = np.searchsorted(D0, mk["days"]); ok = (j < D0.size) & (D0[np.minimum(j, D0.size - 1)] == mk["days"])
    out[j[ok]] = mk["clm"][ok, -1]; return out

def sleeve_cols(g27key, g27legs, extras):
    cols, lab = [], []
    tot = 0
    for inst in g27legs:
        tot = tot + daily(SV.marks(inst, SV.gate27_pos(inst, K=1e5, legs=g27legs, w=1.0, **G27[g27key]))) / 10
    cols.append(tot); lab.append("G27")
    if "on" in extras: cols.append(daily(SV.marks("NQ", SV.overnight_pos("NQ", 1000.0, False))) / 10); lab.append("ONNQ")
    if "tom" in extras:
        cols.append(daily(SV.marks("ES", SV.tom_pos("ES", 1000.0, 2, 3))) / 10); lab.append("TOMES")
        cols.append(daily(SV.marks("NQ", SV.tom_pos("NQ", 1000.0, 1, 4))) / 10); lab.append("TOMNQ")
    return cols, lab

def opt(Y, lam):
    mu = Y.mean(0); S = np.cov(Y.T); Sh = (1 - lam) * S + lam * np.diag(np.diag(S))
    w = np.maximum(np.linalg.solve(Sh, mu), 0)
    for _ in range(50):
        a = w > 0; w2 = np.zeros_like(w); w2[a] = np.linalg.solve(Sh[np.ix_(a, a)], mu[a]); w2 = np.maximum(w2, 0)
        if np.allclose(w2, w): break
        w = w2
    return w

def specs():
    out = {}
    for g27key in ("tuned", "orig"):
        for g27legs in (("ES", "GC"), ("ES", "GC", "NQ")):
            for extras in ((), ("on",), ("on", "tom")):
                sc, sl = sleeve_cols(g27key, g27legs, extras)
                A = np.array([X[:, NAMES.index(k)] for k in POOL] + sc).T
                for lam in (0.1, 0.5):
                    w = opt(A[DEV], lam); w = w / w[:len(POOL)].max(); lab = POOL + sl
                    ww = dict(zip(lab, w))
                    for gmin in (None, 0.5):          # Gate 27 at its optimised weight, or at least 0.5
                        g = max(ww["G27"], gmin or 0.0)
                        if g <= 0: g = 0.1
                        cid = f"C9-{g27key}-{''.join(x[0] for x in g27legs)}-{'+'.join(extras) or 'none'}-l{lam}-g{gmin or 'opt'}"
                        out[cid] = {"legs": [(k, round(float(ww[k]), 3)) for k in POOL if ww[k] > 1e-3], "max_open": 50, "max_per_day": 50,
                                    "one_per_inst": False, "K": 100_000.0,
                                    "g27": {"params": G27[g27key], "w": {k: round(float(g), 3) for k in g27legs}},
                                    "night": ([{"inst": "NQ", "risk": round(1000.0 * float(ww["ONNQ"]), 1), "gate": False}] if ww.get("ONNQ", 0) > 1e-3 else []),
                                    "tom": ([{"inst": "ES", "risk": round(1000.0 * float(ww["TOMES"]), 1), "before": 2, "after": 3}] if ww.get("TOMES", 0) > 1e-3 else [])
                                           + ([{"inst": "NQ", "risk": round(1000.0 * float(ww["TOMNQ"]), 1), "before": 1, "after": 4}] if ww.get("TOMNQ", 0) > 1e-3 else [])}
    return out

SCALES = (0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0)
if __name__ == "__main__":
    t = time.time(); S = specs(); json.dump(S, open(f"{J.R9}/cands_C.json", "w"), indent=0)
    rows, jobs = [], []
    ES = book.mats("ES")["days"]
    for cid, sp in S.items():
        import os, gc
        have = all(os.path.exists(f"{OUT}/{cid}_s{int(scl*100)}.npz") for scl in SCALES)   # resume after an interrupted run
        if not have: bk = r9c.intraday_book(sp); P = r9dp.prep(bk, sessions=ES)
        for scl in SCALES:
            p = f"{OUT}/{cid}_s{int(scl*100)}.npz"
            if not have:
                dp = r9dp.build_fast(P, 1000.0 * scl, 400, sleeves=r9c.sleeves(sp, scl)); r9dp.save(p, dp, cid=cid, scale=scl); del dp
            rows.append(("search_C", cid, scl, "dev", "")); jobs.append({"path": p, "obj": "C", "effort": "screening", "seed": 7, "hi": J.DEV_HI, "K": 100_000.0, "cid": cid, "scale": scl})
        if hasattr(r9c, "_SL"): r9c._SL.clear()
        gc.collect(); print(cid, round(time.time() - t), flush=True)
    J.log_trials(rows); nt = J.n_trials()
    for j in jobs: j["n_trials"] = nt
    json.dump(jobs, open(f"{J.R9}/jobs_C.json", "w")); print(len(jobs), nt)
