"""
NQ DTR 3m  (the two DTR documents: student handbook v1.0 and trading guide, written as rules)

SEQUENCE (buys; sells are the mirror image)
  1. MACRO bias (the handbook leaves it to the trader). MACRO = "auto" uses yesterday's close against the average of the prior 20 daily closes;
     set MACRO = "long" or "short" to apply your own read.
  2. M30: a meaningful macro-aligned candle. Its BODY midpoint (open + close) / 2 is the reaction area. A later M30 close through the candle's
     open kills it.
  3. Price retraces into the area.
  4. M3 displacement away from it (>= LEG_ATR ATRs, little overlap).
  5. 0.50 of the displacement, measured body to body. Price must touch it and a CLOSED candle must reject or reclaim it.
  6. ENTRY next candle. STOP beyond the confirmation candle. TARGET opposing liquidity (M30 swing high, prior-day high or the leg high),
     at least MIN_R away. BREAKEVEN_AT: the stop moves to entry when price has covered half the way to the target.
  A close back below the origin of the displacement cancels the setup. No chasing: the retest must come within RETEST_BARS.

The documents leave "meaningful", area width and stop buffer to judgment. The constants below are this file's choices for those.
"""
import numpy as np
import pandas as pd

STRATEGY_NAME = "DTR NQ 3m"
TIMEFRAME = "3m"
WARMUP_BARS = 0
EXCLUDE_DAYS_OF_WEEK = [5]
BACKTEST_NOTE = "Tested on NQ 2020-2026, these mechanical rules LOST money after costs (about -0.08R a trade, 1628 trades). Use for practice and paper only."
BREAKEVEN_AT = 0.5          # fraction of the entry-to-target distance
MAX_TRADES_PER_DAY = 3

MACRO = "auto"              # "auto" | "long" | "short"
TZ = "America/New_York"
ENTRY_FROM, ENTRY_TO = 7 * 60, 15 * 60 + 30     # entry window, New York time
M30_BODY = 1.2              # M30 body at least this x the average of the prior 20 bodies
M30_SOLID = 0.6             # body share of the candle's range
AREA_HALF = 0.2             # reaction area: midpoint +/- this x body
ZONE_LIFE = 48              # M30 candles a zone stays usable
LEG_ATR, LEG_EFF, LEG_BARS = 3.0, 0.6, 25
RETEST_BARS = 25
STOP_ATR = 0.05
MIN_R = 1.0


def _local(df):
    ts = pd.to_datetime(df["timestamp"])
    if ts.dt.tz is None:
        ts = ts.dt.tz_localize("UTC")
    return ts.dt.tz_convert(TZ)


