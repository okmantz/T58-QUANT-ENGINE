"""DTR on the bundled 1-minute data: trades at the next 1m open, stop-first inside a bar, stop to entry at halfway, flat at 15:55 NY.

    python research/dtr/backtest.py NQ        (MNQ costs)
"""
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("dtr", ROOT / "strategies/python/DTR_NQ_3m_v1.py")
dtr = importlib.util.module_from_spec(spec); spec.loader.exec_module(dtr)
COST = {"NQ": (2.0, 1.00, 0.25), "ES": (5.0, 1.00, 0.25), "GC": (10.0, 1.60, 0.10)}   # $/point per micro, commission round turn, tick


def run(symbol, path):
    df = pd.read_parquet(path, columns=["ts", "open", "high", "low", "close", "volume"]).rename(columns={"ts": "timestamp"})
    ts = pd.to_datetime(df.timestamp, utc=True)
    df["timestamp"] = ts
    bars = df.set_index("timestamp").resample("3min").agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna().reset_index()
    s = dtr.generate_signals(bars)
    sl, tp = s.attrs["stop_loss_distance"].to_numpy(), s.attrs["take_profit_distance"].to_numpy()
    t1 = ts.dt.tz_convert(None).to_numpy().astype("datetime64[ns]").astype(np.int64)
    loc = ts.dt.tz_convert(dtr.TZ)
    mod = (loc.dt.hour * 60 + loc.dt.minute).to_numpy()
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    end = (bars.timestamp + pd.Timedelta(minutes=3)).dt.tz_convert(None).to_numpy().astype("datetime64[ns]").astype(np.int64)
    out, free, per_day = [], 0, {}
    for j in np.flatnonzero(s.to_numpy()):
        i = int(np.searchsorted(t1, end[j]))
        if i >= len(o) or i < free:
            continue
        key = loc.iat[i].date()
        if per_day.get(key, 0) >= dtr.MAX_TRADES_PER_DAY:
            continue
        d = int(s.iat[j]); entry = o[i]; stop = entry - d * sl[j]; target = entry + d * tp[j]; half = entry + d * tp[j] * dtr.BREAKEVEN_AT
        x = None; k = i
        while x is None:
            hit_stop = l[k] <= stop if d > 0 else h[k] >= stop
            if hit_stop:
                x = stop if k == i else (min(o[k], stop) if d > 0 else max(o[k], stop))
            elif (h[k] >= target) if d > 0 else (l[k] <= target):
                x = target
            elif 955 <= mod[k] < 1080 or k == len(o) - 1:
                x = c[k]
            else:
                if (h[k] >= half) if d > 0 else (l[k] <= half):
                    stop = max(stop, entry) if d > 0 else min(stop, entry)
                k += 1
        per_day[key] = per_day.get(key, 0) + 1
        free = k + 1
        out.append((loc.iat[i], d, (x - entry) * d, sl[j]))
    return pd.DataFrame(out, columns=["time", "dir", "points", "risk_points"])


def report(t, symbol, cost_mult=1.0):
    pv, comm, tick = COST[symbol]
    cost = cost_mult * (comm + 2 * tick * pv)
    usd = t.points * pv - cost
    r = usd / (t.risk_points * pv)
    n = len(t)
    if not n:
        return "no trades"
    se = r.std(ddof=1) / np.sqrt(n) if n > 1 else float("nan")
    return (f"n={n:5d}  win={100 * (usd > 0).mean():4.1f}%  avg={r.mean():+.3f}R (95% {r.mean() - 1.96 * se:+.3f} to {r.mean() + 1.96 * se:+.3f})  "
            f"PF={usd[usd > 0].sum() / max(1e-9, -usd[usd < 0].sum()):.2f}  net=${usd.sum():,.0f} per 1 micro")


if __name__ == "__main__":
    symbol = sys.argv[1] if len(sys.argv) > 1 else "NQ"
    sys.path.insert(0, str(ROOT))
    from app.bots.runner import DATA_FILES
    path = Path(DATA_FILES[symbol])
    t = run(symbol, path if path.is_absolute() else ROOT / path)
    cut = t.time.iloc[0] + (t.time.iloc[-1] - t.time.iloc[0]) * 0.3
    print(symbol, t.time.iloc[0].date(), "to", t.time.iloc[-1].date())
    for name, part in (("first 30%", t[t.time < cut]), ("last 70% (held out)", t[t.time >= cut])):
        print(f"  {name:22s} {report(part, symbol)}")
        print(f"  {name + ' 2x cost':22s} {report(part, symbol, 2.0)}")
    print("  by year (1x cost):")
    for y, part in t.groupby(t.time.dt.year):
        print(f"    {y}  {report(part, symbol)}")
