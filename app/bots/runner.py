"""BotRunner: starts, pauses and stops bots on background threads and persists every step.

Two run modes, one engine (``app.bots.engine.BotEngine``):

  simulation  A fast, honest replay of the bundled 1-minute history: the bot trades the most recent N months of real NQ bars as if they were
              arriving live (signals, fills, costs, risk governor, account rules all identical to a live run). Trades are booked into the
              T58 demo account when the bot is attached to it. This is what the shipped bots do out of the box: no data feed or broker needed.
  feed        Real-time: poll the connected broker account for completed 1-minute bars and trade them (paper / demo / live account).

Threads are daemons; ``stop`` sets an event the loop checks every chunk. State is saved after every chunk, so a restart resumes from the last
bar. Live (broker) runs additionally refuse to start unless the caller passes ``live_ok=True`` (the web layer ties that to the existing
Deploy Live access guard).
"""
from __future__ import annotations

import threading
import time
import traceback
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from app.bots import gate27 as g27
from app.bots import store
from app.bots.arbiter import Arbiter, account_key
from app.bots.reconcile import reconcile
from app.bots.engine import BotEngine, rules_for_account
from app.bots.models import BotConfig, BotRuntime, now_iso
from app.bots.signals import PrecomputedSignals, RollingSignals, load_strategy, strategy_timeframe_minutes
from app.bots.venues import BrokerVenue, venue_for

ROOT = Path(__file__).resolve().parents[2]
DATA_FILES = {"NQ": "data/raw/NQ1!/futures_NQ.F_1m.parquet", "ES": "data/raw/ES1!/futures_ES.F_1m.parquet", "GC": "data/raw/GC1!/futures_GC.F_1m.parquet"}
SIM_SPEEDS = {"instant": 0.0, "fast": 0.12, "watch": 0.6}
_DATA_CACHE: dict = {}
_SPAN_CACHE: dict = {}     # symbol -> ((mtime_ns, size), (first bar, last bar)): the span of a data file without loading it
_LOCK = threading.RLock()
_THREADS: dict = {}
_STOPS: dict = {}


def _history_path(symbol: str) -> Optional[Path]:
    rel = DATA_FILES.get(symbol)
    return (ROOT / rel) if rel else None


def load_history(symbol: str) -> pd.DataFrame:
    """The full 1-minute history of ``symbol`` (cached). A simulation does not keep it: ``_build_sim_sources`` slices what the run needs and calls
    ``release_history`` so the six-year frames (about 160 MB each) are not held for the life of the app."""
    with _LOCK:
        if symbol in _DATA_CACHE:
            return _DATA_CACHE[symbol]
        path = _history_path(symbol)
        if path is None or not path.exists():
            raise FileNotFoundError(f"no 1-minute history bundled for {symbol}")
        from app.data.importer import import_csv
        res = import_csv(str(path))
        if res.dataframe is None:      # e.g. pyarrow is not installed, or the file is damaged: say so instead of failing on None
            why = "; ".join(str(i) for i in (getattr(res, "issues", None) or [])[:2]) or "unreadable file"
            raise RuntimeError(f"could not load the {symbol} 1-minute history ({DATA_FILES.get(symbol)}): {why}")
        df = res.dataframe.reset_index(drop=True)
        # Bars carry four bookkeeping columns the bots never read (contract-roll offset / flag, exchange clock, trading day): a third of the frame.
        # Verified: all three shipped bots trade identically with and without them.
        df = df.drop(columns=[c for c in ("adj_offset", "roll_bar", "exchange_time", "trading_day") if c in df.columns])
        ts = pd.to_datetime(df["timestamp"])
        if ts.dt.tz is None:
            df["timestamp"] = ts.dt.tz_localize("UTC")
        _DATA_CACHE[symbol] = df
        return df


_CACHE_VERSION = 1


def _file_sig(path: Path) -> Optional[list]:
    try:
        st = path.stat()
        return [st.st_mtime_ns, st.st_size]
    except OSError:
        return None


def _slim_cache_path(symbol: str) -> Path:
    from app.data.storage import get_app_base_dir
    d = get_app_base_dir() / "data" / "cache"
    return d / f"bots_{symbol}_1m_v{_CACHE_VERSION}.parquet"


def load_history_range(symbol: str, lo: Optional[pd.Timestamp] = None) -> pd.DataFrame:
    """The bundled 1-minute history of ``symbol`` from ``lo`` on (all of it when ``lo`` is None), NOT kept in the in-process cache.

    The data importer applies the continuous-contract roll adjustment and, while it does, briefly needs about 850 MB for one instrument. That
    adjusted result is written once to a slim parquet file (six columns, keyed to the source file's size and date), and every later run reads only the
    rows it needs straight from it: a 12-month replay reads about 14% of the file and never repeats the importer's memory spike."""
    src = _history_path(symbol)
    if src is None or not src.exists():
        raise FileNotFoundError(f"no 1-minute history bundled for {symbol}")
    if symbol in _DATA_CACHE:                                     # already loaded in full by someone else: slice that, nothing new to build
        df = _DATA_CACHE[symbol]
        return df if lo is None else _slice_time(df, lo, df["timestamp"].iloc[-1])
    cp = _slim_cache_path(symbol)
    meta = cp.with_suffix(".json")
    sig = _file_sig(src)
    try:
        import json
        import pyarrow.parquet as pq
        valid = sig is not None and cp.exists() and meta.exists() and json.loads(meta.read_text("utf-8")).get("sig") == sig
        if not valid:
            full = load_history(symbol)                           # the importer, once
            try:
                cp.parent.mkdir(parents=True, exist_ok=True)
                tmp = cp.with_suffix(".tmp")
                full.to_parquet(tmp, index=False, row_group_size=100_000)
                tmp.replace(cp)
                meta.write_text(json.dumps({"sig": sig, "rows": int(len(full))}), "utf-8")
            except Exception:  # noqa: BLE001 -- a read-only folder: use the in-memory frame this once
                out = full if lo is None else _slice_time(full, lo, full["timestamp"].iloc[-1])
                release_history(symbol)
                return out
            out = full if lo is None else _slice_time(full, lo, full["timestamp"].iloc[-1])
            release_history(symbol)
            return out
        filters = None if lo is None else [("timestamp", ">=", _utc(lo).to_pydatetime())]
        df = pq.read_table(str(cp), filters=filters).to_pandas().reset_index(drop=True)
        return df
    except Exception:  # noqa: BLE001 -- anything odd about the cache file: the plain loader still works
        out = load_history(symbol)
        out = out if lo is None else _slice_time(out, lo, out["timestamp"].iloc[-1])
        release_history(symbol)
        return out


