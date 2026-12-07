"""Free, no-key CME futures bars (Yahoo Finance chart data) for the Signal desk.

Two uses, and only these two:

  * WARM-UP HISTORY. ``load_history`` fills the pushed-bar store with two years of daily bars and the last few days of 1-minute bars, so a
    strategy has the history it needs without a person exporting CSV files. A bar that really arrived from TradingView is never overwritten.
  * PRACTICE SIGNALS. ``DelayedFeed`` lets a desk bot run with no setup at all. The exchange makes free data wait about 10 minutes, so
    every ticket it produces is marked PRACTICE: it shows how the desk works and must not be traded.

It is never used as a silent stand-in for a live feed: if a live feed stops, the desk says so (and tells you to get out).
The service is unofficial and can change or refuse; every failure surfaces as ``FreeDataError`` with a plain message.
"""
from __future__ import annotations

import math
import threading
import time
from typing import Callable, Optional

import pandas as pd

from app.bots import price_push

SYMBOLS = {"NQ": "NQ=F", "ES": "ES=F", "GC": "GC=F"}
URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
CACHE_SECONDS = 25.0
DELAY_MINUTES = 10

_cache: dict = {}
_lock = threading.Lock()


class FreeDataError(RuntimeError):
    pass


def _http_get(url: str, params: dict) -> dict:
    import requests
    try:
        r = requests.get(url, params=params, timeout=10, headers={"User-Agent": "Mozilla/5.0 (T58 Quant Engine)"})
        if r.status_code != 200:
            raise FreeDataError(f"the free price service answered HTTP {r.status_code}")
        return r.json()
    except FreeDataError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise FreeDataError(f"could not reach the free price service ({type(exc).__name__}). Check your internet connection.") from exc


def parse_chart(payload: dict) -> pd.DataFrame:
    """The service's JSON as timestamp(UTC)/open/high/low/close/volume, bad and empty rows dropped."""
    try:
        res = payload["chart"]["result"][0]
        ts = res["timestamp"]
        q = res["indicators"]["quote"][0]
    except (KeyError, IndexError, TypeError) as exc:
        raise FreeDataError("the free price service sent an answer without prices") from exc
    rows = []
    for t, o, h, l, c, v in zip(ts, q.get("open", []), q.get("high", []), q.get("low", []), q.get("close", []),
                                q.get("volume") or [0] * len(ts)):
        if any(x is None or not math.isfinite(float(x)) or float(x) <= 0 for x in (o, h, l, c)):
            continue
        o, h, l, c = float(o), float(h), float(l), float(c)
        rows.append((int(t), o, max(h, o, c), min(l, o, c), c, float(v or 0.0)))
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"]).drop_duplicates("ts").sort_values("ts")
    df.insert(0, "timestamp", pd.to_datetime(df.pop("ts"), unit="s", utc=True))
    return df.reset_index(drop=True)


def fetch(symbol: str, *, daily: bool, http_get: Optional[Callable[[str, dict], dict]] = None) -> pd.DataFrame:
    """Daily bars (2 years) or 1-minute bars (about a week) for NQ / ES / GC, cached for a few seconds."""
    root = price_push.normalize_symbol(symbol)
    if root is None:
        raise FreeDataError("free data covers NQ, ES and GC only")
    key = (root, daily)
    with _lock:
        hit = _cache.get(key)
        if http_get is None and hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1].copy()
    params = {"interval": "1d" if daily else "1m", "range": "2y" if daily else "7d", "includePrePost": "true"}
    df = parse_chart((http_get or _http_get)(URL.format(symbol=SYMBOLS[root]), params))
    if not daily and len(df):
        df = df[df["timestamp"] + pd.Timedelta(minutes=1) <= pd.Timestamp.now(tz="UTC")].reset_index(drop=True)   # finished bars only
    with _lock:
        if http_get is None:
            _cache[key] = (time.monotonic(), df)
    return df.copy()


def load_history(symbols=("NQ", "ES", "GC"), *, http_get=None) -> dict:
    """Fill the desk's warm-up history from the free source. Returns {symbol: {"daily": n, "minute": n} or {"error": text}}."""
    out: dict = {}
    for sym in symbols:
        try:
            d = fetch(sym, daily=True, http_get=http_get)
            m = fetch(sym, daily=False, http_get=http_get)
            out[sym] = {"daily": price_push.add_history(sym, 1440, d), "minute": price_push.add_history(sym, 1, m)}
        except FreeDataError as exc:
            out[sym] = {"error": str(exc)}
    return out


class DelayedFeed:
    """Practice prices behind the two methods the feed loop uses. It has no order methods."""
    name = "Free delayed data (practice only)"
    delayed = True

    def __init__(self, http_get=None):
        self._get = http_get

    def fetch_completed_bars(self, symbol: str, timeframe_minutes: int, count: int) -> pd.DataFrame:
        df = fetch(symbol, daily=int(timeframe_minutes) >= 1440, http_get=self._get)
        return df.tail(int(count)).reset_index(drop=True)
