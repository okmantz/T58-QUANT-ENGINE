"""Signal sources for bot legs: the library strategy's own ``generate`` output, read one closed leg-bar at a time.

Strategies emit a LEVEL signal per bar (+1 / -1 / 0) with per-bar stop and target distances; the engine fills at the NEXT bar's open.
A bot therefore needs exactly one thing per closed leg-bar: (signal, stop distance, target distance). Two sources give it:

  PrecomputedSignals  Simulation. ``generate`` runs ONCE over the replay span (plus warm-up). The library's look-ahead and prefix-invariance
                      tests guarantee a signal at bar j depends only on bars <= j, so reading the cached row is identical to computing it live.
  RollingSignals      Real-time. ``generate`` re-runs on the last ``lookback_days`` of 1-minute bars each time a leg-bar closes (~0.1-0.5 s).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
STRATEGIES_DIR = ROOT / "strategies"


@dataclass(frozen=True)
class LegSignal:
    sig: int
    stop: float          # price points; nan when the strategy gave none
    tp: float            # price points; nan when none
    bar_close: pd.Timestamp


def resolve_strategy_path(rel: str) -> Path:
    p = Path(rel)
    if not p.is_absolute():
        p = STRATEGIES_DIR / rel
    p = p.resolve()
    if STRATEGIES_DIR.resolve() not in p.parents and not p.exists():
        raise FileNotFoundError(rel)
    if not p.exists():
        raise FileNotFoundError(f"strategy file not found: {rel}")
    return p


def load_strategy(rel: str):
    from app.strategy.mql5 import MQL5Strategy
    from app.strategy.pinescript import PineScriptStrategy
    from app.strategy.python import PythonStrategy
    p = resolve_strategy_path(rel)
    if p.suffix == ".py":
        return PythonStrategy(str(p))
    text = p.read_text(encoding="utf-8")
    return MQL5Strategy(text) if p.suffix == ".mq5" else PineScriptStrategy(text)


def _tf_minutes(strategy, df_native: pd.DataFrame) -> int:
    from app.data.timeframe_resample import _resolve_python_declaration  # declared TIMEFRAME ("5m" ...) -> minutes
    decl = _resolve_python_declaration(strategy) if hasattr(strategy, "module_attr") else None
    label = getattr(decl, "execution_timeframe", None) if decl else None
    if not label:
        from app.data.timeframe_resample import _resolve_directive_declaration
        d2 = _resolve_directive_declaration(strategy)
        label = getattr(d2, "execution_timeframe", None)
    if not label:
        return 1
    s = str(label).lower()
    if s.endswith("m"):
        return int(s[:-1])
    if s.endswith("h"):
        return int(s[:-1]) * 60
    return 1


def strategy_timeframe_minutes(strategy) -> int:
    return _tf_minutes(strategy, None)


def _generate(strategy, df_1m: pd.DataFrame):
    from app.data.timeframe_resample import prepare_timeframe_aligned_data
    d2, _w = prepare_timeframe_aligned_data(df_1m, strategy)
    res = strategy.generate(d2)
    sig = res.signals.to_numpy()
    stop = res.stop_loss_distance.to_numpy(dtype=float) if res.stop_loss_distance is not None else np.full(len(sig), np.nan)
    tp = res.take_profit_distance.to_numpy(dtype=float) if res.take_profit_distance is not None else np.full(len(sig), np.nan)
    return pd.DatetimeIndex(pd.to_datetime(d2["timestamp"])), sig, stop, tp


def with_clock(df: pd.DataFrame, symbol: Optional[str]) -> pd.DataFrame:
    """Tell the strategy what the timestamps mean. Live bars (TradingView, a broker, the delayed feed) arrive without the instrument's
    clock, and a strategy with an exchange-hours filter (Ind Rule's "afternoon") then silently read UTC as exchange time and signalled
    at a different time of day than the backtest. Bars that already carry their clock are returned unchanged."""
    if not symbol or "source_timezone" in (df.attrs or {}):
        return df
    from app.data.session_clock import session_profile
    prof = session_profile(symbol)
    out = df.copy(deep=False)
    out.attrs = {**(df.attrs or {}), "source_timezone": "UTC", "exchange_timezone": prof.zone, "session_kind": prof.kind, "instrument": symbol}
    return out


def _breakeven_at(strategy) -> float:
    """BREAKEVEN_AT declared by a strategy: move the stop to entry once price covers this fraction of the way to the target (0 = never)."""
    try:
        v = strategy.module_attr("BREAKEVEN_AT", 0.0) if hasattr(strategy, "module_attr") else 0.0
        return min(0.95, max(0.0, float(v or 0.0)))
    except Exception:  # noqa: BLE001
        return 0.0


def _daily_cap(strategy) -> Optional[int]:
    """The strategy's own MAX_TRADES_PER_DAY (one-shot-per-day systems), or None."""
    try:
        v = strategy.module_attr("MAX_TRADES_PER_DAY", None) if hasattr(strategy, "module_attr") else None
        return int(v) if v else None
    except Exception:  # noqa: BLE001
        return None


class PrecomputedSignals:
    def __init__(self, strategy, df_1m: pd.DataFrame, tf_minutes: int, keep_from: Optional[pd.Timestamp] = None):
        idx, sig, stop, tp = _generate(strategy, df_1m)
        self.max_trades_per_day = _daily_cap(strategy)
        self.breakeven_at = _breakeven_at(strategy)
        self.tf = max(1, int(tf_minutes))
        # key by the leg-bar CLOSE time (bar start + tf) in UTC, as int64 nanoseconds in a sorted array (a binary search, not a dict of a million entries)
        close = (idx + pd.Timedelta(minutes=self.tf))
        if close.tz is None:
            close = close.tz_localize("UTC")
        ns = close.as_unit("ns").asi8
        if keep_from is not None:           # the warm-up bars were only needed to compute the signals: nothing ever asks for them again
            k = int(np.searchsorted(ns, pd.Timestamp(keep_from).value, side="left"))
            ns, sig, stop, tp = ns[k:], sig[k:], stop[k:], tp[k:]
        self._ns = np.ascontiguousarray(ns)
        self._sig, self._stop, self._tp = sig.copy(), stop.copy(), tp.copy()
        del idx, close

    def at(self, bar_close: pd.Timestamp) -> Optional[LegSignal]:
        key = pd.Timestamp(bar_close).value
        i = int(np.searchsorted(self._ns, key))
        if i >= len(self._ns) or self._ns[i] != key:
            return None
        return LegSignal(int(self._sig[i]), float(self._stop[i]), float(self._tp[i]), pd.Timestamp(bar_close))


def closed_bars_plus_next(df: pd.DataFrame, bar_close: pd.Timestamp, tf_minutes: int) -> pd.DataFrame:
    """The bars that had closed by ``bar_close``, followed by a flat placeholder for the bar that is opening now.

    In a backtest the next bar always exists, and some strategies only mark a signal when it does (their entry is "the next bar's open").
    Live it has not happened yet, so without a placeholder those strategies signalled one whole bar late. The placeholder repeats the last
    close with no range and no volume: it carries no information about the future and cannot move a price level.
    """
    ts = df["timestamp"]
    cut = pd.Timestamp(bar_close)
    if getattr(ts.dtype, "tz", None) is None:
        cut = cut.tz_convert("UTC").tz_localize(None) if cut.tzinfo is not None else cut
    else:
        cut = (cut.tz_localize("UTC") if cut.tzinfo is None else cut).tz_convert(ts.dtype.tz)
    i = int(ts.searchsorted(cut, side="left"))
    if i < 1:
        return df
    past = df.iloc[:i]
    last = float(past["close"].iloc[-1])
    ahead = pd.DataFrame({"timestamp": pd.Series([cut + pd.Timedelta(minutes=k) for k in range(tf_minutes)], dtype=ts.dtype)})
    for col in ("open", "high", "low", "close"):
        ahead[col] = last
    if "volume" in df.columns:
        ahead["volume"] = 0
    out = pd.concat([past, ahead], ignore_index=True)
    out.attrs = dict(df.attrs or {})
    return out


class RollingSignals:
    """Real-time source: recompute over the trailing window each time a leg-bar closes."""

    def __init__(self, strategy, tf_minutes: int, get_window, symbol: Optional[str] = None):
        self.strategy, self.tf, self._get, self.symbol = strategy, max(1, int(tf_minutes)), get_window, symbol
        self.max_trades_per_day = _daily_cap(strategy)
        self.breakeven_at = _breakeven_at(strategy)

    def at(self, bar_close: pd.Timestamp) -> Optional[LegSignal]:
        df = self._get()
        if df is None or len(df) < 50:
            return None
        df = closed_bars_plus_next(df, bar_close, self.tf)
        idx, sig, stop, tp = _generate(self.strategy, with_clock(df, self.symbol))
        want = pd.Timestamp(bar_close) - pd.Timedelta(minutes=self.tf)
        if idx.tz is None:
            idx = idx.tz_localize("UTC")
        pos = idx.searchsorted(want)
        if pos >= len(idx) or idx[pos] != want:
            return None
        return LegSignal(int(sig[pos]), float(stop[pos]), float(tp[pos]), pd.Timestamp(bar_close))