def release_history(symbol: Optional[str] = None) -> int:
    """Drop the cached full histories (one symbol, or all). They reload from disk in about two seconds when a run needs them again.
    Returns how many frames were dropped. Safe to call at any time: a run that already sliced its bars keeps its own copies."""
    with _LOCK:
        names = [symbol] if symbol else list(_DATA_CACHE)
        n = 0
        for k in names:
            if _DATA_CACHE.pop(k, None) is not None:
                n += 1
    if n:
        try:
            from app.orchestration.memory_hygiene import release_memory
            release_memory("bot history released")
        except Exception:  # noqa: BLE001
            pass
    return n


def _utc(ts) -> pd.Timestamp:
    ts = pd.Timestamp(ts)
    return ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")


def _parquet_span(path: Path) -> Optional[tuple]:
    """(first, last) bar time of a parquet file by reading ONLY its time column (about 50 ms and a few MB, instead of decoding six years of bars)."""
    if path.suffix.lower() != ".parquet":
        return None
    try:
        import pyarrow.compute as pc
        import pyarrow.parquet as pq
        pf = pq.ParquetFile(str(path))
        names = pf.schema_arrow.names
        col = next((c for c in ("timestamp", "ts", "time", "datetime", "date") if c in names), None)
        if col is None:
            return None
        mm = pc.min_max(pf.read(columns=[col]).column(0)).as_py()
        if not mm or mm.get("min") is None or mm.get("max") is None:
            return None
        return _utc(mm["min"]), _utc(mm["max"])
    except Exception:  # noqa: BLE001 -- any trouble reading the footer: fall back to loading the frame
        return None


def history_span(symbol: str = "NQ") -> tuple[pd.Timestamp, pd.Timestamp]:
    """First and last bar of the bundled history. Cheap: it never loads the frame when the parquet footer can answer, and the answer is cached
    until the file changes."""
    path = _history_path(symbol)
    if path is not None and path.exists():
        try:
            st = path.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            sig = None
        with _LOCK:
            hit = _SPAN_CACHE.get(symbol)
            if hit is not None and sig is not None and hit[0] == sig:
                return hit[1]
        if sig is not None and symbol not in _DATA_CACHE:
            span = _parquet_span(path)
            if span is not None:
                with _LOCK:
                    _SPAN_CACHE[symbol] = (sig, span)
                return span
    df = load_history(symbol)
    return pd.Timestamp(df["timestamp"].iloc[0]), pd.Timestamp(df["timestamp"].iloc[-1])


def history_overview() -> dict:
    """Where each bundled instrument's data starts and ends, and how many days behind today that is (the page shows it: no replay can pass it)."""
    out = {}
    now = pd.Timestamp.now(tz="UTC")
    for sym in DATA_FILES:
        try:
            lo, hi = history_span(sym)
            out[sym] = {"from": str(lo.date()), "to": str(hi.date()), "days_behind": max(0, int((now - hi).days))}
        except Exception as exc:  # noqa: BLE001
            out[sym] = {"error": str(exc)}
    return out


def bot_symbols(cfg: BotConfig) -> list:
    """Every instrument the bot's legs use, first-use order."""
    out: list = []
    for lg in cfg.legs:
        if lg.symbol not in out:
            out.append(lg.symbol)
    return out


def bot_span(cfg: BotConfig) -> tuple[pd.Timestamp, pd.Timestamp]:
    """The stretch of history every one of the bot's instruments has."""
    spans = [history_span(s) for s in bot_symbols(cfg)]
    return max(a for a, _ in spans), min(b for _, b in spans)


def _flush_journal(cfg: BotConfig, rt: BotRuntime, trades: list) -> None:
    """Copy the trades booked since the last flush into the Trading Journal's trade log (every bot, on every account).
    Runs at every persist point, so a fill or a close reaches the journal as it happens on a live feed and in chunks in a replay."""
    pending = int(rt.trades_total) - int(rt.journal_cursor)
    if pending <= 0 or not trades:
        return
    try:
        from app.journal.capture import capture_bot_trades
        capture_bot_trades(cfg.to_dict(), trades[-pending:], mode=rt.mode or "simulation")
        rt.journal_cursor = int(rt.trades_total)
    except Exception:  # noqa: BLE001 -- the journal must never stop a bot; the next persist (or the journal's own sync) retries
        pass


_SAVED: dict = {}      # bot id -> trades_total at the last save (how many trades the database already holds)


def _persist(bot_id: str, cfg: BotConfig, rt: BotRuntime, trades: list, events: list) -> None:
    _flush_journal(cfg, rt, trades)
    total = int(rt.trades_total)
    new = total - _SAVED.get(bot_id, total)            # first save of a run: the database already holds what was loaded
    store.save_progress(bot_id, rt.to_dict(), trades, events, new_trades=max(0, new))
    _SAVED[bot_id] = total


def is_running(bot_id: str) -> bool:
    t = _THREADS.get(bot_id)
    return bool(t and t.is_alive())


