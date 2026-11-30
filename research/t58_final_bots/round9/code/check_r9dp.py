"""Independent check of r9dp.build against the repo's own app.objective_engine.daypath.from_bars (two processes: factory side writes a
sample, engine side rebuilds it). Run: python test_r9dp.py  -> prints max abs differences; PASS when all < $0.01."""
import sys, json, subprocess, os
import numpy as np
SP = "/mnt/project-files/t58-final-bots/round9/dp/test_r9dp_sample.npz"
if len(sys.argv) == 1:
    sys.path.insert(0, "/mnt/project-files/t58-final-bots/code")
    import r6, r9dp, book, firm as F
    b = r6.leg_book("OD_NQ", None, None, None, False)[1]
    m = book.mats("NQ")
    sel = (b["day"] >= np.datetime64("2021-03-01")) & (b["day"] < np.datetime64("2021-07-01"))
    bk = {k: v[sel] for k, v in b.items()}
    ses = np.unique(bk["day"])
    dp = r9dp.build(bk, 200.0, sessions=ses, return_trades=True)
    di = np.searchsorted(m["days"], ses)
    # minute bars of these sessions, UTC: session day 00:00 ET - 6h + minute
    import pandas as pd
    rows = []
    for j, d in zip(di, ses):
        base = pd.Timestamp(d) - pd.Timedelta(hours=6)
        t = pd.date_range(base, periods=book.D.NMIN, freq="min").tz_localize("America/New_York", ambiguous="NaT", nonexistent="NaT")
        rows.append(pd.DataFrame({"t": t, "open": m["O"][j], "high": m["H"][j], "low": m["L"][j], "close": m["C"][j]}))
    bars = pd.concat(rows).dropna(subset=["t"])
    ti = dp["t_idx"]; n = dp["t_n"]
    ent = []; ex = []; ep = []
    for k, nn in zip(ti, n):
        sd = bk["day"][k]; base = sd.astype("datetime64[m]") - np.timedelta64(360, "m")
        me = int((bk["entry"][k] - base) / np.timedelta64(1, "m")); mx = int((bk["exit"][k] - base) / np.timedelta64(1, "m")) - 1
        mx = max(min(mx, book.D.NMIN - 1), me)
        j = np.searchsorted(m["days"], sd); ep.append(m["O"][j, me])
        ent.append(str(pd.Timestamp(bk["entry"][k]).tz_localize("America/New_York").tz_convert("UTC")))
        ex.append(str((pd.Timestamp(base) + pd.Timedelta(minutes=mx)).tz_localize("America/New_York").tz_convert("UTC")))
    np.savez(SP, bt=bars["t"].dt.tz_convert("UTC").dt.tz_localize(None).to_numpy().astype("datetime64[ns]"), o=bars["open"], h=bars["high"], l=bars["low"], c=bars["close"],
             ent=np.array(ent), ex=np.array(ex), ep=np.array(ep), d=bk["dir"][ti], n=n, pnl=dp["t_pnl"], cost=dp["t_cost"],
             **{"r_" + k: dp[k] for k in ("dates", "close", "high", "low", "maxdd")})
    out = subprocess.run([sys.executable, __file__, "engine"], capture_output=True, text=True)
    print(out.stdout, out.stderr[-2000:])
else:
    sys.path.insert(0, "/home/claude/r9repo")
    import pandas as pd
    from app.objective_engine.daypath import from_bars
    z = np.load(SP)
    bars = pd.DataFrame({"open": z["o"], "high": z["h"], "low": z["l"], "close": z["c"]}, index=pd.DatetimeIndex(z["bt"]).tz_localize("UTC"))
    class T: pass
    tr = []
    for i in range(len(z["ent"])):
        t = T(); t.entry_time = pd.Timestamp(str(z["ent"][i])); t.exit_time = pd.Timestamp(str(z["ex"][i])); t.pnl = float(z["pnl"][i]); t.commission = float(z["cost"][i])
        t.direction = int(z["d"][i]); t.size = float(z["n"][i]); t.entry_price = float(z["ep"][i]); t.exit_price = None; t.worst_price = t.best_price = None
        tr.append(t)
    dp = from_bars(tr, bars, point_value=2.0)
    mine = {k: z["r_" + k] for k in ("close", "high", "low", "maxdd")}
    idx = np.searchsorted(dp.dates, z["r_dates"])
    print(dp.dates[:3], dp.dates.dtype, z["r_dates"][:3], z["r_dates"].dtype, dp.n_days)
    ok = (idx < dp.n_days)
    res = {k: float(np.max(np.abs(getattr(dp, k)[idx[ok]] - mine[k][ok]))) for k in mine}
    print(json.dumps({"sessions": int(ok.sum()), "engine_sessions": dp.n_days, "trades": len(tr), "max_abs_diff": res,
                      "PASS": all(v < 0.01 for v in res.values())}))
