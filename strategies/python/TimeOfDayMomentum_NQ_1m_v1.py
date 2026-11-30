"""
NQ time-of-day momentum, 10:30 ET entry (T58 factory leg TOD10_NQ, round 9)

Hypothesis: The return from the 09:30 open to 10:30 ET sets the direction of the rest of the session (intraday momentum, Gao, Han, Li and Zhou 2018, applied
from the open instead of the prior close).

Rules (New York clock, 1m bars): At the close of the 10:29 bar compare it with the 09:30 open. Above the open: long. Below it: short. Exactly equal: no trade.
Stop: 0.2 x ATR14 from the engine's fill at the 10:30 open (the factory anchors it to the 10:29 close, one 1m bar's open-to-close gap away); ATR14 = mean RTH range of the
previous 14 sessions (prior data only). No target. Flat at the 15:55 ET open. One trade per session.
Ported from the factory family fam_tod (research/t58_final_bots/engine/factory.py) with sig_m=990, hold_to=1314, sm=0.2, thr=0, mode="rth".
Used by Objective A (BOT-A, weight 0.25) in round 9: research/t58_final_bots/round9.
"""

import numpy as np
import pandas as pd

STRATEGY_NAME = "NQ time-of-day momentum 10:30 (T58)"
TZ = "America/New_York"
TIMEFRAME = "1m"
WARMUP_BARS = 0
MAX_TRADES_PER_DAY = 1
EXCLUDE_DAYS_OF_WEEK = [5, 6]
RTH0, RTH1 = 570, 960                      # 09:30 .. 16:00 ET, minutes of the New York day
FLAT = 954                                 # signal drops to 0 on the 15:54 bar: the engine exits at the 15:55 open
SIGNAL_MIN = 629                           # the 10:29 bar closes at 10:30: the decision bar
ATR_DAYS = 14
STOP_ATR = 0.2                             # stop = STOP_ATR x ATR14 below (long) / above (short) the decision close
THRESHOLD_ATR = 0.0                        # minimum |close - open| in ATR units (0 = any move)


def _sessions(df):
    """Session tables. A session starts at 18:00 ET (the futures day); RTH statistics come from its 09:30-15:59 bars."""
    ts = pd.to_datetime(df["timestamp"], utc=True).dt.tz_convert(TZ)
    mod = (ts.dt.hour * 60 + ts.dt.minute).to_numpy()
    cal = ts.dt.tz_localize(None).dt.normalize()
    sday = np.where(mod >= 1080, (cal + pd.Timedelta(days=1)).to_numpy(), cal.to_numpy()).astype("datetime64[D]")
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    days, inv = np.unique(sday, return_inverse=True)
    nd = len(days)
    rth = (mod >= RTH0) & (mod < RTH1)
    rh = np.full(nd, np.nan); rl = np.full(nd, np.nan)
    idx = [[] for _ in range(nd)]
    for i in np.flatnonzero(rth):
        idx[inv[i]].append(i)
    for d in range(nd):
        ii = idx[d]
        if ii:
            rh[d] = h[ii].max(); rl[d] = l[ii].min()
    rng = rh - rl
    atr = np.array([np.nan if d < ATR_DAYS else np.nanmean(rng[d - ATR_DAYS:d]) for d in range(nd)])
    return dict(mod=mod, o=o, c=c, idx=idx, nd=nd, atr=atr)


def _complete(P, ii, j):
    """Data guard, causal: at least 80% of the 1m bars from 09:30 through the decision bar are present (skips holidays, early closes and feed gaps;
    the research books dropped sessions with under 80% of their RTH bars)."""
    n = sum(1 for k in ii if k <= j)
    return n >= 0.8 * (P["mod"][j] - RTH0 + 1)


def generate_signals(df):
    P = _sessions(df); n = len(df)
    sig = np.zeros(n); slp = np.full(n, np.nan)
    mod, o, c = P["mod"], P["o"], P["c"]
    for d in range(P["nd"]):
        atr = P["atr"][d]; ii = P["idx"][d]
        if not ii or not (np.isfinite(atr) and atr > 0):
            continue
        # decision bar: the first bar at or after 10:29 (the 10:29 bar itself on a complete feed); everything it reads is at or before that bar
        j = next((k for k in ii if mod[k] >= SIGNAL_MIN), None)
        if j is None or mod[j] > SIGNAL_MIN + 5 or mod[ii[0]] > RTH0 + 5 or not _complete(P, ii, j):
            continue
        r = (c[j] - o[ii[0]]) / atr                     # 09:30 open -> decision close, in ATR units
        dd = 1 if r > THRESHOLD_ATR else (-1 if r < -THRESHOLD_ATR else 0)
        if not dd:
            continue
        dist = STOP_ATR * atr
        for k in ii:
            if k < j:
                continue
            if mod[k] >= FLAT:
                break
            sig[k] = dd; slp[k] = dist
    s = pd.Series(sig.astype(int), index=df.index)
    s.attrs["stop_loss_distance"] = pd.Series(slp, index=df.index)
    s.attrs["take_profit_distance"] = pd.Series(np.full(n, np.nan), index=df.index)
    return s