# --------------------------------------------------------------------------------------------------------------------- simulation
def _slice_time(df: pd.DataFrame, lo: pd.Timestamp, hi: pd.Timestamp) -> pd.DataFrame:
    """Rows with lo <= timestamp <= hi of a time-sorted frame (a contiguous slice found by binary search, not a boolean mask over every row)."""
    ts = pd.DatetimeIndex(df["timestamp"])
    i0, i1 = int(ts.searchsorted(lo, side="left")), int(ts.searchsorted(hi, side="right"))
    return df.iloc[i0:i1].reset_index(drop=True)


def _build_sim_sources(cfg: BotConfig, start: pd.Timestamp, end: pd.Timestamp, events: list) -> tuple[dict, dict]:
    """(sources by leg label, {symbol: 1-minute bars inside [start, end]}) for every instrument the bot trades.

    One instrument at a time: its six-year history is loaded, the legs' signals and the replay bars are cut from it, and the full frame is released
    before the next instrument loads, so the peak is one history instead of three."""
    sources, bars = {}, {}
    g27_closes: dict = {}
    by_sym: dict = {}
    for lg in cfg.legs:
        by_sym.setdefault(lg.symbol, []).append(lg)
    for sym, legs in by_sym.items():
        needs_all = any(lg.kind == "gate27" for lg in legs)         # Gate 27's 150-session trend gate reads the whole history up to the replay end
        lo_needed = None if needs_all else start - pd.Timedelta(days=max(int(lg.lookback_days) for lg in legs))
        try:
            df = load_history_range(sym, lo_needed)
        except FileNotFoundError:
            for lg in legs:
                events.append({"t": now_iso(), "kind": "warn", "text": f"{lg.label}: no history bundled for {lg.symbol}; leg skipped."})
            continue
        try:
            got_leg = False
            for lg in legs:
                if lg.kind == "gate27":
                    g27_closes[sym] = g27.session_closes(_slice_time(df, df["timestamp"].iloc[0], end))
                    got_leg = True
                    continue
                seg = _slice_time(df, start - pd.Timedelta(days=int(lg.lookback_days)), end)
                try:
                    strat = load_strategy(lg.strategy)
                except FileNotFoundError as exc:      # a strategy file was renamed or deleted: run the bot on the rest instead of halting it
                    events.append({"t": now_iso(), "kind": "warn", "text": f"{lg.label}: strategy file not found ({exc}); leg skipped."})
                    continue
                tf = strategy_timeframe_minutes(strat)
                sources[lg.label] = PrecomputedSignals(strat, seg, tf, keep_from=start)
                del seg
                got_leg = True
            if got_leg:
                bars[sym] = _slice_time(df, start, end)
        finally:
            del df
    if g27_closes:
        shared = g27.Gate27Source(g27_closes, g27.config_from_params(next((lg.params for lg in cfg.legs if lg.kind == "gate27" and lg.params), None)))
        for lg in cfg.legs:
            if lg.kind == "gate27" and lg.symbol in g27_closes:
                sources[lg.label] = shared
    if not sources:
        raise ValueError("None of this bot's strategies could be loaded. Open Settings and pick strategies that exist in the library.")
    return sources, bars


def _merged_bars(bars: dict):
    """Yield (timestamp, {symbol: (o, h, l, c)}) over the union of the instruments' minutes, in time order."""
    syms = list(bars)
    if len(syms) == 1:
        sym = syms[0]
        b = bars[sym]
        ts = pd.DatetimeIndex(b["timestamp"])
        o, h, l, c = (b[k].to_numpy(float) for k in ("open", "high", "low", "close"))
        for k in range(len(b)):
            yield ts[k], {sym: (o[k], h[k], l[k], c[k])}
        return
    def _ns(col) -> np.ndarray:                                   # epoch nanoseconds whatever unit pandas stored the timestamps in
        ix = pd.DatetimeIndex(col)
        ix = ix.tz_localize("UTC") if ix.tz is None else ix.tz_convert("UTC")
        return ix.as_unit("ns").asi8
    ns = {s: _ns(bars[s]["timestamp"]) for s in syms}
    allts = np.unique(np.concatenate(list(ns.values())))
    pos = {s: np.searchsorted(ns[s], allts) for s in syms}
    arr = {s: tuple(bars[s][k].to_numpy(float) for k in ("open", "high", "low", "close")) for s in syms}
    for k, tns in enumerate(allts):
        d = {}
        for s in syms:
            j = pos[s][k]
            if j < len(ns[s]) and ns[s][j] == tns:
                d[s] = (arr[s][0][j], arr[s][1][j], arr[s][2][j], arr[s][3][j])
        yield pd.Timestamp(int(tns), tz="UTC"), d


def _demo_sims_running(exclude: str) -> list:
    """Names of other bots replaying on the shared T58 demo account right now."""
    out = []
    for bid, th in list(_THREADS.items()):
        if bid == exclude or not th.is_alive():
            continue
        rec = store.get_bot(bid)
        if rec and (rec["config"].get("account") or {}).get("venue") == "demo" and (rec["runtime"] or {}).get("mode") == "simulation":
            out.append(rec["config"].get("name", bid))
    return out


def replay_state(cfg: BotConfig, rt: BotRuntime) -> dict:
    """Where this bot's replay stands against the bundled data: {data_end, at_end, cursor}. ``at_end`` = nothing is left to replay."""
    try:
        _lo, hi = bot_span(cfg)
    except Exception:  # noqa: BLE001
        return {"data_end": "", "at_end": False, "cursor": rt.replay_cursor}
    at_end = bool(rt.replay_cursor) and _utc(rt.replay_cursor) + pd.Timedelta(minutes=1) >= hi
    return {"data_end": str(hi.date()), "at_end": at_end, "cursor": rt.replay_cursor}


