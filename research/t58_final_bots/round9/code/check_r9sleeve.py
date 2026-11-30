"""Independent check of r9sleeve's Gate 27 sleeve against the repo's own gate27.backtest_basket (fixed equity, whole micro contracts) on the
same session closes: daily P&L must match on every session (costs off; the sleeve books close-to-close on the last 1m bar)."""
import sys, json, subprocess, numpy as np
sys.path.insert(0, "/mnt/project-files/t58-final-bots/code")
if len(sys.argv) > 1 and sys.argv[1] == "engine":
    sys.path.insert(0, "/home/claude/r9repo"); import pandas as pd
    from app.bots import gate27 as G
    z = np.load("/tmp/claude-0/-home-user/98a41dbf-cbda-592e-86cf-5e405e345d8b/scratchpad/g27_in.npz")
    cl = {}
    for k in ("ES", "GC"):
        d = pd.to_datetime(z[k + "_d"]); c = z[k + "_c"]; cl[k] = pd.DataFrame({"close": c, "raw": c}, index=d)
    cfg = G.Gate27Config(sma_window=150, vol_window=40, daily_vol_target_pct=1.0, leverage_cap=5.0, phase_in_days=3)
    eq = G.backtest_basket(cl, equity0=100_000.0, point_value={"ES": 5.0, "GC": 10.0}, cfg=cfg, compound=False, whole_contracts=True)
    np.savez("/tmp/claude-0/-home-user/98a41dbf-cbda-592e-86cf-5e405e345d8b/scratchpad/g27_out.npz", d=eq.index.to_numpy().astype("datetime64[D]"), pnl=eq["pnl"].to_numpy())
    sys.exit(0)
import r6, book, r9sleeve as SV, firm as F
d = {}
for k in ("ES", "GC"):
    dd, c = SV.session_closes(k); d[k + "_d"] = dd; d[k + "_c"] = c
np.savez("/tmp/claude-0/-home-user/98a41dbf-cbda-592e-86cf-5e405e345d8b/scratchpad/g27_in.npz", **d)
subprocess.run([sys.executable, __file__, "engine"], check=True)
z = np.load("/tmp/claude-0/-home-user/98a41dbf-cbda-592e-86cf-5e405e345d8b/scratchpad/g27_out.npz")
tot = {}
for inst in ("ES", "GC"):
    pos = SV.gate27_pos(inst, K=100_000.0, legs=("ES", "GC"), w=1.0, sma=150, vol=40, tgt_pct=1.0, lev=5.0, phase=3)
    old = F.cost_per_micro
    F.cost_per_micro = lambda i, c: 0.0
    try: mk = SV.marks(inst, pos)
    finally: F.cost_per_micro = old
    days = book.mats(inst)["days"]; daily = mk["clm"][:, -1]
    tot[inst] = dict(zip(days.tolist(), daily))
# the repo basket runs on the union calendar starting when both legs have history; compare on its days
eng = dict(zip(z["d"].tolist(), z["pnl"]))
diffs = []
for day, p in eng.items():
    mine = tot["ES"].get(day, 0.0) + tot["GC"].get(day, 0.0)
    diffs.append(abs(mine - p))
diffs = np.array(diffs)
print(json.dumps({"days": len(eng), "max_abs_diff": float(diffs.max()), "n_diff_gt_1": int((diffs > 1).sum()), "sum_engine": float(z["pnl"].sum()),
                  "sum_sleeve": float(sum(sum(v.values()) for v in tot.values()))}))
