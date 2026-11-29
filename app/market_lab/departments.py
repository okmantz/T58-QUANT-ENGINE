"""The eight research departments. Each returns EVENTS: the bars at which a behaviour was observable, with a fixed, pre-declared direction.

An event row: ``pos`` (bar position at which the information is complete -- the trade could only be entered at the CLOSE of this bar),
``dir`` (+1 long, -1 short; fixed by the behaviour's definition, never chosen after seeing results), ``behavior``, ``dept``, ``kind``
("drift": signed forward return vs a time-of-day matched baseline; "vol": absolute forward move vs baseline).
A department that needs data it was not given (a second market, an event calendar) says so instead of inventing results.
"""
from __future__ import annotations

from typing import Callable, Dict, List, Optional

import numpy as np
import pandas as pd

from .features import Prepared

DEPARTMENTS = ("auction", "liquidity", "volatility", "temporal", "cross_market", "statistical", "inventory", "event")
LABELS = {"auction": "Auction behavior", "liquidity": "Liquidity behavior", "volatility": "Volatility behavior", "temporal": "Temporal behavior",
          "cross_market": "Cross-market behavior", "statistical": "Statistical behavior", "inventory": "Inventory behavior", "event": "Event behavior"}
MECHANISM = {
    "auction": "Price that cannot hold beyond the prior session's accepted range shows rejection; acceptance beyond it shows initiative flow.",
    "liquidity": "Stops cluster beyond recent swing points; a sweep that immediately fails leaves aggressive traders trapped.",
    "volatility": "Volatility clusters: compression precedes expansion, and the first directional expansion bar carries information.",
    "temporal": "Order flow is not uniform through the session: opens, closes and handovers concentrate hedging and rebalancing.",
    "cross_market": "Related index futures price the same risk; a temporary divergence is arbitraged or reveals the leader.",
    "statistical": "Returns carry short-horizon dependence: after extreme moves prices continue (inventory pressure) or revert (liquidity provision).",
    "inventory": "The overnight session carries positions into the cash open; the gap and its location show how that inventory is received.",
    "event": "Scheduled information is priced in two steps: pre-event compression, then repricing whose first move may persist or fade.",
}



def prior_quantile(values: np.ndarray, day: np.ndarray, q: float, warmup_days: int = 60, every: int = 10) -> np.ndarray:
    """Per-bar threshold: the q-quantile of ``values`` over COMPLETED earlier days only (NaN during warm-up). Vectorised per day, so a bar never
    sees its own day's or any later data."""
    v = np.asarray(values, dtype=float)
    out = np.full(v.size, np.nan)
    codes, uniq = pd.factorize(day, sort=True)
    bounds = np.searchsorted(codes, np.arange(len(uniq) + 1))
    hist = []
    for i in range(len(uniq)):
        a, b = bounds[i], bounds[i + 1]
        if i >= warmup_days and hist:
            h = np.concatenate(hist)
            h = h[np.isfinite(h)]
            if h.size > 500:
                out[a:b] = np.quantile(h, q)
        seg = v[a:b][::every]
        hist.append(seg)
    return out


def _ev(pos, direction, behavior, dept, kind="drift") -> pd.DataFrame:
    pos = np.asarray(pos, dtype=int)
    return pd.DataFrame({"pos": pos, "dir": direction if np.ndim(direction) else np.full(pos.size, direction), "behavior": behavior, "dept": dept, "kind": kind})


def _arrays(P: Prepared):
    b = P.bars
    return b["o"].to_numpy(), b["h"].to_numpy(), b["l"].to_numpy(), b["c"].to_numpy(), b["day"].to_numpy(), b["mod"].to_numpy(), b["rth"].to_numpy()


def _first_per_day(mask: np.ndarray, day: np.ndarray) -> np.ndarray:
    pos = np.nonzero(mask)[0]
    if pos.size == 0:
        return pos
    d = day[pos]
    keep = np.r_[True, d[1:] != d[:-1]]
    return pos[keep]


def _session_level(P: Prepared, col: str) -> np.ndarray:
    return P.sessions[col].reindex(P.bars["day"].values).to_numpy()


# ---------------------------------------------------------------------------------------------------------------- auction
def auction(P: Prepared, **_) -> List[pd.DataFrame]:
    o, h, l, c, day, mod, rth = _arrays(P)
    ph, pl = _session_level(P, "prev_high"), _session_level(P, "prev_low")
    out = []
    n = len(c)
    # break: first RTH close beyond the prior session extreme; 'follow' enters at that close
    brk_hi = rth & (c > ph)
    brk_lo = rth & (c < pl)
    out.append(_ev(_first_per_day(brk_hi, day), +1, "break_prior_high_follow", "auction"))
    out.append(_ev(_first_per_day(brk_lo, day), -1, "break_prior_low_follow", "auction"))
    # failed break: a bar that traded above the prior high and then a later bar CLOSES back below it within 15 minutes (known only at that close)
    for side, lvl, beyond, back, d in (("high", ph, h > ph, c < ph, -1), ("low", pl, l < pl, c > pl, +1)):
        if side == "low":
            beyond = l < pl
        e = np.zeros(n, dtype=bool)
        be = pd.Series(beyond & rth).astype(int).rolling(15, min_periods=1).max().shift(1).fillna(0).to_numpy().astype(bool)
        e = be & back & rth
        # only the first failure per day, and only when the bar before was still beyond/at the level
        out.append(_ev(_first_per_day(e, day), d, f"failed_break_prior_{side}_fade", "auction"))
    return [x for x in out if len(x)]