def start_simulation(bot_id: str, *, months: float = 3.0, speed: str = "fast", from_date: Optional[str] = None, fresh: bool = False) -> dict:
    """Begin (or resume) a simulation. Returns {'ok': bool, 'message': str}.

    ``fresh=True`` clears the bot's finished run first (the "Replay again" button): a replay that reached the end of the bundled data otherwise
    stays at the end however many months are picked afterwards."""
    with _LOCK:
        if is_running(bot_id):
            return {"ok": False, "message": "This bot is already running."}
        rec = store.get_bot(bot_id)
        if rec is None:
            return {"ok": False, "message": "Unknown bot."}
        if fresh:
            rec = store.reset_bot(bot_id) or rec
            _SAVED.pop(bot_id, None)
        cfg = BotConfig.from_dict(rec["config"])
        rt = BotRuntime.from_dict(rec["runtime"])
        if rt.status in ("halted", "complete"):
            return {"ok": False, "message": "This run has finished. Reset the bot to start a fresh run."}
        if not cfg.legs:
            return {"ok": False, "message": "Add at least one strategy to this bot."}
        if cfg.account.venue == "broker":
            return {"ok": False, "message": "Simulation runs on the T58 demo account or the bot sandbox; use Start live for a broker account."}
        demo_acct = None
        if cfg.account.venue == "demo":
            from app.demo_account import account as demo
            demo_acct = demo.load()
            if demo_acct.status != "active":
                return {"ok": False, "message": f"The T58 demo account is {demo_acct.status}. Start a new attempt on the demo account first."}
            others = _demo_sims_running(bot_id)
            if others:
                return {"ok": False, "message": f"{', '.join(others)} is replaying on the T58 demo account right now. Two replays at different dates cannot share one account: "
                                                f"stop it first, or point this bot at its own sandbox account in Settings."}
        lo, hi = bot_span(cfg)
        if rt.replay_cursor:
            start = max(pd.Timestamp(rt.replay_cursor) + pd.Timedelta(minutes=1), lo)
        elif from_date:
            start = max(pd.Timestamp(from_date, tz="UTC"), lo)
        else:
            start = max(hi - pd.Timedelta(days=int(30.4 * months)), lo)
        if start >= hi:
            return {"ok": False, "message": f"This bot has replayed all the bundled data (it ends {hi.date()}). Press Replay again to run it from the start of the window you pick."}
        if demo_acct is not None and demo_acct.day:
            # The demo account is ONE timeline: it can only move forward. A replay that starts before the account's last trading day would book
            # trades out of order (the account's trailing floor, daily limits and equity curve would mix two different periods).
            from app.bots.engine import ET, session_day
            first_day = session_day(start.tz_convert(ET))
            if first_day < str(demo_acct.day):
                if rt.replay_cursor:
                    return {"ok": False, "message": f"The shared T58 demo account has moved on to {demo_acct.day}, past where this bot stopped ({first_day}) "
                                                    f"because another bot replayed further. Press Replay again to run this bot on a fresh evaluation attempt."}
                from app.demo_account import account as demo
                a2 = demo.reset()
                rec["events"].append({"t": now_iso(), "kind": "info", "text": f"The T58 demo account was restarted (attempt {a2.attempt}): this replay starts on {first_day}, "
                                                                              f"before the account's last trading day ({demo_acct.day}), and an account only moves forward in time."})
        rt.status, rt.mode, rt.started_at, rt.message = "running", "simulation", now_iso(), "Simulation running."
        stop = threading.Event()
        _STOPS[bot_id] = stop
        _SAVED.pop(bot_id, None)
        _persist(bot_id, cfg, rt, rec["trades"], rec["events"])
        th = threading.Thread(target=_sim_loop, args=(bot_id, start, hi, SIM_SPEEDS.get(speed, 0.12), stop), daemon=True, name=f"t58-bot-{bot_id}")
        _THREADS[bot_id] = th
        th.start()
    return {"ok": True, "message": "Simulation started."}


def _sim_loop(bot_id: str, start: pd.Timestamp, end: pd.Timestamp, pause: float, stop: threading.Event) -> None:
    rec = store.get_bot(bot_id)
    cfg, rt = BotConfig.from_dict(rec["config"]), BotRuntime.from_dict(rec["runtime"])
    trades, events = rec["trades"], rec["events"]
    eng = None
    try:
        sources, bars = _build_sim_sources(cfg, start, end, events)
        venue = venue_for(cfg.account)
        rules, mx, mm = rules_for_account(cfg.account, objective=cfg.objective)
        eng = BotEngine(cfg, rt, trades, events, venue, sources, rules=rules, max_minis=mx, max_micros=mm)
        eng.lazy_state = True               # the state is written at each save below, not on every one of the ~350,000 bars
        chunk, i, last_save = 1380, 0, time.monotonic()
        for ts, dbars in _merged_bars(bars):
            if stop.is_set() or rt.status != "running":
                break
            eng.on_bars(ts, dbars)
            rt.replay_cursor = ts.isoformat()
            i += 1
            if i % chunk == 0:
                now = time.monotonic()
                if pause or now - last_save >= 0.5:      # an instant replay saves twice a second, a watched one every chunk
                    eng.flush_state()
                    _persist(bot_id, cfg, rt, trades, events)
                    last_save = now
                if pause:
                    time.sleep(pause)
        if rt.status == "running":
            if stop.is_set():
                rt.status, rt.message = "stopped", "Stopped. Press Start to continue from here."
            else:
                rt.status, rt.message = "stopped", (f"Replay reached the end of the bundled data ({pd.Timestamp(end).date()}). "
                                                    f"Press Replay again to run it once more, or connect a live feed to continue in real time.")
        if eng.open_positions() and rt.status != "running":
            eng.close_all("bot stopped: flattened")
        eng.flush_state()
        rt.stopped_at = now_iso()
    except Exception as e:  # noqa: BLE001
        rt.status, rt.halted_reason, rt.message = "halted", f"{type(e).__name__}: {e}", f"Halted: {e}"
        events.append({"t": now_iso(), "kind": "error", "text": traceback.format_exc(limit=3)})
    finally:
        try:
            if eng is not None:
                eng.flush_state()
        except Exception:  # noqa: BLE001
            pass
        _persist(bot_id, cfg, rt, trades, events)
        eng = None
        try:
            from app.orchestration.memory_hygiene import release_memory
            release_memory("bot replay finished")       # hand the replay's arrays back to the operating system instead of keeping them as the app's idle size
        except Exception:  # noqa: BLE001
            pass


