"""Round 9 leg pool: every candidate leg alone at $100 risk a trade (base costs, worst-case marks), daily net P&L on the full session grid.
Writes round9/pool.npz (dates, names, P&L matrix) and research/r9/pool_dev.csv (dev-window stats only; holdouts untouched by selection)."""
import sys, json, time, csv
sys.path.insert(0, "/mnt/project-files/t58-final-bots/code")
import numpy as np
import r6, book, legs as LG, r9dp, r9legs as RL, r9c
import r9_jobs as J
ES = book.mats("ES")["days"]
names, cols, trades, costs = [], [], [], []
keys = list(LG.CAND) + list(r9c.EXTRA) + list(RL.GRID)
for k in keys:
    b = r9c.leg(k) if k in LG.CAND or k in r9c.EXTRA else RL.get(k)
    if b is None or len(b["day"]) == 0: continue
    P = r9dp.prep(b, sessions=ES); dp = r9dp.build_fast(P, 100.0, 40)
    names.append(k); cols.append(dp["close"]); trades.append(dp["n_trades"]); costs.append(dp["cost"])
    print(k, len(b["day"]), round(float(dp["close"].sum())), flush=True)
X = np.array(cols).T; NT = np.array(trades).T; CO = np.array(costs).T
np.savez_compressed("/mnt/project-files/t58-final-bots/round9/pool.npz", dates=ES, names=np.array(names), pnl=X, ntr=NT, cost=CO)
dev = ES < np.datetime64(J.DEV_HI)
with open(f"{J.R9}/pool_dev.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["leg", "trades", "active", "net", "mean_day", "sr_daily", "sr_ann", "pf_day", "cost_share", "worst_day"])
    for j, k in enumerate(names):
        x = X[dev, j]; t = NT[dev, j].sum(); c = CO[dev, j].sum()
        sr = x.mean() / x.std(ddof=1) if x.std() > 0 else 0
        pos, neg = x[x > 0].sum(), -x[x < 0].sum()
        w.writerow([k, int(t), int((NT[dev, j] > 0).sum()), round(x.sum()), round(x.mean(), 2), round(sr, 4), round(sr * 252 ** .5, 2),
                    round(pos / neg, 3) if neg > 0 else None, round(c / max(abs(x.sum()) + c, 1), 3), round(x.min())])
J.log_trials([("pool", k, 100, "dev", "leg alone") for k in names if k in RL.GRID])
