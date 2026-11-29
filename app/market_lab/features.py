"""Bar preparation and the per-session table every department reads.

All features at decision time t use ONLY bars up to and including t. Session levels (prior high/low/close, overnight range) are computed from
COMPLETED sessions. Volatility regimes use the expanding rank of the PRIOR session's range, so no regime label ever uses the future.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pandas as pd

from app.objective_engine.regimes import expanding_rank

TZ = "America/Chicago"
ROLL_HOUR = 17
RTH_START = "08:30"       # CT; 09:30 ET
RTH_END = "15:00"         # CT; 16:00 ET


@dataclass
class Prepared:
    bars: pd.DataFrame                 # index = tz-aware UTC timestamps; columns o h l c v ; plus day (session date), mod (minute of local day), rth (bool)
    sessions: pd.DataFrame             # one row per trading day with RTH and overnight levels and regime
    instrument: str = ""
    meta: dict = field(default_factory=dict)

    @property
    def n_days(self) -> int:
        return int(len(self.sessions))


def _normalise(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    if not isinstance(d.index, pd.DatetimeIndex):
        tcol = next((c for c in d.columns if str(c).lower() in ("timestamp", "datetime", "time", "date", "ts")), None)
        if tcol is None:
            raise ValueError("bars need a DatetimeIndex or a timestamp/datetime column")
        d = d.set_index(pd.to_datetime(d[tcol], utc=True, errors="coerce")).drop(columns=[tcol])
    if d.index.tz is None:
        d.index = d.index.tz_localize("UTC")
    else:
        d.index = d.index.tz_convert("UTC")
    d = d[~d.index.isna()].sort_index()
    d = d[~d.index.duplicated(keep="last")]
    ren = {}
    for c in d.columns:
        lc = str(c).lower()
        for k, names in {"o": ("open", "o"), "h": ("high", "h"), "l": ("low", "l"), "c": ("close", "c", "last"), "v": ("volume", "vol", "v")}.items():
            if lc in names and k not in ren.values():
                ren[c] = k
    d = d.rename(columns=ren)
    for need in ("o", "h", "l", "c"):
        if need not in d.columns:
            raise ValueError(f"missing {need!r} (open/high/low/close) column")
    if "v" not in d.columns:
        d["v"] = 0.0
    return d[["o", "h", "l", "c", "v"]].astype(float)


def prepare(df: pd.DataFrame, instrument: str = "", *, rth_start: str = RTH_START, rth_end: str = RTH_END, tz: str = TZ, roll_hour: int = ROLL_HOUR) -> Prepared:
    b = _normalise(df)
    loc = b.index.tz_convert(tz)
    shifted = loc + pd.to_timedelta((loc.hour >= roll_hour).astype(int), unit="D")
    b["day"] = shifted.normalize().tz_localize(None)
    b["mod"] = loc.hour * 60 + loc.minute
    h0, m0 = (int(x) for x in rth_start.split(":"))
    h1, m1 = (int(x) for x in rth_end.split(":"))
    b["rth"] = (b["mod"] >= h0 * 60 + m0) & (b["mod"] < h1 * 60 + m1) & (loc.dayofweek < 5)
    b = b[b["day"].dt.dayofweek < 5]
    rth = b[b["rth"]]
    g = rth.groupby("day")
    s = pd.DataFrame({"rth_open": g["o"].first(), "rth_high": g["h"].max(), "rth_low": g["l"].min(), "rth_close": g["c"].last(), "rth_bars": g["c"].size()})
    s = s[s["rth_bars"] >= 30]
    on = b[~b["rth"]].groupby("day")
    s["on_high"], s["on_low"] = on["h"].max().reindex(s.index), on["l"].min().reindex(s.index)
    s["prev_high"], s["prev_low"], s["prev_close"] = s["rth_high"].shift(1), s["rth_low"].shift(1), s["rth_close"].shift(1)
    s["range"] = s["rth_high"] - s["rth_low"]
    s["prev_range"] = s["range"].shift(1)
    s["atr14"] = s["range"].rolling(14, min_periods=5).mean().shift(1)             # known at the previous close
    s["gap"] = s["rth_open"] - s["prev_close"]
    s["regime"] = expanding_rank(s["prev_range"].to_numpy(), warmup=60)
    r = s["regime"].to_numpy()
    s["vol_regime"] = np.where(r < 0, -1, np.minimum((r * 3).astype(int), 2))
    s["year"] = s.index.year
    return Prepared(b, s, instrument, {"rth": (rth_start, rth_end), "tz": tz, "n_bars": int(len(b))})