# ------------------------------------------------------------------------------------------------------------------------- feed
def start_feed(bot_id: str, adapter, *, live_ok: bool, poll_seconds: float = 15.0, armed: bool = False, resume_info: Optional[dict] = None) -> dict:
    """Real-time loop on a connected broker adapter. ``adapter`` must already be connected.

    ``resume_info`` (account id etc.) is stored on the runtime so that a restart of the app picks the run up again by itself (see ``resume_bots``).
    A deliberate Stop clears it, a crash or a redeploy does not."""
    with _LOCK:
        if is_running(bot_id):
            return {"ok": False, "message": "This bot is already running."}
        rec = store.get_bot(bot_id)
        if rec is None:
            return {"ok": False, "message": "Unknown bot."}
        cfg = BotConfig.from_dict(rec["config"])
        rt = BotRuntime.from_dict(rec["runtime"])
        if cfg.account.venue == "broker" and not live_ok:
            return {"ok": False, "message": "Live trading is locked. Unlock Deploy Live first (password and enable phrase)."}
        if rt.status in ("halted", "complete"):
            return {"ok": False, "message": "This run has finished. Reset the bot to start a fresh run."}
        rt.status, rt.mode, rt.started_at, rt.message = "running", "feed", now_iso(), "Connected: waiting for the next completed bar."
        rt.resume = {"mode": "feed", "account_id": cfg.account.account_id, "poll_seconds": float(poll_seconds), "armed": bool(armed), **(resume_info or {})}
        stop = threading.Event()
        _STOPS[bot_id] = stop
        _persist(bot_id, cfg, rt, rec["trades"], rec["events"])
        th = threading.Thread(target=_feed_loop, args=(bot_id, adapter, poll_seconds, stop), daemon=True, name=f"t58-bot-{bot_id}")
        _THREADS[bot_id] = th
        th.start()
    return {"ok": True, "message": "Bot started on the live feed."}


def _broker_symbol(cfg: BotConfig, sym: str) -> str:
    """The broker's contract symbol for a research instrument: the account's own symbol for the primary instrument, the micro for the others."""
    from app.bots.builder import INSTRUMENTS
    prim = cfg.legs[0].symbol if cfg.legs else "NQ"
    return cfg.account.broker_symbol if sym == prim else INSTRUMENTS.get(sym, {}).get("micro", sym)


def _daily_closes_from_adapter(adapter, broker_sym: str) -> Optional[pd.DataFrame]:
    """Daily history for the Gate 27 legs from the broker (None when the adapter cannot provide it)."""
    try:
        df = adapter.fetch_completed_bars(broker_sym, 1440, 400)
    except Exception:  # noqa: BLE001
        return None
    if df is None or len(df) < g27.SMA_WINDOW:
        return None
    ts = pd.to_datetime(df["timestamp"])
    ts = ts.dt.tz_localize(None) if ts.dt.tz is None else ts.dt.tz_convert("UTC").dt.tz_localize(None)
    c = df["close"].astype(float).to_numpy()
    return pd.DataFrame({"close": c, "raw": c}, index=pd.DatetimeIndex(ts.dt.normalize()))


MAX_GAP_DAYS = 5.0                 # a live window may sit this far past the end of the bundled history; further and the bundle is not used


def _utc_ts(df: pd.DataFrame) -> pd.DataFrame:
    df = df.reset_index(drop=True).copy()
    ts = pd.to_datetime(df["timestamp"])
    df["timestamp"] = ts.dt.tz_localize("UTC") if ts.dt.tz is None else ts.dt.tz_convert("UTC")
    return df


def splice_history(bundle: Optional[pd.DataFrame], live: pd.DataFrame, *, max_gap_days: float = MAX_GAP_DAYS) -> tuple[pd.DataFrame, dict]:
    """Warm-up window for a live strategy: the bundled history up to where the broker's bars begin, then the broker's bars.

    The bundled data is a continuous contract that ends in the past, the broker's bars are one real contract, so their price levels differ by the
    roll gap. The bundle is shifted by the difference measured where they overlap (or, when they only touch, the difference at the seam) so that
    indicators never see a fake gap. When the broker's bars start more than ``max_gap_days`` after the bundle ends there is nothing to bridge:
    only the broker's bars are used. Returns (window, info) where info = {"source", "offset", "bundle_bars", "live_bars", "gap_days"}.
    """
    live = _utc_ts(live)
    info = {"source": "broker", "offset": 0.0, "bundle_bars": 0, "live_bars": int(len(live)), "gap_days": None}
    if bundle is None or not len(bundle) or not len(live):
        return live, info
    bundle = _utc_ts(bundle)
    l0, b1 = live["timestamp"].iloc[0], bundle["timestamp"].iloc[-1]
    gap = (l0 - b1).total_seconds() / 86400.0
    info["gap_days"] = round(gap, 3)
    if gap > max_gap_days:
        return live, info
    head = bundle[bundle["timestamp"] < l0]
    both = bundle.merge(live[["timestamp", "close"]], on="timestamp", suffixes=("_b", "_l"))
    if len(both) >= 5:
        offset = float((both["close_l"] - both["close_b"]).median())
    elif len(head):
        offset = float(live["open"].iloc[0] - head["close"].iloc[-1])
    else:
        return live, info
    head = head.copy()
    for col in ("open", "high", "low", "close"):
        head[col] = head[col].astype(float) + offset
    out = pd.concat([head, live], ignore_index=True)
    info.update(source="bundle+broker", offset=round(offset, 4), bundle_bars=int(len(head)))
    return out, info


