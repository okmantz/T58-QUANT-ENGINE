"""Synthetic 1-minute futures bars for market-lab tests: random walk (+ optional planted effect after big gaps up)."""
import numpy as np
import pandas as pd


def make_bars(n_days: int = 900, seed: int = 1, planted: bool = True) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2019-01-02", periods=n_days)
    rows, px = [], 4000.0
    for d in days:
        ct = pd.Timestamp(d)
        on = pd.date_range(ct, ct + pd.Timedelta(hours=8, minutes=29), freq="1min")
        rth = pd.date_range(ct + pd.Timedelta(hours=8, minutes=30), ct + pd.Timedelta(hours=14, minutes=59), freq="1min")
        gap = rng.normal(0, 6)
        px += gap
        r_on, r_rth = rng.normal(0, 0.25, len(on)), rng.normal(0, 0.35, len(rth))
        if planted and gap > 4:
            r_rth[5:35] += 0.12
        idx = on.append(rth)
        c = px + np.cumsum(np.r_[r_on, r_rth])
        px = c[-1]
        o = np.r_[c[0], c[:-1]]
        rows.append(pd.DataFrame({"o": o, "h": np.maximum(o, c) + 0.1, "l": np.minimum(o, c) - 0.1, "c": c, "v": 100}, index=idx.tz_localize("America/Chicago").tz_convert("UTC")))
    return pd.concat(rows)
