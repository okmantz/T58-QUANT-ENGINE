"""Volatility regimes without leakage (document 9.2, "Regimes").

Trailing 20-day realised volatility is RANKED AGAINST AN EXPANDING HISTORY (the share of earlier values at or below today's), never against
the full sample, which would leak the future. The rank is cut into three groups (terciles) or two halves. The first ``warmup`` days have no
rank and are labelled -1 (excluded from regime tests).
"""
from __future__ import annotations

from typing import Optional, Sequence

import numpy as np

VOL_WINDOW = 20
WARMUP = 60


def trailing_vol(daily_returns: Sequence[float], window: int = VOL_WINDOW) -> np.ndarray:
    """Trailing ``window``-day standard deviation, known at the CLOSE of each day (day t uses days t-window+1 .. t). NaN before the window fills."""
    a = np.asarray(daily_returns, dtype=float)
    out = np.full(a.size, np.nan)
    if a.size < window:
        return out
    c = np.cumsum(np.insert(a, 0, 0.0)); c2 = np.cumsum(np.insert(a * a, 0, 0.0))
    n = window
    s = c[n:] - c[:-n]
    s2 = c2[n:] - c2[:-n]
    var = np.maximum((s2 - s * s / n) / (n - 1), 0.0)
    out[n - 1:] = np.sqrt(var)
    return out


def expanding_rank(values: np.ndarray, warmup: int = WARMUP) -> np.ndarray:
    """Percentile rank of ``values[t]`` among ``values[:t]`` (earlier days only). -1 where fewer than ``warmup`` earlier finite values exist."""
    v = np.asarray(values, dtype=float)
    n = v.size
    out = np.full(n, -1.0)
    seen: list = []
    import bisect
    for t in range(n):
        if np.isfinite(v[t]):
            if len(seen) >= warmup:
                out[t] = bisect.bisect_right(seen, v[t]) / len(seen)
            bisect.insort(seen, float(v[t]))
    return out


def vol_regimes(vol_series: Sequence[float], groups: int = 3, warmup: int = WARMUP) -> np.ndarray:
    """Integer regime per day: 0 .. groups-1 by expanding vol rank (0 = calmest), -1 where the rank is not yet defined.

    The regime on day t is decided with information through day t-1's close (the rank uses the volatility known at the PRIOR close), so a
    strategy cannot be credited for a regime it could not have known at the open."""
    v = np.asarray(vol_series, dtype=float)
    lagged = np.concatenate([[np.nan], v[:-1]])
    r = expanding_rank(lagged, warmup)
    out = np.full(v.size, -1, dtype=int)
    ok = r >= 0
    out[ok] = np.minimum((r[ok] * groups).astype(int), groups - 1)
    return out


def regime_from_market(daily_close: Sequence[float], groups: int = 3) -> np.ndarray:
    c = np.asarray(daily_close, dtype=float)
    ret = np.diff(np.log(np.where(c > 0, c, np.nan)), prepend=np.nan)
    ret = np.nan_to_num(ret, nan=0.0)
    return vol_regimes(trailing_vol(ret), groups)


def regime_from_pnl(daily_pnl: Sequence[float], groups: int = 3) -> np.ndarray:
    """Fallback when no market series is available: the strategy's own trailing P&L volatility (labelled ``strategy_pnl`` in reports)."""
    return vol_regimes(trailing_vol(daily_pnl), groups)


def labels_for_dates(dates, daily_close, groups: int = 3):
    """Market volatility regimes aligned to a DayPaths calendar. ``daily_close`` is a pandas Series of one close per session (index = session date).
    The expanding rank is computed on the WHOLE market series and then read at each date, which never looks ahead (each day ranks against earlier
    days only). Returns an int array (``-1`` = no regime yet) or ``None`` when the series is too short to rank."""
    import pandas as pd
    try:
        close = pd.Series(daily_close).dropna()
        if len(close) < WARMUP + VOL_WINDOW + 5:
            return None
        lab = pd.Series(regime_from_market(close.to_numpy(dtype=float), groups), index=pd.DatetimeIndex(close.index).normalize())
        lab = lab[~lab.index.duplicated(keep="last")]
        want = pd.DatetimeIndex(np.asarray(dates).astype("datetime64[D]"))
        out = lab.reindex(want, method="ffill").fillna(-1).to_numpy(dtype=int)
        return out
    except Exception:  # noqa: BLE001
        return None