# ------------------------------------------------------------------------------------------------------------- liquidity
def liquidity(P: Prepared, lookback: int = 30, **_) -> List[pd.DataFrame]:
    o, h, l, c, day, mod, rth = _arrays(P)
    H = pd.Series(h).rolling(lookback).max().shift(1).to_numpy()
    L = pd.Series(l).rolling(lookback).min().shift(1).to_numpy()
    sweep_hi = rth & (h > H) & (c < H)        # poked above the recent swing high and closed back under it
    sweep_lo = rth & (l < L) & (c > L)
    out = []
    for m, d, name in ((sweep_hi, -1, "sweep_high_close_back_fade"), (sweep_lo, +1, "sweep_low_close_back_fade")):
        pos = np.nonzero(m)[0]
        if pos.size:
            # one event per 30 bars so overlapping events do not stack
            keep = np.r_[True, np.diff(pos) >= lookback]
            out.append(_ev(pos[keep], d, name, "liquidity"))
    return out


# ------------------------------------------------------------------------------------------------------------- volatility
def volatility(P: Prepared, **_) -> List[pd.DataFrame]:
    o, h, l, c, day, mod, rth = _arrays(P)
    rng = pd.Series(h - l)
    r30 = rng.rolling(30).sum()
    r30p = r30.shift(1).to_numpy()
    t10, t20 = prior_quantile(r30p, day, 0.10), prior_quantile(r30p, day, 0.20)
    comp = rth & (r30p <= t10)
    avg = rng.rolling(30).mean().shift(1).to_numpy()
    expand = rth & (rng.to_numpy() > 2.0 * avg) & (r30p <= t20)
    out = []
    pos = np.nonzero(comp)[0]
    if pos.size:
        keep = np.r_[True, np.diff(pos) >= 60]
        out.append(_ev(pos[keep], +1, "compression_state_abs_move", "volatility", "vol"))
    up = expand & (c > o)
    dn = expand & (c < o)
    for m, d, name in ((up, +1, "expansion_bar_up_follow"), (dn, -1, "expansion_bar_down_follow")):
        pos = np.nonzero(m)[0]
        if pos.size:
            keep = np.r_[True, np.diff(pos) >= 30]
            out.append(_ev(pos[keep], d, name, "volatility"))
    return out


# --------------------------------------------------------------------------------------------------------------- temporal
def temporal(P: Prepared, **_) -> List[pd.DataFrame]:
    o, h, l, c, day, mod, rth = _arrays(P)
    out = []
    start = int(P.meta["rth"][0].split(":")[0]) * 60 + int(P.meta["rth"][0].split(":")[1])
    for k, off in enumerate(range(0, 360, 30)):
        slot = start + off
        m = rth & (mod == slot + 29)              # decision at the CLOSE of the slot's last minute... enters at slot end
        pos = np.nonzero(m)[0]
        if pos.size:
            out.append(_ev(pos, +1, f"slot_{slot // 60:02d}{slot % 60:02d}_next_long", "temporal"))
    return out


# --------------------------------------------------------------------------------------------------------------- statistical
def statistical(P: Prepared, window: int = 30, **_) -> List[pd.DataFrame]:
    o, h, l, c, day, mod, rth = _arrays(P)
    r = pd.Series(c).diff(window)
    ar = np.abs(r).shift(1).to_numpy()
    ext = rth & (ar >= prior_quantile(ar, day, 0.90))
    out = []
    for m, d, name in ((ext & (r > 0), +1, "extreme_up_30m_momentum"), (ext & (r > 0), -1, "extreme_up_30m_reversion"),
                       (ext & (r < 0), -1, "extreme_down_30m_momentum"), (ext & (r < 0), +1, "extreme_down_30m_reversion")):
        pos = np.nonzero(m.to_numpy() if hasattr(m, "to_numpy") else m)[0]
        if pos.size:
            keep = np.r_[True, np.diff(pos) >= window]
            out.append(_ev(pos[keep], d, name, "statistical"))
    return out


