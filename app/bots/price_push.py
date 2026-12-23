"""Live prices pushed into the app (TradingView alerts or a CSV), for bots that have no broker data connection.

The Signal desk needs 1-minute bars but a firm like Alpha Futures offers no API. A TradingView alert set to "Once Per Bar Close" on a 1-minute
chart posts each finished bar to ``/webhook/tradingview/<token>/bars``; bars are kept in ``data/config/live_bars.sqlite`` and served to the bot
through ``PushFeed``, which looks like a (read-only) broker connection to the feed loop.

NQ / MNQ, ES / MES and GC / MGC trade at the same prices, so each pair is stored once under NQ, ES, GC.

One message may carry one bar (the plain TradingView placeholders) or a list of the last few finished bars (the "T58 Price Feed" script below), so an
alert that got lost is repaired by the next one. Every request that reaches the webhook, accepted or refused, is written to the delivery log: the
pages use it to say WHY nothing is arriving instead of waiting in silence.
"""
from __future__ import annotations

import csv
import io
import math
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Optional

import pandas as pd

from app.data.storage import get_app_base_dir

ROOTS = ("NQ", "ES", "GC")
STALE_SECONDS = 200                 # a 1-minute bar should arrive about every 60 s while the market is open
MAX_DELAY_SECONDS = 20 * 60         # alerts that keep arriving with prices up to this old are delayed exchange data, not a dead feed
KEEP_MINUTE_DAYS = 560              # the longest warm-up a shipped strategy asks for is 500 days
MAX_BODY = 8_192
MAX_BARS_PER_MESSAGE = 60
KEEP_DELIVERIES = 300
CHART = {"NQ": "MNQ1!", "ES": "MES1!", "GC": "MGC1!"}
_LOCK = threading.RLock()
_SYM = re.compile(r"^(MNQ|MES|MGC|NQ|ES|GC)(?=$|[0-9!]|[FGHJKMNQUVXZ]\d)")


# Pasted into TradingView's Pine Editor. Compiles with TradingView's own checker (Pine v5).
PINE_SCRIPT = """//@version=5
// T58 Price Feed: sends every finished 1-minute bar to your T58 app.
// The last few bars are repeated in each message, so a missed alert repairs itself.
indicator("T58 Price Feed", overlay = true, max_bars_back = 100)

int n = input.int(15, "Bars per message", minval = 1, maxval = 30)

if barstate.isconfirmed
    string body = '{"symbol":"' + syminfo.ticker + '","interval":"' + timeframe.period + '","bars":['
    int last = math.min(n - 1, bar_index)
    for k = 0 to last
        int i = last - k
        body += "[" + str.tostring(time[i]) + "," + str.tostring(open[i], format.mintick) + "," + str.tostring(high[i], format.mintick) + "," + str.tostring(low[i], format.mintick) + "," + str.tostring(close[i], format.mintick) + "," + str.tostring(nz(volume[i]), "#") + "]" + (k < last ? "," : "")
    body += "]}"
    alert(body, alert.freq_once_per_bar_close)

plot(close, "T58 close", display = display.data_window)
"""

# The plain alert message, for people who would rather not add a script.
PLAIN_MESSAGE = ('{"symbol":"{{ticker}}","interval":"{{interval}}","time":"{{time}}","open":{{open}},"high":{{high}},'
                 '"low":{{low}},"close":{{close}},"volume":{{volume}}}')


def normalize_symbol(raw: str) -> Optional[str]:
    """"CME_MINI:MNQ1!", "@MES", "GCZ6" ... -> "NQ" / "ES" / "GC" (None when it is none of those)."""
    s = str(raw or "").strip().upper().split(":")[-1].lstrip("@/")
    m = _SYM.match(s)
    if not m:
        return None
    root = m.group(1)
    return root[1:] if root.startswith("M") else root


def _path() -> Path:
    d = get_app_base_dir() / "data" / "config"
    d.mkdir(parents=True, exist_ok=True)
    return d / "live_bars.sqlite"