def _warm_window(adapter, cfg: BotConfig, sym: str, need_days: float, events: list) -> Optional[pd.DataFrame]:
    """Warm-up bars for ``sym``: the broker's recent bars, extended backwards with the bundled history (offset-corrected) to the lookback the
    strategy needs. Returns None when the broker gave nothing."""
    bsym = _broker_symbol(cfg, sym)
    want = int(min(need_days * 1440, 50_000))
    live = adapter.fetch_completed_bars(bsym, 1, want)
    if live is None or not len(live):
        return None
    try:
        bundle = load_history(sym)
        cut = pd.Timestamp(live["timestamp"].iloc[0])
        cut = cut.tz_localize("UTC") if cut.tzinfo is None else cut.tz_convert("UTC")
        bundle = bundle[bundle["timestamp"] >= cut - pd.Timedelta(days=need_days + 2)]
    except Exception:  # noqa: BLE001 -- the bundle is optional
        bundle = None
    win, info = splice_history(bundle, live)
    covered = (win["timestamp"].iloc[-1] - win["timestamp"].iloc[0]).total_seconds() / 86400.0
    events.append({"t": now_iso(), "kind": "info",
                   "text": f"{sym}: warm-up {info['source']} ({info['bundle_bars']:,} history + {info['live_bars']:,} live bars, {covered:.0f} days, "
                           f"offset {info['offset']:+.2f}" + (f", gap {info['gap_days']:.1f}d" if info["gap_days"] is not None else "") + ")."})
    if covered + 1 < need_days * 0.6:
        events.append({"t": now_iso(), "kind": "warn", "text": f"{sym}: only {covered:.0f} of the {need_days:.0f} days of warm-up the strategies want are available; "
                                                               f"signals that need more history stay flat until it has built up."})
    return win


def _tail_days(df: Optional[pd.DataFrame], days: float) -> Optional[pd.DataFrame]:
    """The last ``days`` (plus a two-day margin) of a time-sorted bar window. Each leg is given only the warm-up history ITS strategy declares, the same
    window the replay gives it, instead of the longest any leg needs: a 15-day strategy no longer recomputes over 500 days of bars every minute."""
    if df is None or not len(df):
        return df
    last = pd.Timestamp(df["timestamp"].iloc[-1])
    cut = last - pd.Timedelta(days=float(days) + 2.0)
    i0 = int(pd.DatetimeIndex(df["timestamp"]).searchsorted(cut, side="left"))
    return df.iloc[i0:] if i0 > 0 else df