def generate_signals(df):
    loc = _local(df)
    mod = (loc.dt.hour * 60 + loc.dt.minute).to_numpy()
    day = (loc.dt.year * 10000 + loc.dt.month * 100 + loc.dt.day).to_numpy()
    bucket = day * 100 + mod // 30
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    n = len(c)
    pc = np.r_[c[:1], c[:-1]]
    tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
    atr = pd.Series(tr).rolling(14, min_periods=14).mean().to_numpy()

    sig = np.zeros(n); slp = np.full(n, np.nan); tpp = np.full(n, np.nan)
    daily = []                          # completed regular-session closes
    day_hi = day_lo = None; prev_hi = prev_lo = None
    rth_close = None; cur_day = None
    m30 = []                            # closed M30 candles (o, h, l, c)
    cur = None                          # forming M30 candle [bucket, o, h, l, c]
    zones = {1: [], -1: []}             # [mid, half, open, born_index]
    st = {1: None, -1: None}            # setup per direction, in mirrored prices

    def close_m30():
        nonlocal cur
        _, mo, mh, ml, mc = cur
        cur = None
        prior = [abs(x[3] - x[0]) for x in m30[-20:]]
        m30.append((mo, mh, ml, mc))
        k = len(m30) - 1
        for d in (1, -1):
            zones[d] = [z for z in zones[d] if (mc - z[2]) * d >= 0 and k - z[3] <= ZONE_LIFE]
            body = (mc - mo) * d
            if len(prior) >= 3 and body > 0 and mh > ml and body >= M30_BODY * (sum(prior) / len(prior)) and body / (mh - ml) >= M30_SOLID:
                zones[d].append([(mo + mc) / 2.0, body * AREA_HALF, mo, k])

    def liquidity(d, entry, risk, leg_ext):
        """Nearest untaken opposing level at least MIN_R away, in mirrored prices."""
        cands = [leg_ext]
        prev = prev_hi if d > 0 else (None if prev_lo is None else -prev_lo)
        if prev is not None:
            cands.append(prev)
        lo_k = max(1, len(m30) - 96)
        ext = [x[1] if d > 0 else -x[2] for x in m30]
        running = -np.inf
        for k in range(len(m30) - 2, lo_k - 1, -1):     # newest first; "running" is the highest point made after candle k
            running = max(running, ext[k + 1])
            if ext[k] >= ext[k - 1] and ext[k] >= ext[k + 1] and ext[k] > running:
                cands.append(ext[k])
        far = [x for x in cands if x - entry >= MIN_R * risk]
        return min(far) if far else None

    for j in range(n):
        if day[j] != cur_day:
            if rth_close is not None:
                daily.append(rth_close)
            if day_hi is not None:
                prev_hi, prev_lo = day_hi, day_lo
            cur_day, rth_close, day_hi, day_lo = day[j], None, None, None
        day_hi = h[j] if day_hi is None else max(day_hi, h[j])
        day_lo = l[j] if day_lo is None else min(day_lo, l[j])
        if 570 <= mod[j] < 960:
            rth_close = c[j]
        if cur is not None and cur[0] != bucket[j]:
            close_m30()
        if cur is None:
            cur = [bucket[j], o[j], h[j], l[j], c[j]]
        else:
            cur[2] = max(cur[2], h[j]); cur[3] = min(cur[3], l[j]); cur[4] = c[j]

        a = atr[j]
        if MACRO == "long":
            macro = 1
        elif MACRO == "short":
            macro = -1
        elif len(daily) >= 5:
            macro = 1 if daily[-1] >= float(np.mean(daily[-20:])) else -1
        else:
            macro = 0

        if macro and np.isfinite(a) and a > 0:
            d = macro
            st[-d] = None
            mo, mc = o[j] * d, c[j] * d
            mh, ml = (h[j], l[j]) if d > 0 else (-l[j], -h[j])
            top, bot = max(mo, mc), min(mo, mc)
            s = st[d]
            if s is None:
                for z in zones[d]:
                    mid = z[0] * d
                    if ml <= mid + z[1] and mh >= mid - z[1]:
                        st[d] = {"zone": z, "low_i": j, "low": ml, "origin": bot, "leg": False, "touch": None, "top": top, "ext": mh, "armed": 0}
                        break
            elif not s["leg"]:
                if ml < s["low"]:
                    s.update(low_i=j, low=ml, origin=bot, top=top, ext=mh)
                elif j - s["low_i"] > LEG_BARS:
                    st[d] = None
                else:
                    s["top"] = max(s["top"], top); s["ext"] = max(s["ext"], mh)
                    bodies = float(np.abs(c[s["low_i"]:j + 1] - o[s["low_i"]:j + 1]).sum())
                    if mc - s["low"] >= LEG_ATR * a and bodies > 0 and (mc - s["origin"]) / bodies >= LEG_EFF:
                        s["leg"], s["armed"] = True, j
            else:
                level = (s["origin"] + s["top"]) / 2.0
                if mc < s["origin"] or j - s["armed"] > RETEST_BARS:
                    st[d] = None
                elif ml <= level:
                    s["touch"] = level if s["touch"] is None else s["touch"]
                if st[d] is not None and s["touch"] is not None:
                    if mc > s["touch"] and mc > mo and ml <= s["touch"] + 0.25 * a and ENTRY_FROM <= mod[j] < ENTRY_TO:
                        stop = ml - STOP_ATR * a
                        risk = mc - stop
                        tgt = liquidity(d, mc, risk, s["ext"]) if risk > 0.25 * a else None
                        if tgt is not None:
                            sig[j], slp[j], tpp[j] = d, risk, tgt - mc
                        if s["zone"] in zones[d]:
                            zones[d].remove(s["zone"])
                        st[d] = None
                elif st[d] is not None and top > s["top"]:       # still extending before the retest: the 0.50 moves with it
                    s["top"], s["ext"], s["armed"] = top, max(s["ext"], mh), j

    out = pd.Series(sig.astype(int), index=df.index)
    out.attrs["stop_loss_distance"] = pd.Series(slp, index=df.index)
    out.attrs["take_profit_distance"] = pd.Series(tpp, index=df.index)
    return out