def _connect() -> sqlite3.Connection:
    cx = sqlite3.connect(str(_path()), timeout=15)
    cx.execute("PRAGMA journal_mode=WAL")
    cx.execute("PRAGMA synchronous=NORMAL")
    cx.executescript(
        "CREATE TABLE IF NOT EXISTS bars(symbol TEXT NOT NULL, tf INTEGER NOT NULL, ts INTEGER NOT NULL, o REAL, h REAL, l REAL, c REAL, v REAL,"
        " PRIMARY KEY(symbol, tf, ts));"
        "CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);"
        "CREATE TABLE IF NOT EXISTS deliveries(id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, kind TEXT NOT NULL, ok INTEGER NOT NULL,"
        " symbol TEXT NOT NULL, tf INTEGER NOT NULL, bar_ts INTEGER, host TEXT NOT NULL, note TEXT NOT NULL);")
    return cx


def token() -> str:
    """The secret in the alert URL (made once, kept until ``new_token``)."""
    with _LOCK:
        cx = _connect()
        try:
            row = cx.execute("SELECT v FROM meta WHERE k='token'").fetchone()
            if row:
                return row[0]
            t = secrets.token_urlsafe(24)
            with cx:
                cx.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('token', ?)", (t,))
            return t
        finally:
            cx.close()


def new_token() -> str:
    with _LOCK:
        cx = _connect()
        try:
            with cx:
                cx.execute("DELETE FROM meta WHERE k='token'")
        finally:
            cx.close()
    return token()


def _ts(value) -> int:
    """Bar-open time as unix seconds from ISO text, seconds or milliseconds."""
    s = str(value).strip()
    if re.fullmatch(r"\d+(\.\d+)?", s):
        n = float(s)
        return int(n / 1000.0 if n > 1e11 else n)
    t = pd.Timestamp(s)
    t = t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
    return int(t.timestamp())


def _row(sym: str, tf: int, ts: int, o, h, l, c, v=0.0) -> tuple:
    o, h, l, c = (float(x) for x in (o, h, l, c))
    v = float(v or 0.0)
    if not all(math.isfinite(x) and x > 0 for x in (o, h, l, c)) or h < max(o, c, l) - 1e-9 or l > min(o, c, h) + 1e-9:
        raise ValueError("bar prices are not a valid open/high/low/close")
    return (sym, tf, ts, o, h, l, c, v if math.isfinite(v) else 0.0)


def _insert(rows: list) -> None:
    with _LOCK:
        cx = _connect()
        try:
            with cx:
                cx.executemany("INSERT OR REPLACE INTO bars(symbol, tf, ts, o, h, l, c, v) VALUES(?,?,?,?,?,?,?,?)", rows)
                cx.execute("DELETE FROM bars WHERE tf=1 AND ts < ?", (int(time.time()) - KEEP_MINUTE_DAYS * 86400,))
        finally:
            cx.close()


def _bar_fields(item) -> dict:
    """One entry of a multi-bar message: [time, open, high, low, close, volume] or the same by name."""
    if isinstance(item, (list, tuple)):
        if len(item) < 5:
            raise ValueError("each bar needs time, open, high, low and close")
        return dict(zip(("time", "open", "high", "low", "close", "volume"), item))
    if isinstance(item, dict):
        return item
    raise ValueError("each bar needs time, open, high, low and close")


def _add_daily_feed(feed: str, body: dict) -> dict:
    """A daily close for an entry filter (USI:TICK, CBOE:VIX, CBOE:VIX3M), from an alert on that symbol's DAILY chart, once per bar close."""
    from app.bots import entry_filters
    if str(body.get("interval", "")).upper() not in ("D", "1D"):
        raise ValueError(f"set the {feed} alert on its daily chart, firing once per bar close")
    try:
        ts, value = _ts(body["time"]), float(body["close"])
    except (KeyError, TypeError) as exc:
        raise ValueError(f"missing field {exc}") from None
    limit = 5000.0 if feed == "TICK" else 500.0
    if not math.isfinite(value) or abs(value) > limit or (feed != "TICK" and value <= 0):
        raise ValueError(f"{feed} close {value} is not a plausible value")
    if ts > time.time() + 300:
        raise ValueError("the bar time is in the future (check this computer's clock)")
    entry_filters.record_daily(feed, pd.Timestamp(ts, unit="s", tz="UTC").tz_convert("America/New_York").strftime("%Y-%m-%d"), value)
    return {"symbol": feed, "tf": 1440, "ts": ts, "count": 1}