def _next_poll_delay(now: float, *, last_minute: Optional[int], offset: float = 3.0, retry: float = 4.0) -> float:
    """Seconds to wait before the next bar poll: aim a few seconds after the next minute boundary (when the bar that just closed is published), and
    retry quickly while the expected bar has not arrived."""
    minute = int(now // 60)
    boundary = minute * 60 + offset
    if last_minute is not None and last_minute < minute and now >= boundary:
        return retry if now - boundary < 40 else 5.0
    return max(0.5, (minute + 1) * 60 + offset - now) if now >= boundary else max(0.5, boundary - now)


def _feed_loop(bot_id: str, adapter, poll_seconds: float, stop: threading.Event) -> None:
    rec = store.get_bot(bot_id)
    cfg, rt = BotConfig.from_dict(rec["config"]), BotRuntime.from_dict(rec["runtime"])
    trades, events = rec["trades"], rec["events"]
    windows: dict = {}
    eng = None
    venue = None
    try:
        prim = cfg.legs[0].symbol
        sources, g27_legs = {}, []
        for lg in cfg.legs:
            if lg.kind == "gate27":
                g27_legs.append(lg)
                continue
            try:
                strat = load_strategy(lg.strategy)
            except FileNotFoundError as exc:
                events.append({"t": now_iso(), "kind": "warn", "text": f"{lg.label}: strategy file not found ({exc}); leg skipped."})
                continue
            tf = strategy_timeframe_minutes(strat)
            sources[lg.label] = RollingSignals(strat, tf, (lambda s=lg.symbol, d=int(lg.lookback_days): _tail_days(windows.get(s), d)))
        g27_src = None
        if g27_legs:
            closes = {}
            for lg in g27_legs:
                fr = _daily_closes_from_adapter(adapter, _broker_symbol(cfg, lg.symbol))
                if fr is None:
                    events.append({"t": now_iso(), "kind": "warn", "text": f"{lg.label}: the broker gave no daily history (210+ sessions needed); leg skipped."})
                else:
                    closes[lg.symbol] = fr
            if closes:
                g27_src = g27.Gate27Source(closes, g27.config_from_params(next((lg.params for lg in g27_legs if lg.params), None)))
                for lg in g27_legs:
                    if lg.symbol in closes:
                        sources[lg.label] = g27_src
        if not sources:
            raise ValueError("None of this bot's strategies could be loaded. Open Settings and pick strategies that exist in the library.")
        venue = venue_for(cfg.account, adapter=adapter) if cfg.account.venue == "broker" else venue_for(cfg.account)
        if hasattr(venue, "symbol_map"):
            venue.symbol_map = {sym: _broker_symbol(cfg, sym) for sym in bot_symbols(cfg)}
        rules, mx, mm = rules_for_account(cfg.account, objective=cfg.objective)
        copier = None
        if cfg.copier and cfg.account.venue == "broker":
            from app.bots.copier import BotCopier
            copier = BotCopier.from_config(cfg, leader_adapter=adapter, restore=rt.state.get("copier"), symbol_map=dict(getattr(venue, "symbol_map", {}) or {}))
        eng = BotEngine(cfg, rt, trades, events, venue, sources, rules=rules, max_minis=mx, max_micros=mm,
                        arbiter=Arbiter.persistent(account_key(cfg.account)), copier=copier)
        if copier is not None:
            copier.on_log = lambda lvl, msg: eng._event(lvl if lvl in ("info", "warn", "error") else "info", msg)
        reconcile(eng, venue)                       # a restart must not forget open positions or today's trades, and must trust the broker over its memory
        if copier is not None:
            for m in copier.reconcile():
                eng._event("warn", m)
        _persist(bot_id, cfg, rt, trades, events)
        need_days = float(max([lg.lookback_days for lg in cfg.legs if lg.kind != "gate27"] or [30]))
        syms = [s for s in bot_symbols(cfg) if any(lg.symbol == s and lg.label in sources for lg in cfg.legs)]
        for sym in syms:                            # warm-up: bundle tail + broker bars with the contract offset removed
            try:
                w = _warm_window(adapter, cfg, sym, need_days, events)
            except Exception as e:  # noqa: BLE001
                w = None
                events.append({"t": now_iso(), "kind": "error", "text": f"{sym}: warm-up fetch failed: {e}"})
            if w is None:
                if sym == prim:
                    raise RuntimeError(f"The broker returned no 1-minute bars for {_broker_symbol(cfg, sym)}: the feed cannot start. "
                                       f"Check the symbol, the market-data subscription and the connection.")
                continue
            windows[sym] = w
        # first connect: arm on the latest bar, never replay old bars into live orders; a resumed run continues from its last bar
        last_t: dict = {}
        for sym, w in windows.items():
            lt = rt.last_bar_time if (sym == prim and rt.last_bar_time) else None
            last_t[sym] = pd.Timestamp(lt).tz_convert("UTC") if lt and pd.Timestamp(lt).tzinfo else (pd.Timestamp(lt, tz="UTC") if lt else pd.Timestamp(w["timestamp"].iloc[-1]))
        rt.data_status, rt.last_poll = "ok", now_iso()
        eng._event("info", "Live feed armed: " + ", ".join(f"{s} @ {t.isoformat()}" for s, t in last_t.items()))
        outage_since: Optional[float] = None
        last_fetch_minute: Optional[int] = None
        next_fetch = 0.0
        while not stop.is_set() and rt.status == "running":
            now = time.time()
            try:
                eng.on_clock(pd.Timestamp.now(tz="UTC"))
            except Exception as e:  # noqa: BLE001
                events.append({"t": now_iso(), "kind": "error", "text": f"clock step failed: {type(e).__name__}: {e}"})
            if rt.status != "running":
                break
            if now >= next_fetch:
                merged: dict = {}
                try:
                    for sym in syms:
                        if sym not in windows:
                            continue
                        try:
                            df = adapter.fetch_completed_bars(_broker_symbol(cfg, sym), 1, 240)
                        except Exception:  # noqa: BLE001
                            if sym == prim:
                                raise
                            events.append({"t": now_iso(), "kind": "warn", "text": f"No bars for {sym} from the broker this poll."})
                            continue
                        if df is None or not len(df):
                            if sym == prim:
                                raise RuntimeError("the broker returned no bars")
                            continue
                        df = _utc_ts(df)
                        w = windows[sym]
                        fresh_rows = df[df["timestamp"] > w["timestamp"].iloc[-1]]
                        if len(fresh_rows):       # most polls bring nothing new: do not copy the whole multi-day window for nothing
                            w = pd.concat([w, fresh_rows], ignore_index=True)
                            windows[sym] = w.iloc[-max(int(need_days * 1440) + 2000, 6000):].reset_index(drop=True)
                        new = df[df["timestamp"] > last_t[sym]]
                        for r in new.itertuples():
                            merged.setdefault(pd.Timestamp(r.timestamp), {})[sym] = (float(r.open), float(r.high), float(r.low), float(r.close))
                            last_t[sym] = pd.Timestamp(r.timestamp)
                    outage_since = None
                    rt.data_status, rt.last_poll = "ok", now_iso()
                    last_fetch_minute = int(now // 60)
                except Exception as e:  # noqa: BLE001
                    outage_since = outage_since or now
                    down = now - outage_since
                    rt.data_status = "stale" if down < cfg.max_data_outage_seconds else "down"
                    if int(down) // 30 != int(max(down - 5, 0)) // 30 or down < 6:
                        events.append({"t": now_iso(), "kind": "warn", "text": f"Data fetch failed ({down:.0f}s without bars): {e}"})
                    if down >= cfg.max_data_outage_seconds:
                        held = eng.open_positions()
                        events.append({"t": now_iso(), "kind": "halt", "text": f"No price data for {down:.0f}s"
                                       + (" with a position open: flattening and halting." if held else ": halting.")})
                        eng._halt_all(f"Lost the price feed for {down:.0f} seconds.")
                        break
                for t in sorted(merged):
                    before = (len(trades), tuple(sorted((x.symbol, x.ticket) for x in eng.open_positions())))
                    eng.on_bars(t, merged[t])
                    if (len(trades), tuple(sorted((x.symbol, x.ticket) for x in eng.open_positions()))) != before:
                        _persist(bot_id, cfg, rt, trades, events)      # a fill or a close hits the database at once, not at the end of the poll
                    if rt.status != "running":
                        break
                if merged:
                    _persist(bot_id, cfg, rt, trades, events)
                if outage_since is not None:
                    next_fetch = time.time() + min(5.0, max(1.0, poll_seconds))
                else:
                    next_fetch = time.time() + _next_poll_delay(time.time(), last_minute=last_fetch_minute)
            stop.wait(min(2.0, max(0.2, next_fetch - time.time())))
        if rt.status == "running":
            rt.status, rt.message = "stopped", "Stopped."
        if eng.open_positions() and rt.status != "running":
            eng._halt_all(rt.halted_reason or "bot stopped: flattened") if rt.status == "halted" else _flatten_stopped(eng, venue, rt)
        rt.stopped_at = now_iso()
    except Exception as e:  # noqa: BLE001
        rt.status, rt.halted_reason, rt.message = "halted", f"{type(e).__name__}: {e}", f"Halted: {e}"
        events.append({"t": now_iso(), "kind": "error", "text": traceback.format_exc(limit=3)})
        try:
            if eng is not None and eng.open_positions():
                eng._halt_all(rt.halted_reason)
            elif venue is None or eng is None:
                pass
            else:
                venue.flatten_all()
        except Exception:  # noqa: BLE001
            try:
                adapter.close_all(cfg.account.broker_symbol)
            except Exception:  # noqa: BLE001
                pass
    finally:
        _persist(bot_id, cfg, rt, trades, events)


def _flatten_stopped(eng, venue, rt: BotRuntime) -> None:
    """A deliberate Stop: flatten everything (followers included) and book it."""
    venue.flatten_all()
    if eng.copier is not None:
        eng.copier.flatten_all("leader stopped")
    for ln in eng.lanes.values():
        if ln.pos is not None:
            eng._lane = ln
            eng._close_position(ln.last_price or float(rt.last_price), pd.Timestamp(ln.last_time or rt.last_bar_time or pd.Timestamp.utcnow()), "bot stopped: flattened", broker_closed=True)


# ----------------------------------------------------------------------------------------------------------------------- control
def stop_bot(bot_id: str, *, wait: float = 5.0) -> dict:
    ev = _STOPS.get(bot_id)
    th = _THREADS.get(bot_id)
    if ev is not None:
        ev.set()
    if th is not None and th.is_alive():
        th.join(timeout=wait)
    def clear(r):
        r["runtime"]["resume"] = {}                      # a deliberate Stop is final: a restart must not bring the bot back
        if r["runtime"].get("status") == "running" and not (th and th.is_alive()):
            r["runtime"]["status"] = "stopped"
    if store.get_bot(bot_id) is not None:
        store.update_bot(bot_id, clear)
    return {"ok": True, "message": "Stopped."}


def kill_all() -> int:
    n = 0
    for bid in list(_THREADS):
        if is_running(bid):
            stop_bot(bid, wait=2.0)
            n += 1
    return n


def resume_bots(adapter_builder=None, *, live_enabled=None) -> dict:
    """After an app restart: bring back every live bot that was running (``rt.resume`` set, and not deliberately stopped).

    The broker is asked first (``reconcile`` runs inside the feed loop), so a position opened or closed while the app was down is accounted for before
    the first bar. Fails CLOSED: when Deploy Live is not enabled, the account is gone, the broker will not connect or the bot's run has finished,
    the bot is left stopped with the reason on its page and nothing is traded. Returns {bot_id: message}."""
    out: dict = {}
    for rec in store.list_bots():
        bid = rec["config"]["id"]
        rt = rec["runtime"]
        res = rt.get("resume") or {}
        if not res or is_running(bid) or res.get("mode") != "feed" or rt.get("status") in ("halted", "complete"):
            continue
        msg = ""
        try:
            cfg = BotConfig.from_dict(rec["config"])
            if cfg.account.venue != "broker":
                msg = "not a broker bot"
            else:
                ok = live_enabled() if callable(live_enabled) else _live_enabled_default()
                if not ok:
                    msg = "Deploy Live is not enabled, so the bot was not resumed."
                else:
                    build = adapter_builder or _default_adapter_builder
                    adapter = build(cfg.account.account_id)
                    r = start_feed(bid, adapter, live_ok=True, poll_seconds=float(res.get("poll_seconds", 15.0)), armed=bool(res.get("armed")))
                    msg = r.get("message", "")
                    if not r.get("ok"):
                        raise RuntimeError(msg)
                    out[bid] = "resumed"
                    continue
        except Exception as exc:  # noqa: BLE001
            msg = f"Could not resume after the restart: {exc}"
        out[bid] = msg
        def fn(r, m=msg):
            r["runtime"]["status"] = "stopped"
            r["runtime"]["message"] = m + " Check the account for open positions, then press Start."
            r["events"].append({"t": now_iso(), "kind": "error", "text": "Restart: " + m})
        store.update_bot(bid, fn)
    return out


def _live_enabled_default() -> bool:
    """Same two switches the Start button needs, minus the browser session (there is none at startup): the operator's Deploy Live opt-in and Live mode."""
    try:
        from app.live_deploy.web_deploy_config import web_live_deploy_enabled
        from app.demo_account import get_mode
        return bool(web_live_deploy_enabled()) and get_mode() == "live"
    except Exception:  # noqa: BLE001 -- anything unreadable is "not enabled"
        return False


def _default_adapter_builder(account_id: str):
    from app.live_deploy.broker_registry import build_adapter
    from app.live_deploy.live_settings import load_accounts
    acct = next((a for a in load_accounts() if a.id == account_id), None)
    if acct is None:
        raise RuntimeError("the broker account is not saved any more")
    adapter = build_adapter(acct)
    cr = adapter.connect()
    if not getattr(cr, "ok", True):
        raise RuntimeError(getattr(cr, "message", "the broker refused the connection"))
    return adapter


def heal_stale_running() -> None:
    """After an app restart a bot saved as 'running' has no thread: mark it stopped so the page never shows a ghost.
    Bots with a pending resume are left for ``resume_bots``."""
    for rec in store.list_bots():
        bid = rec["config"]["id"]
        if rec["runtime"].get("status") == "running" and not is_running(bid) and not rec["runtime"].get("resume"):
            def fn(r):
                r["runtime"]["status"] = "stopped"
                r["runtime"]["message"] = "Stopped (the app restarted). Press Start to resume."
            store.update_bot(bid, fn)