# ---------------------------------------------------------------------------------------------------------------- inventory
def inventory(P: Prepared, **_) -> List[pd.DataFrame]:
    o, h, l, c, day, mod, rth = _arrays(P)
    gap, atr = _session_level(P, "gap"), _session_level(P, "atr14")
    start = int(P.meta["rth"][0].split(":")[0]) * 60 + int(P.meta["rth"][0].split(":")[1])
    dec = rth & (mod == start + 5)                 # five minutes into the cash session
    big = np.abs(gap) > 0.3 * atr
    out = []
    for m, d, name in ((dec & big & (gap > 0), +1, "gap_up_follow"), (dec & big & (gap > 0), -1, "gap_up_fade"),
                       (dec & big & (gap < 0), -1, "gap_down_follow"), (dec & big & (gap < 0), +1, "gap_down_fade")):
        pos = np.nonzero(m)[0]
        if pos.size:
            out.append(_ev(pos, d, name, "inventory"))
    # overnight-to-RTH: where the RTH open sits inside the overnight range
    on_h, on_l = _session_level(P, "on_high"), _session_level(P, "on_low")
    loc = (o - on_l) / np.where(on_h - on_l > 0, on_h - on_l, np.nan)
    rth_open_px = pd.Series(o).where(rth & (mod == start)).groupby(P.bars["day"].values).transform("max").to_numpy()
    pos_in_range = (rth_open_px - on_l) / np.where(on_h - on_l > 0, on_h - on_l, np.nan)
    for m, d, name in ((dec & (pos_in_range >= 0.8), +1, "open_near_on_high_follow"), (dec & (pos_in_range >= 0.8), -1, "open_near_on_high_fade"),
                       (dec & (pos_in_range <= 0.2), -1, "open_near_on_low_follow"), (dec & (pos_in_range <= 0.2), +1, "open_near_on_low_fade")):
        pos = np.nonzero(m)[0]
        if pos.size:
            out.append(_ev(pos, d, name, "inventory"))
    return out


# ------------------------------------------------------------------------------------------------------------- cross-market
def cross_market(P: Prepared, peer: Optional[Prepared] = None, z: float = 2.0, window: int = 60, **_) -> List[pd.DataFrame]:
    if peer is None:
        return []
    a = P.bars["c"]
    b = peer.bars["c"].reindex(P.bars.index, method="ffill", tolerance=pd.Timedelta("2min"))
    ra, rb = np.log(a).diff(window), np.log(b).diff(window)
    spread = (ra - rb)
    mu, sd = spread.rolling(2000, min_periods=500).mean().shift(1), spread.rolling(2000, min_periods=500).std().shift(1)
    zs = ((spread - mu) / sd).to_numpy()
    rth = P.bars["rth"].to_numpy()
    out = []
    for m, d, name in ((rth & (zs > z), -1, "this_market_rich_vs_peer_fade"), (rth & (zs < -z), +1, "this_market_cheap_vs_peer_fade"),
                       (rth & (zs > z), +1, "this_market_leads_up_follow"), (rth & (zs < -z), -1, "this_market_leads_down_follow")):
        pos = np.nonzero(m)[0]
        if pos.size:
            keep = np.r_[True, np.diff(pos) >= window]
            out.append(_ev(pos[keep], d, name, "cross_market"))
    return out


# --------------------------------------------------------------------------------------------------------------------- event
def event(P: Prepared, events: Optional[List] = None, **_) -> List[pd.DataFrame]:
    if not events:
        return []
    idx = P.bars.index
    pos_list = np.searchsorted(idx.values, pd.to_datetime(pd.Series(events), utc=True).dt.tz_convert("UTC").dt.tz_localize(None).values.astype("datetime64[ns]"))
    c = P.bars["c"].to_numpy()
    pre, post = [], []
    for p in pos_list:
        if 30 <= p < len(c) - 10:
            pre.append(p - 1)
            move = c[p + 4] - c[p - 1]                   # the first five minutes after the release (known at p+4's close)
            post.append((p + 4, 1 if move > 0 else -1 if move < 0 else 0))
    out = []
    if pre:
        out.append(_ev(pre, +1, "pre_event_state_abs_move", "event", "vol"))
    post = [(p, d) for p, d in post if d != 0]
    if post:
        out.append(_ev([p for p, _ in post], [d for _, d in post], "post_event_first_5m_follow", "event"))
        out.append(_ev([p for p, _ in post], [-d for _, d in post], "post_event_first_5m_fade", "event"))
    return out


REGISTRY: Dict[str, Callable] = {"auction": auction, "liquidity": liquidity, "volatility": volatility, "temporal": temporal, "cross_market": cross_market,
                                 "statistical": statistical, "inventory": inventory, "event": event}
NEEDS = {"cross_market": "a second market's bars (e.g. ES when testing NQ)", "event": "a list of scheduled-announcement timestamps"}


def collect(P: Prepared, depts=DEPARTMENTS, **kw) -> Dict[str, pd.DataFrame]:
    """{dept: events DataFrame (possibly empty)}"""
    out = {}
    for d in depts:
        parts = REGISTRY[d](P, **kw)
        out[d] = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["pos", "dir", "behavior", "dept", "kind"])
    return out