def add_alert(body: dict) -> dict:
    """A TradingView alert: {"symbol", "interval", "time", "open", "high", "low", "close", "volume"}, or {"symbol", "interval", "bars": [...]} with
    the last few finished bars, oldest first. Returns {"symbol", "tf", "ts" (newest bar), "count"}. Raises ValueError."""
    daily = str(body.get("symbol") or "").strip().upper().split(":")[-1]
    if daily in ("TICK", "VIX", "VIX3M"):
        return _add_daily_feed(daily, body)
    sym = normalize_symbol(body.get("symbol"))
    if sym is None:
        raise ValueError("symbol must be NQ/MNQ, ES/MES or GC/MGC (or TICK, VIX, VIX3M on a daily chart)")
    interval = str(body.get("interval", "1")).upper()
    tf = {"1": 1, "1M": 1, "D": 1440, "1D": 1440}.get(interval)
    if tf is None:
        raise ValueError("set the alert on a 1-minute chart (or a daily chart for history)")
    items = body["bars"] if "bars" in body else [body]
    if not isinstance(items, list) or not items:
        raise ValueError("the message has no bars")
    rows = []
    bad = None
    for item in items[-MAX_BARS_PER_MESSAGE:]:
        try:
            f = _bar_fields(item)
            ts = _ts(f["time"])
            row = _row(sym, tf, ts, f["open"], f["high"], f["low"], f["close"], f.get("volume", 0))
        except (KeyError, TypeError) as exc:
            bad = ValueError(f"missing field {exc}")
            continue
        except ValueError as exc:
            bad = exc
            continue
        if ts > time.time() + 300:
            bad = ValueError("the bar time is in the future (check this computer's clock)")
            continue
        rows.append(row)
    if not rows:
        raise bad or ValueError("no readable bar in the message")
    _insert(rows)
    return {"symbol": sym, "tf": tf, "ts": max(r[2] for r in rows), "count": len(rows)}


# ------------------------------------------------------------------------------------------------------------------- delivery log
def record_delivery(ok: bool, *, symbol: str = "", tf: int = 1, bar_ts: Optional[int] = None, host: str = "", note: str = "",
                    kind: str = "alert", at: Optional[float] = None) -> None:
    """One request that reached the webhook. ``kind``: "alert" (TradingView) or "test" (the page's own link test). Never raises."""
    try:
        with _LOCK:
            cx = _connect()
            try:
                with cx:
                    cur = cx.execute("INSERT INTO deliveries(at, kind, ok, symbol, tf, bar_ts, host, note) VALUES(?,?,?,?,?,?,?,?)",
                                     (time.time() if at is None else float(at), kind, int(bool(ok)), symbol, int(tf), bar_ts,
                                      str(host or "")[:120], str(note or "")[:300]))
                    cx.execute("DELETE FROM deliveries WHERE id <= ?", ((cur.lastrowid or 0) - KEEP_DELIVERIES,))
            finally:
                cx.close()
    except sqlite3.Error:
        pass


def _delivery(row) -> Optional[dict]:
    if row is None:
        return None
    return dict(zip(("at", "kind", "ok", "symbol", "tf", "bar_ts", "host", "note"), row))


_COLS = "at, kind, ok, symbol, tf, bar_ts, host, note"


