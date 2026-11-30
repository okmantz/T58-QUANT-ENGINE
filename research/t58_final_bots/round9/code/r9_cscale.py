"""Round 9 C: build extra scales for chosen C specs (dev sizing to the MDD95 <= 20% limit). Usage: r9_cscale.py cands.json out_jobs.json cid:s,s,... ..."""
import sys, json, gc
sys.path.insert(0, "/mnt/project-files/t58-final-bots/code")
import book, r9dp, r9c, r9_jobs as J
C = json.load(open(sys.argv[1])); ES = book.mats("ES")["days"]; jobs = []; rows = []
for a in sys.argv[3:]:
    cid, sc = a.split(":"); sp = C[cid]; P = r9dp.prep(r9c.intraday_book(sp), sessions=ES)
    for s in map(float, sc.split(",")):
        p = f"/home/claude/r9tmp/{cid}_s{int(s*1000)}.npz"
        dp = r9dp.build_fast(P, 1000.0 * s, 400, sleeves=r9c.sleeves(sp, s)); r9dp.save(p, dp, cid=cid, scale=s); del dp
        rows.append(("scale_C2", cid, s, "dev", "")); jobs.append({"path": p, "obj": "C", "effort": "screening", "seed": 7, "hi": J.DEV_HI, "K": 1e5, "cid": cid, "scale": s})
    r9c._SL.clear(); gc.collect(); print(cid, flush=True)
J.log_trials(rows); nt = J.n_trials()
for j in jobs: j["n_trials"] = nt
json.dump(jobs, open(sys.argv[2], "w")); print(len(jobs))
