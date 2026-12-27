"""
NQ Classic ORB, the playbook version (15-minute range, 0.5R target)

Rules (New York clock): range 09:30-09:44. Longs only if yesterday's 16:00 close is above its 20-day average, shorts only if below.
The range candle must point the same way. The first 5-minute close outside the range, closing no later than 11:00, decides the day:
wrong side = no trade. Skip if it closed more than half a range past the edge. Stop 1 tick beyond the other side, target 0.5R,
flat at 16:00, one trade a day. NQ / MNQ only: ES and gold averaged almost nothing.

Evidence: reproduced on the engine's NQ 1m data 2020-01 to 2026-03 (473 trades, about 73% wins, +0.10R). The rules were picked from
3,456 tested combinations, so expect live results below that. Forward test at least 40 trades on a sim first.
"""
import numpy as np
import pandas as pd

STRATEGY_NAME = "NQ Classic ORB Playbook"
TIMEFRAME = "5m"
WARMUP_BARS = 0
MAX_TRADES_PER_DAY = 1
EXCLUDE_DAYS_OF_WEEK = [5, 6]
TICK = 0.25
TARGET_R = 0.5          # 2.0 wins less often and averaged more in testing
CHASE_LIMIT = 0.5       # share of the range width


def generate_signals(df):
    ts = pd.to_datetime(df["timestamp"], utc=True).dt.tz_convert("America/New_York")
    mod = (ts.dt.hour * 60 + ts.dt.minute).to_numpy()
    day = ts.dt.date.to_numpy()
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    n = len(df)
    sig = np.zeros(n)
    slp = np.full(n, np.nan)
    tpp = np.full(n, np.nan)
    rth = np.flatnonzero((mod >= 570) & (mod < 960))
    closes = []                                    # full regular sessions only (early closes are left out)
    for ix in np.split(rth, np.flatnonzero(day[rth][1:] != day[rth][:-1]) + 1) if len(rth) else []:
        m = mod[ix]
        rng = ix[m < 585]
        full_start = len(rng) == 3 and m[0] == 570
        if full_start and len(closes) >= 20:
            side = np.sign(closes[-1] - np.mean(closes[-20:]))
            hi, lo = h[rng].max(), l[rng].min()
            colour = np.sign(c[rng[-1]] - o[rng[0]])
            if side != 0 and colour == side and hi > lo:
                for j in ix[(m >= 585) & (m < 660)]:     # 5m bars opening 09:45..10:55 close by 11:00
                    d = 1 if c[j] >= hi + TICK else -1 if c[j] <= lo - TICK else 0
                    if not d:
                        continue
                    edge = hi if d > 0 else lo
                    if d == side and (c[j] - edge) * d <= CHASE_LIMIT * (hi - lo):
                        stop = lo - TICK if d > 0 else hi + TICK
                        risk = (c[j] - stop) * d
                        hold = ix[(ix >= j) & (mod[ix] < 955)]  # signal drops on the 15:55 bar, so the exit is its open
                        sig[hold] = d
                        slp[hold] = risk
                        tpp[hold] = TARGET_R * risk
                    break
        if len(ix) >= 75 and m[0] == 570:
            closes.append(c[ix[-1]])
    s = pd.Series(sig.astype(int), index=df.index)
    s.attrs["stop_loss_distance"] = pd.Series(slp, index=df.index)
    s.attrs["take_profit_distance"] = pd.Series(tpp, index=df.index)
    return s