def recent_deliveries(limit: int = 8) -> list:
    cx = _connect()
    try:
        rows = cx.execute(f"SELECT {_COLS} FROM deliveries ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
    finally:
        cx.close()
    return [_delivery(r) for r in rows]


def last_delivery(*, ok: bool, kind: str = "alert", symbol: Optional[str] = None) -> Optional[dict]:
    where, args = "ok=? AND kind=?", [int(ok), kind]
    if symbol:
        where, args = where + " AND symbol=? AND tf=1", args + [symbol]
    cx = _connect()
    try:
        row = cx.execute(f"SELECT {_COLS} FROM deliveries WHERE {where} ORDER BY id DESC LIMIT 1", args).fetchone()
    finally:
        cx.close()
    return _delivery(row)


def symbol_health(symbol: str, *, now: Optional[float] = None) -> dict:
    """What TradingView itself has sent for one instrument (loaded history does not count).

    state: "none" (nothing yet), "live", "delayed" (arriving, but the prices are old: delayed exchange data) or "stopped" (was arriving, is not now).
    """
    now = time.time() if now is None else now
    got = last_delivery(ok=True, symbol=symbol)
    if got is None:
        return {"symbol": symbol, "state": "none", "ago": None, "lag": None, "host": ""}
    ago = max(int(now - got["at"]), 0)
    lag = max(int(got["at"] - got["bar_ts"] - 60), 0) if got["bar_ts"] is not None else 0
    state = "stopped" if ago > STALE_SECONDS else ("delayed" if lag > STALE_SECONDS else "live")
    return {"symbol": symbol, "state": state, "ago": ago, "lag": lag, "host": got["host"]}


def feed_delay(symbol: str, *, now: Optional[float] = None) -> int:
    """Seconds the prices run behind when alerts ARE arriving but carry old bars (TradingView without real-time exchange data: CME is 10 minutes).
    0 when the feed is on time, has stopped, or is too far behind to use."""
    sym = normalize_symbol(symbol)
    if sym is None:
        return 0
    h = symbol_health(sym, now=now)
    return int(h["lag"]) if h["state"] == "delayed" and h["lag"] <= MAX_DELAY_SECONDS else 0


def import_csv_text(symbol: str, text: str) -> dict:
    """A chart export (columns time/open/high/low/close[/volume]): 1-minute or daily, detected from the spacing."""
    sym = normalize_symbol(symbol)
    if sym is None:
        raise ValueError("symbol must be NQ, ES or GC")
    rd = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    cols = {str(c).strip().lower(): c for c in (rd.fieldnames or [])}
    tkey = next((cols[k] for k in ("time", "timestamp", "datetime", "date") if k in cols), None)
    if tkey is None or any(k not in cols for k in ("open", "high", "low", "close")):
        raise ValueError("the file needs columns: time, open, high, low, close")
    raw = []
    for r in rd:
        try:
            raw.append((_ts(r[tkey]), r[cols["open"]], r[cols["high"]], r[cols["low"]], r[cols["close"]],
                        r.get(cols.get("volume", ""), 0) or 0))
        except (ValueError, TypeError):
            continue
    if len(raw) < 2:
        raise ValueError("no readable rows in that file")
    raw.sort()
    gaps = sorted(b[0] - a[0] for a, b in zip(raw, raw[1:]) if b[0] > a[0])
    step = gaps[len(gaps) // 2] if gaps else 60
    if step <= 90:
        tf = 1
    elif step >= 20 * 3600 and step <= 4 * 86400:
        tf = 1440
    else:
        raise ValueError("export 1-minute or daily bars (this file is neither)")
    rows = []
    for x in raw:
        try:
            rows.append(_row(sym, tf, *x))
        except ValueError:
            continue
    _insert(rows)
    return {"symbol": sym, "tf": tf, "rows": len(rows)}


def add_history(symbol: str, tf: int, df: pd.DataFrame) -> int:
    """Add warm-up bars from another source. A bar already stored (a real TradingView bar or your own upload) is kept as it is."""
    sym = normalize_symbol(symbol)
    if sym is None or tf not in (1, 60, 1440) or df is None or not len(df):
        return 0
    rows = []
    for r in df.itertuples():
        try:
            rows.append(_row(sym, tf, int(pd.Timestamp(r.timestamp).timestamp()), r.open, r.high, r.low, r.close, r.volume))
        except ValueError:
            continue
    with _LOCK:
        cx = _connect()
        try:
            before = cx.total_changes
            with cx:
                cx.executemany("INSERT OR IGNORE INTO bars(symbol, tf, ts, o, h, l, c, v) VALUES(?,?,?,?,?,?,?,?)", rows)
            return cx.total_changes - before
        finally:
            cx.close()


def last_price(symbol: str) -> Optional[tuple]:
    """(close, age in seconds) of the newest stored 1-minute bar, or None."""
    sym = normalize_symbol(symbol)
    if sym is None:
        return None
    cx = _connect()
    try:
        row = cx.execute("SELECT ts, c FROM bars WHERE symbol=? AND tf=1 ORDER BY ts DESC LIMIT 1", (sym,)).fetchone()
    finally:
        cx.close()
    return None if row is None else (float(row[1]), max(int(time.time() - row[0] - 60), 0))


def _frame(sym: str, tf: int, count: int) -> pd.DataFrame:
    cx = _connect()
    try:
        rows = cx.execute("SELECT ts, o, h, l, c, v FROM bars WHERE symbol=? AND tf=? ORDER BY ts DESC LIMIT ?", (sym, tf, int(count))).fetchall()
    finally:
        cx.close()
    rows.reverse()
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
    df.insert(0, "timestamp", pd.to_datetime(df.pop("ts"), unit="s", utc=True))
    return df


def market_open(now_utc: Optional[pd.Timestamp] = None) -> bool:
    """CME index / metals Globex hours, New York time: closed 17:00-18:00 daily and from Friday 17:00 to Sunday 18:00. Holidays are not modelled."""
    now = pd.Timestamp.now(tz="UTC") if now_utc is None else pd.Timestamp(now_utc)
    et = now.tz_convert("America/New_York")
    mod, dow = et.hour * 60 + et.minute, et.weekday()
    if dow == 5 or (dow == 4 and mod >= 17 * 60) or (dow == 6 and mod < 18 * 60):
        return False
    return not (17 * 60 <= mod < 18 * 60 + 3)


def status() -> dict:
    """Per instrument: age of the newest 1-minute bar and how many days of history are stored."""
    out = {}
    cx = _connect()
    try:
        for sym in ROOTS:
            lo, hi, n = cx.execute("SELECT MIN(ts), MAX(ts), COUNT(*) FROM bars WHERE symbol=? AND tf=1", (sym,)).fetchone()
            d = cx.execute("SELECT COUNT(*) FROM bars WHERE symbol=? AND tf=1440", (sym,)).fetchone()[0]
            out[sym] = {"bars": int(n or 0), "daily_bars": int(d or 0), "age_seconds": None if hi is None else int(time.time() - hi - 60),
                        "days": 0 if lo is None else round((hi - lo) / 86400.0, 1)}
    finally:
        cx.close()
    return out


class PushFeed:
    """The pushed bars behind the two methods the feed loop uses. It cannot place orders: it has no order methods at all."""
    name = "TradingView alerts"

    local_bars = True

    def __init__(self) -> None:
        self._delays: dict = {}                          # symbol -> seconds behind, measured at the last poll

    def delay_seconds(self) -> int:
        """How far behind the newest prices are (0 = on time). The desk marks its tickets DELAYED with this."""
        return max(self._delays.values(), default=0)

    def fetch_completed_bars(self, symbol: str, timeframe_minutes: int, count: int) -> pd.DataFrame:
        sym = normalize_symbol(symbol)
        if sym is None:
            return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])
        if int(timeframe_minutes) >= 1440:
            return _frame(sym, 1440, count)
        if int(timeframe_minutes) == 60:                 # warm-up only: loaded history, never expected to be fresh
            return _frame(sym, 60, count)
        df = _frame(sym, 1, count)
        if len(df) and market_open():
            age = time.time() - df["timestamp"].iloc[-1].timestamp() - 60
            late = feed_delay(sym) if age > STALE_SECONDS else 0
            self._delays[sym] = late
            if age > STALE_SECONDS and not late:
                raise RuntimeError(f"no new {sym} bar for {age:.0f}s: check the TradingView alert")
        return df
