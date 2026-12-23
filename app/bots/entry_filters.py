"""The round-6 entry filters the shipped bots were researched with, applied at run time (2026-12-22).

Definitions are a port of the research code (research/t58-final-bots/engine/r6feat.py and r6.py::fapply, deleted from the tree on
2026-11-25, still in git history). Each filter removes a leg's ENTRY; none of them ever touches an open position.

  vix_chg5  prior VIX close / VIX close five sessions earlier
  vix_term  prior VIX close / prior VIX3M close
  tick_dir  prior NYSE TICK daily close x trade direction
  gap_abs   |09:30 ET open - prior 16:00 close| / mean RTH range of the prior 14 sessions        (entries from 09:30 ET only)
  va_dir    09:30 open above (+1) / inside (0) / below (-1) the prior RTH 70% value area x trade direction   (from 09:30 ET only)

"prior" means the last daily value dated strictly before the trade's session day (session day = 18:00 ET to 16:45 ET).

A value that cannot be computed: a replay keeps the trade (what the research did), a real-time run SKIPS it (``live=True``), because
the research never tested that leg with the filter switched off. Daily values live in data/filter_feeds/{vix,vix3m,tick_close}.csv; VIX and
VIX3M come from CBOE, NYSE TICK from a daily TradingView alert on USI:TICK (see docs/GO_LIVE_2026-12-22.md).
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Callable, Optional

import numpy as np
import pandas as pd

from app.data import macro_data

ET = "America/New_York"
OPEN_MIN, CLOSE_MIN = 930, 1320          # 09:30 and 16:00 ET as minutes after 18:00 ET of the prior calendar day
DAY_END_MIN = 1365                       # 16:45 ET
TICK_SIZE = {"NQ": 0.25, "ES": 0.25, "GC": 0.10}
MAX_STALE_SESSIONS = 2                   # weekdays between the last daily value and the session: 1 = normal, 2 = one holiday
MIN_RTH_BARS_LIVE = 180                  # a real-time run needs at least half of the prior regular session to use it
FEEDS = {"VIX": "vix", "VIX3M": "vix3m", "TICK": "tick_close"}
# Kept apart from data/macro on purpose: files there switch on the builder's external indicators, which changes other backtests.
SHIPPED_DIR = Path(__file__).resolve().parents[2] / "data" / "filter_feeds"


# ------------------------------------------------------------------------------------------------------------------ daily series
def _extra_dir() -> Path:
    """Where this install writes values it receives (the app's data folder; data/filter_feeds in a source checkout)."""
    from app.data.storage import get_app_base_dir
    return Path(get_app_base_dir()) / "data" / "filter_feeds"


def daily_series(feed: str) -> pd.Series:
    """Every source of a daily close merged; on the same date this install's own value wins, then the shipped file, then data/macro."""
    name = FEEDS[feed]
    out = pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    for folder in (_extra_dir(), SHIPPED_DIR, None):
        got = macro_data.load_series(name, folder)
        if len(got):
            out = out.combine_first(got) if len(out) else got
    return out.sort_index()


def record_daily(feed: str, day, value: float) -> None:
    """Store one completed daily close (a later message for the same date replaces it)."""
    d = _extra_dir()
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{FEEDS[feed]}.csv"
    s = macro_data.load_series(FEEDS[feed], d)
    s.loc[pd.Timestamp(day).normalize()] = float(value)
    s.sort_index().rename("value").rename_axis("date").reset_index().to_csv(p, index=False)


_REFRESH = {"at": 0.0}
_REFRESH_LOCK = threading.Lock()


def refresh_cboe_in_background(every_s: float = 3600.0) -> None:
    """Fetch VIX / VIX3M history from CBOE at most once an hour, off the trading thread. A failure leaves the files as they were."""
    with _REFRESH_LOCK:
        if time.monotonic() - _REFRESH["at"] < every_s and _REFRESH["at"]:
            return
        _REFRESH["at"] = time.monotonic()

    def run():
        for feed in ("VIX", "VIX3M"):
            try:
                got = macro_data.fetch_cboe(feed)
                d = _extra_dir()
                d.mkdir(parents=True, exist_ok=True)
                old = daily_series(feed)
                got = got.combine_first(old) if len(old) else got
                got.sort_index().dropna().rename("value").rename_axis("date").reset_index().to_csv(d / f"{FEEDS[feed]}.csv", index=False)
            except Exception:  # noqa: BLE001 -- staleness is checked at decision time, so a failed fetch can only hold a leg back
                pass

    threading.Thread(target=run, daemon=True, name="t58-cboe-refresh").start()


def _prior(series: pd.Series, day: pd.Timestamp, back: int = 0) -> tuple:
    """(value, date) of the ``back``-th observation before the last one dated before ``day``; (nan, None) when there is none."""
    i = int(series.index.searchsorted(day, side="left")) - 1 - back
    if i < 0:
        return float("nan"), None
    return float(series.iloc[i]), series.index[i]


def _fresh(last_date, day: pd.Timestamp) -> bool:
    return last_date is not None and int(np.busday_count(pd.Timestamp(last_date).date(), day.date())) <= MAX_STALE_SESSIONS


# ------------------------------------------------------------------------------------------------------------- price features
def session_day_and_minute(ts_utc: pd.DatetimeIndex) -> tuple:
    """(session day as a naive midnight, minutes since 18:00 ET of the prior calendar day) for UTC timestamps."""
    local = ts_utc.tz_convert(ET).tz_localize(None)
    mod = np.asarray(local.hour * 60 + local.minute)
    minute = (mod - 18 * 60) % 1440
    day = local.normalize() + pd.to_timedelta((mod >= 18 * 60).astype(int), unit="D")
    return day, minute


def _value_area(typical: np.ndarray, volume: np.ndarray, width: float) -> tuple:
    if volume.sum() <= 0:
        return float("nan"), float("nan")
    bins = np.floor(typical / width).astype(np.int64)
    levels, inverse = np.unique(bins, return_inverse=True)
    vol = np.bincount(inverse, volume)
    a = z = int(vol.argmax())
    total, goal = vol[a], 0.7 * vol.sum()
    while total < goal:
        left = vol[a - 1] if a > 0 else -1
        right = vol[z + 1] if z + 1 < len(vol) else -1
        if right >= left:
            z += 1
            total += vol[z]
        else:
            a -= 1
            total += vol[a]
    return float(levels[a] * width), float((levels[z] + 1) * width)


def session_features(df: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """One row per weekday session of a 1-minute frame (timestamp in UTC, naive = UTC): gap_abs, va (+1/0/-1), prior_rth_bars.

    A session that has not reached 09:30 yet has no row value (NaN). Row ``d`` uses only the 09:30 open of ``d`` and sessions before ``d``."""
    cols = ["gap_abs", "va", "prior_rth_bars"]
    if df is None or not len(df):
        return pd.DataFrame(columns=cols)
    ts = pd.DatetimeIndex(pd.to_datetime(df["timestamp"]))
    ts = ts.tz_localize("UTC") if ts.tz is None else ts.tz_convert("UTC")
    day, minute = session_day_and_minute(ts)
    keep = (minute < DAY_END_MIN) & (day.weekday < 5)
    if not keep.any():
        return pd.DataFrame(columns=cols)
    day, minute = day[keep], minute[keep]
    o, h, l, c = (df[k].to_numpy(float)[keep] for k in ("open", "high", "low", "close"))
    vol = df["volume"].to_numpy(float)[keep] if "volume" in df.columns else np.zeros(len(c))
    vol = np.nan_to_num(vol)
    starts = np.r_[0, np.flatnonzero(day.values[1:] != day.values[:-1]) + 1, len(day)]
    width = 4 * TICK_SIZE.get(symbol, 0.25)
    rows, ranges, prev = [], [], None          # prev = (rth high, rth low, close at 16:00, value area low, value area high, rth bars)
    for a, b in zip(starts[:-1], starts[1:]):
        m = minute[a:b]
        i0, i1 = a + int(np.searchsorted(m, OPEN_MIN)), a + int(np.searchsorted(m, CLOSE_MIN))
        gap = va = float("nan")
        reached_open = m[-1] >= OPEN_MIN - 1
        if reached_open and prev is not None and len(ranges) >= 14:
            if i0 < b and minute[i0] == OPEN_MIN:
                open930 = o[i0]
            else:                                 # no 09:30 bar (yet, or ever): the last close before it
                open930 = c[i0 - 1] if i0 > a else o[a]
            atr = float(np.mean(ranges[-14:]))
            if atr > 0:
                gap = abs(open930 - prev[2]) / atr
            lo_va, hi_va = prev[3], prev[4]
            if np.isfinite(lo_va):
                va = 1.0 if open930 > hi_va else (-1.0 if open930 < lo_va else 0.0)
        rows.append((day[a], gap, va, prev[5] if prev is not None else 0))
        close_1600 = c[i1 - 1] if i1 > a else c[a]
        if i1 > i0:
            rh, rl = float(h[i0:i1].max()), float(l[i0:i1].min())
            lo_va, hi_va = _value_area((h[i0:i1] + l[i0:i1] + c[i0:i1]) / 3.0, vol[i0:i1], width)
        else:
            rh = rl = close_1600
            lo_va = hi_va = float("nan")
        ranges.append(rh - rl)
        prev = (rh, rl, close_1600, lo_va, hi_va, int(i1 - i0))
    return pd.DataFrame(rows, columns=["day"] + cols).set_index("day")


# ------------------------------------------------------------------------------------------------------------------- the gate
class EntryFilters:
    """``check(leg, direction, entry_time)`` -> why the entry must be skipped, or None.

    ``windows(symbol)`` gives the 1-minute bars known now (real time); ``tables`` are precomputed ``session_features`` (replay)."""

    def __init__(self, *, live: bool, windows: Optional[Callable] = None, tables: Optional[dict] = None):
        self.live, self._windows, self._tables = bool(live), windows, tables or {}
        self._cache: dict = {}

    def _price(self, symbol: str, day: pd.Timestamp) -> tuple:
        """(gap_abs, va, prior session's RTH bar count) for a session."""
        table = self._tables.get(symbol)
        if table is None:
            got = self._cache.get((symbol, day))
            if got is not None:
                return got
            table = session_features(self._windows(symbol) if self._windows else None, symbol)
        if day not in table.index:
            return float("nan"), float("nan"), 0
        row = table.loc[day]
        got = (float(row["gap_abs"]), float(row["va"]), int(row["prior_rth_bars"]))
        if np.isfinite(got[0]) or np.isfinite(got[1]):
            self._cache[(symbol, day)] = got
        return got

    def value(self, name: str, symbol: str, direction: int, entry_time: pd.Timestamp) -> tuple:
        """(value, applies, why-unknown). ``applies`` is False when the research did not filter such an entry (before 09:30 ET)."""
        if self.live and name.startswith("vix"):
            refresh_cboe_in_background()
        t = pd.Timestamp(entry_time)
        t = t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
        days, minutes = session_day_and_minute(pd.DatetimeIndex([t]))
        day, minute = days[0], int(minutes[0])
        if name in ("vix_chg5", "vix_term"):
            vix = daily_series("VIX")
            a, when = _prior(vix, day)
            if self.live and not _fresh(when, day):
                return float("nan"), True, f"VIX close is missing or old (last {when.date() if when is not None else 'none'})"
            if name == "vix_chg5":
                b, _ = _prior(vix, day, back=5)
            else:
                b, when3 = _prior(daily_series("VIX3M"), day)
                if self.live and not _fresh(when3, day):
                    return float("nan"), True, f"VIX3M close is missing or old (last {when3.date() if when3 is not None else 'none'})"
            return (a / b if b else float("nan")), True, "no VIX history"
        if name == "tick_dir":
            v, when = _prior(daily_series("TICK"), day)
            if self.live and not _fresh(when, day):
                return float("nan"), True, f"NYSE TICK close is missing or old (last {when.date() if when is not None else 'none'})"
            return v * direction, True, "no NYSE TICK history"
        if name in ("gap_abs", "va_dir"):
            if minute < OPEN_MIN:
                return float("nan"), False, ""
            gap, va, bars = self._price(symbol, day)
            if self.live and bars < MIN_RTH_BARS_LIVE:
                return float("nan"), True, f"only {bars} bars of the prior regular session are loaded"
            v = gap if name == "gap_abs" else va * direction
            return v, True, "not enough 1-minute price history"
        return float("nan"), True, f"unknown filter {name!r}"

    def check(self, leg, direction: int, entry_time: pd.Timestamp) -> Optional[str]:
        for name, side, threshold in (getattr(leg, "entry_filters", None) or []):
            v, applies, unknown = self.value(name, leg.symbol, int(direction), entry_time)
            if not applies:
                continue
            if not np.isfinite(v):
                if self.live:
                    return f"entry filter {name} cannot be checked: {unknown}"
                continue
            if (side == "skip_low" and v <= threshold) or (side == "skip_high" and v >= threshold) or \
                    (side.startswith("skip_") and side in ("skip_with", "skip_against", "skip_inside") and v == threshold):
                return f"entry filter {name} {side} ({v:.4g} vs {threshold:g})"
            if side not in ("skip_low", "skip_high", "skip_with", "skip_against", "skip_inside"):
                return f"entry filter {name}: unknown rule {side!r}"
        return None


def describe(legs, *, live: bool = True, now: Optional[pd.Timestamp] = None) -> list:
    """Which daily feeds the legs' filters need, and whether each is current enough to trade on."""
    now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    now = now.tz_localize("UTC") if now.tzinfo is None else now
    day = session_day_and_minute(pd.DatetimeIndex([now.tz_convert("UTC")]))[0][0]
    while day.weekday() >= 5:
        day += pd.Timedelta(days=1)
    need: dict = {}
    for lg in legs:
        for name, _side, _thr in (getattr(lg, "entry_filters", None) or []):
            for feed in {"vix_chg5": ("VIX",), "vix_term": ("VIX", "VIX3M"), "tick_dir": ("TICK",)}.get(name, ()):
                need.setdefault(feed, []).append(lg.label)
    out = []
    for feed, labels in need.items():
        _v, when = _prior(daily_series(feed), day)
        out.append({"feed": feed, "legs": labels, "last": None if when is None else str(when.date()), "ok": _fresh(when, day)})
    return out
