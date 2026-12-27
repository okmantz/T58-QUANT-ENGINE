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
from dataclasses import replace
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from app.bots import gate27 as g27
from app.bots import entry_filters, signal_ledger, store
from app.bots import scorecard
from app.bots.arbiter import Arbiter, account_key
from app.bots.reconcile import reconcile
from app.bots.engine import BotEngine, rules_for_account
from app.bots.models import BotConfig, BotRuntime, now_iso
from app.bots.signals import PrecomputedSignals, RollingSignals, load_strategy, strategy_timeframe_minutes
from app.bots import learning, signal_desk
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


def _build_sim_sources(cfg: BotConfig, start: pd.Timestamp, end: pd.Timestamp, events: list, tables: Optional[dict] = None) -> tuple[dict, dict]:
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
            if tables is not None and any(lg.entry_filters for lg in legs):
                tables[sym] = entry_filters.session_features(_slice_time(df, start - pd.Timedelta(days=45), end), sym)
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
        if cfg.account.venue == "traderspost":
            return {"ok": False, "message": "A TradersPost bot sends real orders, so it cannot replay history. Switch it to the sandbox to simulate."}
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
        tables: dict = {}
        sources, bars = _build_sim_sources(cfg, start, end, events, tables)
        venue = venue_for(cfg.account)
        rules, mx, mm = rules_for_account(cfg.account, objective=cfg.objective)
        eng = BotEngine(cfg, rt, trades, events, venue, sources, rules=rules, max_minis=mx, max_micros=mm)
        eng.entry_filter = entry_filters.EntryFilters(live=False, tables=tables)
        if cfg.ai_reviewer:                 # a replay reaches here only on the demo account or the sandbox
            from app.ai.trading_desk.reviewer import attach_to_engine
            attach_to_engine(eng, cfg.ai_reviewer, bars.get)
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
        if cfg.account.venue == "broker":
            from app.prop.automation_policy import account_ban_reason
            banned = getattr(adapter, "automation_ban", None) or account_ban_reason(cfg.account.account_id, preset_key=cfg.account.preset_key)
            if banned:
                return {"ok": False, "message": banned}
        if cfg.account.venue == "traderspost":
            from app.bots import traderspost
            problem = traderspost.start_problem(cfg, adapter)
            if problem:
                return {"ok": False, "message": problem}
            for other in store.read_bots():       # one webhook = one account: two bots would close each other's positions
                oid = other["config"]["id"]
                if oid != bot_id and (other["config"].get("account") or {}).get("venue") == "traderspost" and is_running(oid):
                    return {"ok": False, "message": f"'{other['config'].get('name')}' is already trading through TradersPost. Stop it first."}
        if cfg.account.venue in ("broker", "traderspost") and not live_ok:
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
    """Daily history for the Gate 27 legs from the broker (None when the adapter cannot provide it). The continuous contract (``@ES``) first: one
    dated contract rarely has the 210+ sessions the trend gate needs."""
    from app.live_deploy.broker_tradovate import contract_root
    df = None
    for cand in (f"@{contract_root(broker_sym)}", broker_sym):
        try:
            got = adapter.fetch_completed_bars(cand, 1440, 400)
        except Exception:  # noqa: BLE001
            got = None
        if got is not None and len(got) >= g27.SMA_WINDOW:
            df = got
            break
    if df is None:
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
        cut = pd.Timestamp(live["timestamp"].iloc[0])
        cut = cut.tz_localize("UTC") if cut.tzinfo is None else cut.tz_convert("UTC")
        path = _history_path(sym)
        span = _parquet_span(path) if path is not None and path.exists() else None
        if span is not None and (cut - _utc(span[1])).total_seconds() > MAX_GAP_DAYS * 86400.0:
            bundle = None                                          # the bundle ends too long ago to be joined: do not read it at all
        else:
            bundle = load_history_range(sym, cut - pd.Timedelta(days=need_days + 2))
    except Exception:  # noqa: BLE001 -- the bundle is optional
        bundle = None
    win, info = splice_history(bundle, live)
    covered = (win["timestamp"].iloc[-1] - win["timestamp"].iloc[0]).total_seconds() / 86400.0
    events.append({"t": now_iso(), "kind": "info",
                   "text": f"{sym}: warm-up {info['source']} ({info['bundle_bars']:,} history + {info['live_bars']:,} live bars, {covered:.0f} days, "
                           f"offset {info['offset']:+.2f}" + (f", gap {info['gap_days']:.1f}d" if info["gap_days"] is not None else "") + ")."})
    if covered + 1 < need_days * 0.9:
        try:
            ext = _extend_with_daily(adapter, cfg, sym, win, need_days, events)
        except Exception as exc:  # noqa: BLE001 -- the extension is a bonus: a failure leaves the 1-minute window as it was
            ext = None
            events.append({"t": now_iso(), "kind": "warn", "text": f"{sym}: daily history extension failed: {exc}"})
        if ext is not None:
            win = ext
            covered = (win["timestamp"].iloc[-1] - win["timestamp"].iloc[0]).total_seconds() / 86400.0
    if covered + 1 < need_days * 0.6:
        events.append({"t": now_iso(), "kind": "warn", "text": f"{sym}: only {covered:.0f} of the {need_days:.0f} days of warm-up the strategies want are available; "
                                                               f"signals that need more history stay flat until it has built up."})
    return win


STUB_OPEN_MIN, STUB_CLOSE_MIN = 9 * 60 + 30, 15 * 60 + 59        # New York minutes of the two rows a daily stub session is made of


def daily_stub_sessions(daily: pd.DataFrame, before: pd.Timestamp, *, range_ratio: float = 1.0, offset: float = 0.0) -> pd.DataFrame:
    """Turn DAILY bars into minimal 1-minute "stub" sessions the intraday strategies can warm up on: per session one 09:30 ET row (the day's open,
    high and low) and one 15:59 ET row (the day's close). The strategies that need hundreds of sessions (Context Drive Long's 50/200-session EMA
    context, the prior-day break's 120-session ATR rank) only read each session's RTH open / high / low / last close, and a stub carries exactly that.

    ``range_ratio`` shrinks the daily (Globex) high-low toward the close so it matches the RTH range the strategies measure (calibrated on days where both
    exist); ``offset`` moves the prices onto the live contract's level. Only sessions strictly before ``before`` (the first real 1-minute bar) are made.
    Stub rows never produce a signal: every strategy needs (nearly) complete sessions before it decides anything."""
    from app.bots.engine import ET, session_day
    if daily is None or not len(daily):
        return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])
    d = _utc_ts(daily)
    first_day = session_day(_utc(before).tz_convert(ET))
    rows = []
    seen: set = set()
    k = float(min(max(range_ratio, 0.05), 1.0))
    for r in d.itertuples():
        day = session_day(pd.Timestamp(r.timestamp).tz_convert(ET))
        if day >= first_day or day in seen or pd.Timestamp(day).weekday() >= 5:
            continue
        seen.add(day)
        o, h, l, c = (float(x) + offset for x in (r.open, r.high, r.low, r.close))
        h, l = max(h, o, c), min(l, o, c)
        mid = c
        h2, l2 = mid + (h - mid) * k, mid - (mid - l) * k
        h2, l2 = max(h2, o, c), min(l2, o, c)
        t0 = pd.Timestamp(day).tz_localize(ET) + pd.Timedelta(minutes=STUB_OPEN_MIN)
        t1 = pd.Timestamp(day).tz_localize(ET) + pd.Timedelta(minutes=STUB_CLOSE_MIN)
        rows.append((t0.tz_convert("UTC"), o, h2, l2, o, 0.0))
        rows.append((t1.tz_convert("UTC"), c, c, c, c, 0.0))
    out = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
    return out.sort_values("timestamp").reset_index(drop=True)


def _rth_sessions(win: pd.DataFrame) -> pd.DataFrame:
    """Per New York session of a 1-minute window: RTH (09:30-15:59) high, low and last close, and how many RTH bars it has."""
    from app.bots.engine import ET
    w = _utc_ts(win)
    loc = w["timestamp"].dt.tz_convert(ET)
    mod = loc.dt.hour * 60 + loc.dt.minute
    rth = w[(mod >= STUB_OPEN_MIN) & (mod <= STUB_CLOSE_MIN)].copy()
    if rth.empty:
        return pd.DataFrame(columns=["day", "hi", "lo", "close", "n"])
    rth["day"] = loc[rth.index].dt.strftime("%Y-%m-%d")
    g = rth.groupby("day")
    return pd.DataFrame({"hi": g["high"].max(), "lo": g["low"].min(), "close": g["close"].last(), "n": g.size()}).reset_index()


def _hourly_sessions(hourly: Optional[pd.DataFrame]) -> pd.DataFrame:
    """Hourly bars as one row per session holding the 09:00-15:59 ET open / high / low / close, stamped 09:30 ET so ``daily_stub_sessions``
    reads it like a daily bar. Far closer to the 09:30-16:00 numbers the strategies measure than a whole-day bar is: in testing, the gold
    prior-day break matched its backtest exactly on hourly history and traded on wrong days on scaled daily history. Empty when the
    source did not really give hourly bars."""
    from app.bots.engine import ET
    empty = pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume", "day"])
    if hourly is None or len(hourly) < 30:
        return empty
    h = _utc_ts(hourly)
    if h["timestamp"].diff().median() != pd.Timedelta(hours=1):
        return empty
    loc = h["timestamp"].dt.tz_convert(ET)
    rth = h[(loc.dt.hour >= 9) & (loc.dt.hour <= 15)].copy()
    if rth.empty:
        return empty
    rth["day"] = loc[rth.index].dt.strftime("%Y-%m-%d")
    g = rth.groupby("day")
    out = pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(), "close": g["close"].last(),
                        "n": g.size()}).reset_index()
    out = out[out["n"] >= 3].copy()
    out["timestamp"] = (pd.to_datetime(out["day"]) + pd.Timedelta(minutes=STUB_OPEN_MIN)).dt.tz_localize(ET).dt.tz_convert("UTC")
    out["volume"] = 0.0
    return out[empty.columns].reset_index(drop=True)


def _extend_with_daily(adapter, cfg: BotConfig, sym: str, win: pd.DataFrame, need_days: float, events: list) -> Optional[pd.DataFrame]:
    """Prepend stub sessions (``daily_stub_sessions``) to a 1-minute warm-up window that is shorter than the legs need: built from hourly bars
    where the source has them, from daily bars for anything older.

    Bars come from the broker's CONTINUOUS contract (Tradovate: ``@MNQ``), then the front contract as a fallback. They are calibrated on the
    sessions the 1-minute window covers in full: the price offset (continuous vs the traded contract) and, for daily bars, the ratio of the
    RTH range to the daily range."""
    from app.bots.engine import ET, session_day
    from app.live_deploy.broker_tradovate import contract_root
    bsym = _broker_symbol(cfg, sym)
    root = contract_root(bsym)
    sessions = int(need_days * 252 / 365) + 30

    def ask(tf: int, count: int, least: int):
        for cand in (f"@{root}", bsym):
            try:
                got = adapter.fetch_completed_bars(cand, tf, count)
            except Exception:  # noqa: BLE001
                continue
            if got is not None and len(got) >= least:
                return got, cand
        return None, ""

    daily, used = ask(1440, sessions, 30)
    hourly = _hourly_sessions(ask(60, sessions * 24, 30)[0])
    if daily is None and not len(hourly):
        events.append({"t": now_iso(), "kind": "warn", "text": f"{sym}: the broker gave no daily history for {root}; long-lookback legs stay flat until the "
                                                               f"1-minute history has built up."})
        return None
    rs = _rth_sessions(win)
    full = rs[rs["n"] >= 350]                                     # sessions the 1-minute window has (nearly) complete

    def calibrate(src: pd.DataFrame, average: bool = False) -> tuple:
        both = full.merge(src[["day", "high", "low", "close"]], on="day", how="inner")
        offset, ratio = 0.0, 1.0
        if len(both) >= 5:
            offset = float((both["close_x"] - both["close_y"]).median())
            dr = (both["high"] - both["low"]).astype(float)
            ok = dr > 0
            if ok.sum() >= 5:
                rr = (both["hi"] - both["lo"])[ok]
                ratio = float(rr.sum() / dr[ok].sum()) if average else float((rr / dr[ok]).median())
        return offset, ratio, len(both)

    first_minute = win["timestamp"].iloc[0]
    parts, said = [], []
    if len(hourly):
        offset, ratio, n = calibrate(hourly, average=True)              # the ratio takes out the extra 09:00-09:30 half hour
        parts.append(daily_stub_sessions(hourly, first_minute, range_ratio=ratio, offset=offset))
        said.append(f"{len(parts[-1]) // 2} sessions from hourly bars (offset {offset:+.2f}, range ratio {ratio:.2f}, checked on {n})")
    if daily is not None:
        daily = _utc_ts(daily)
        daily["day"] = [session_day(pd.Timestamp(t).tz_convert(ET)) for t in daily["timestamp"]]
        offset, ratio, n = calibrate(daily)
        if not n:
            events.append({"t": now_iso(), "kind": "warn", "text": f"{sym}: daily history ({used}) does not overlap the 1-minute bars; price offset not measured."})
        older = daily_stub_sessions(daily, hourly["timestamp"].iloc[0] if len(hourly) else first_minute, range_ratio=ratio, offset=offset)
        if len(older):
            parts.insert(0, older)
            said.append(f"{len(older) // 2} daily sessions from {used} (offset {offset:+.2f}, RTH/daily range {ratio:.2f}, calibrated on {n})")
    parts = [p for p in parts if len(p)]
    if not parts:
        return None
    cols = ["timestamp", "open", "high", "low", "close"] + (["volume"] if "volume" in win.columns else [])
    out = pd.concat(parts + [_utc_ts(win)[cols]], ignore_index=True)
    if "volume" in out.columns:
        out["volume"] = out["volume"].fillna(0.0)
    events.append({"t": now_iso(), "kind": "info", "text": f"{sym}: warm-up extended with " + " and ".join(said) + "."})
    return out


def _tail_days(df: Optional[pd.DataFrame], days: float) -> Optional[pd.DataFrame]:
    """The last ``days`` (plus a two-day margin) of a time-sorted bar window. Each leg is given only the warm-up history ITS strategy declares, the same
    window the replay gives it, instead of the longest any leg needs: a 15-day strategy no longer recomputes over 500 days of bars every minute."""
    if df is None or not len(df):
        return df
    last = pd.Timestamp(df["timestamp"].iloc[-1])
    cut = last - pd.Timedelta(days=float(days) + 2.0)
    i0 = int(pd.DatetimeIndex(df["timestamp"]).searchsorted(cut, side="left"))
    return df.iloc[i0:] if i0 > 0 else df


LATE_ENTRY_SECONDS = 100          # pushed prices: a bar that closed longer ago than this is caught up (it may exit, it never opens a trade)


def merge_pushed_bars(window: pd.DataFrame, df: pd.DataFrame, cap: int) -> pd.DataFrame:
    """Add every pushed bar the window does not have yet, including late ones that fill a hole left by a missed alert."""
    # only the window's tail can overlap the poll: find it by binary search (this runs every second, and the window holds weeks of bars)
    tail = window["timestamp"].iloc[int(window["timestamp"].searchsorted(df["timestamp"].iloc[0])):]
    missing = df[~df["timestamp"].isin(tail)]
    if not len(missing):
        return window
    out = pd.concat([window, missing], ignore_index=True)
    if missing["timestamp"].iloc[0] <= window["timestamp"].iloc[-1]:
        out = out.sort_values("timestamp", kind="stable")
    return out.iloc[-cap:].reset_index(drop=True)


def hold_late_entry(eng, t: pd.Timestamp, now: float, delay: float = 0.0) -> bool:
    """A bar that reaches the app late must not open a trade at a price that is long gone. True when it is too old for a new entry.

    ``delay`` is the feed's steady lag (delayed exchange data): every bar is that old, so only bars older than that are catch-up. Such a
    signal is still refused when the wall clock is already past the session flatten."""
    if now - (t.timestamp() + 60.0) <= LATE_ENTRY_SECONDS + delay:
        if not delay:
            return False
        from app.bots.engine import ET
        if eng._entries_allowed(pd.Timestamp(now, unit="s", tz="UTC").tz_convert(ET)):
            return False
    if eng.no_entries_before is None or t > eng.no_entries_before:
        eng.no_entries_before = t
    return True


def _wall_now() -> pd.Timestamp:
    """The real UTC wall clock the live loop hands to ``BotEngine.on_clock`` (session flatten, weekend/after-hours zone). One seam, so a test that
    feeds simulated bars from a past Tuesday can pin it instead of flattening because the machine happens to run on a Sunday."""
    return pd.Timestamp.now(tz="UTC")


def _next_poll_delay(now: float, *, last_minute: Optional[int], offset: float = 3.0, retry: float = 4.0) -> float:
    """Seconds to wait before the next bar poll: aim a few seconds after the next minute boundary (when the bar that just closed is published), and
    retry quickly while the expected bar has not arrived."""
    minute = int(now // 60)
    boundary = minute * 60 + offset
    if last_minute is not None and last_minute < minute and now >= boundary:
        return retry if now - boundary < 40 else 5.0
    return max(0.5, (minute + 1) * 60 + offset - now) if now >= boundary else max(0.5, boundary - now)


def _score(cfg: BotConfig, eng, windows: dict, trades: list, faded: set) -> None:
    """Score past signals and say so once when a strategy's edge looks gone. Informs only: it never changes what the bot trades."""
    if not scorecard.resolve(cfg.id, windows):
        return
    for row in scorecard.report(cfg.id, trades):
        if row["state"] in ("faded", "weakening") and (row["leg"], row["source"]) not in faded:
            faded.add((row["leg"], row["source"]))
            eng._event("warn", f"Scorecard, {row['leg']} ({row['source']}): {row['text']}")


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
            sources[lg.label] = RollingSignals(strat, tf, (lambda s=lg.symbol, d=int(lg.lookback_days): _tail_days(windows.get(s), d)), symbol=lg.symbol)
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
        webhook = cfg.account.venue == "traderspost"
        if webhook:
            from app.bots.traderspost import TradersPostVenue
            venue = TradersPostVenue(symbols=bot_symbols(cfg))
            cfg.flatten_hhmm_et = _desk_flatten_time(cfg)
        else:
            venue = venue_for(cfg.account, adapter=adapter) if cfg.account.venue == "broker" else venue_for(cfg.account)
        signal = cfg.account.venue == "signal"
        if signal:
            venue.bind(cfg)
            venue.practice = bool(getattr(adapter, "delayed", False))
            cfg.flatten_hhmm_et = _desk_flatten_time(cfg)
        if hasattr(venue, "symbol_map"):
            venue.symbol_map = {sym: _broker_symbol(cfg, sym) for sym in bot_symbols(cfg)}
        rules, mx, mm = rules_for_account(cfg.account, objective=cfg.objective)
        if signal and cfg.account.stage == "funded" and cfg.account.preset_key.startswith("alpha_standard"):
            rules = replace(rules, soft_daily_limit=rules.account_size * 0.02)      # Standard Qualified accounts gain a daily loss guard
        copier = None
        if cfg.copier and cfg.account.venue == "broker":
            from app.bots.copier import BotCopier
            copier = BotCopier.from_config(cfg, leader_adapter=adapter, restore=rt.state.get("copier"), symbol_map=dict(getattr(venue, "symbol_map", {}) or {}))
        fresh_run = not rt.state
        on_trade = None
        if cfg.account.venue == "broker":
            on_trade = lambda row: _quietly(learning.record_trade, cfg.id, row)       # noqa: E731
        eng = BotEngine(cfg, rt, trades, events, venue, sources, rules=rules, max_minis=mx, max_micros=mm,
                        arbiter=Arbiter.persistent(account_key(cfg.account)), copier=copier, on_trade=on_trade)
        if (signal or webhook) and fresh_run:
            _seed_desk_account(eng, cfg)
        if webhook:
            venue.on_log = lambda lvl, msg: eng._event(lvl, msg)
        eng.leg_gate = _leg_gate(eng, cfg, windows, history_matters=signal or webhook)
        if any(lg.entry_filters for lg in cfg.legs):
            eng.entry_filter = entry_filters.EntryFilters(live=True, windows=lambda s: _tail_days(windows.get(s), 45))
            entry_filters.refresh_cboe_in_background()
            for row in entry_filters.describe(cfg.legs):
                if not row["ok"]:
                    events.append({"t": now_iso(), "kind": "warn", "text": f"Entry filter data: {row['feed']} is {'missing' if row['last'] is None else 'old (last ' + row['last'] + ')'}. "
                                                                      f"No new entries on {', '.join(row['legs'])} until it is current."})
        if cfg.ai_reviewer and cfg.account.venue in ("demo", "paper", "signal"):      # never a broker or order webhook
            from app.ai.trading_desk.reviewer import attach_to_engine
            attach_to_engine(eng, cfg.ai_reviewer, lambda s: _tail_days(windows.get(s), 5))
        eng.ledger = signal_ledger.recorder(cfg.id)
        scored_at, faded = 0.0, set()
        eng.extra_slip = learning.extra_slip if signal else (lambda _s: 0.0)
        if copier is not None:
            copier.on_log = lambda lvl, msg: eng._event(lvl if lvl in ("info", "warn", "error") else "info", msg)
        reconcile(eng, venue)                       # a restart must not forget open positions or today's trades, and must trust the broker over its memory
        if cfg.account.venue == "broker":
            sync_account_floor(eng, cfg, events)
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
        rt.held, held_at = held_legs(cfg, windows), time.time()
        for line in rt.held:
            events.append({"t": now_iso(), "kind": "warn", "text": line})
        eng.no_entries_before = max((pd.Timestamp(w["timestamp"].iloc[-1]) for w in windows.values()), default=None)
        rt.data_status, rt.last_poll = "ok", now_iso()
        eng._event("info", "Live feed armed: " + ", ".join(f"{s} @ {t.isoformat()}" for s, t in last_t.items()))
        rt.message = "Running: watching for the next setup."
        _persist(bot_id, cfg, rt, trades, events)      # the pages show "armed" at once, not only after the first new bar
        outage_since: Optional[float] = None
        outage_flat = False
        alerts = TradeAlerts(cfg, eng, trades) if (cfg.account.venue == "broker" and cfg.alerts) else None
        last_fetch_minute: Optional[int] = None
        next_fetch = 0.0
        pushed = bool(getattr(adapter, "local_bars", False))       # TradingView alerts: bars can arrive late, repeated or several at once
        missing_syms: set = set()
        delay, was_delayed = 0, False
        while not stop.is_set() and rt.status == "running":
            now = time.time()
            if signal:
                try:
                    if signal_desk.settle_engine(eng):
                        _persist(bot_id, cfg, rt, trades, events)
                except Exception as e:  # noqa: BLE001
                    events.append({"t": now_iso(), "kind": "error", "text": f"booking your fill failed: {type(e).__name__}: {e}"})
            try:
                eng.on_clock(_wall_now())
            except Exception as e:  # noqa: BLE001
                events.append({"t": now_iso(), "kind": "error", "text": f"clock step failed: {type(e).__name__}: {e}"})
            if alerts is not None:
                alerts.check()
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
                            if sym not in missing_syms:                 # say it once per interruption, not on every poll
                                missing_syms.add(sym)
                                events.append({"t": now_iso(), "kind": "warn", "text": f"No new bars for {sym}: its legs wait until they arrive."})
                            continue
                        if sym in missing_syms:
                            missing_syms.discard(sym)
                            events.append({"t": now_iso(), "kind": "info", "text": f"{sym} bars are arriving again."})
                        if df is None or not len(df):
                            if sym == prim:
                                raise RuntimeError("the broker returned no bars")
                            continue
                        df = _utc_ts(df)
                        w = windows[sym]
                        cap = max(int(need_days * 1440) + 2000, 6000)
                        if pushed:
                            windows[sym] = merge_pushed_bars(w, df, cap)
                        else:
                            fresh_rows = df[df["timestamp"] > w["timestamp"].iloc[-1]]
                            if len(fresh_rows):       # most polls bring nothing new: do not copy the whole multi-day window for nothing
                                w = pd.concat([w, fresh_rows], ignore_index=True)
                                windows[sym] = w.iloc[-cap:].reset_index(drop=True)
                        new = df[df["timestamp"] > last_t[sym]]
                        for r in new.itertuples():
                            merged.setdefault(pd.Timestamp(r.timestamp), {})[sym] = (float(r.open), float(r.high), float(r.low), float(r.close))
                            last_t[sym] = pd.Timestamp(r.timestamp)
                    if outage_flat:
                        # data is back after a long outage: re-arm on the newest bar (the missed bars are history, never live orders), and rebuild the
                        # warm-up window when the gap is longer than one poll can refill
                        gap = now - (outage_since or now)
                        merged = {}
                        for sym in list(windows):
                            if gap > 3 * 3600:
                                try:
                                    w2 = _warm_window(adapter, cfg, sym, need_days, events)
                                    if w2 is not None:
                                        windows[sym] = w2
                                except Exception as e2:  # noqa: BLE001
                                    events.append({"t": now_iso(), "kind": "warn", "text": f"{sym}: warm-up rebuild after the outage failed: {e2}"})
                            last_t[sym] = pd.Timestamp(windows[sym]["timestamp"].iloc[-1])
                        eng._event("info", f"Price feed back after {gap:.0f}s: re-armed on the latest bar.")
                        rt.message = "Running."
                        outage_flat = False
                    outage_since = None
                    rt.data_status, rt.last_poll = "ok", now_iso()
                    last_fetch_minute = int(now // 60)
                    if rt.held and now - held_at > 900:          # more real days have built up since the warm-up
                        rt.held, held_at = held_legs(cfg, windows), now
                except Exception as e:  # noqa: BLE001
                    outage_since = outage_since or now
                    down = now - outage_since
                    rt.data_status = "stale" if down < cfg.max_data_outage_seconds else "down"
                    if int(down) // 30 != int(max(down - 5, 0)) // 30 or down < 6:
                        events.append({"t": now_iso(), "kind": "warn", "text": f"Data fetch failed ({down:.0f}s without bars): {e}"})
                    if down >= cfg.max_data_outage_seconds and not outage_flat:
                        held = eng.open_positions()
                        if cfg.halt_on_data_outage:
                            events.append({"t": now_iso(), "kind": "halt", "text": f"No price data for {down:.0f}s"
                                           + (" with a position open: flattening and halting." if held else ": halting.")})
                            eng._halt_all(f"Lost the price feed for {down:.0f} seconds.")
                            break
                        # Default: protect the account, then WAIT for the feed instead of ending the run. A bot that halts for good on a 5-minute
                        # outage needs a person to restart it; this one flattens (nothing is left open blind), keeps its broker-side stops, keeps
                        # polling, and re-arms on the newest bar when data returns (it never trades the bars it missed).
                        events.append({"t": now_iso(), "kind": "halt", "text": f"No price data for {down:.0f}s"
                                       + (": flattening every position and waiting for the feed to come back." if held else ": waiting for the feed to come back.")})
                        _flatten_for_outage(eng, f"price feed down {down:.0f}s")
                        outage_flat = True
                        rt.message = f"Price feed down since {down:.0f}s ago: flat, retrying. The bot re-arms on its own when data returns."
                    if down >= MAX_OUTAGE_WAIT_SECONDS:
                        eng._halt_all(f"The price feed has been down for {down / 3600:.1f} hours.")
                        break
                if pushed:
                    delay = int(getattr(adapter, "delay_seconds", lambda: 0)())
                    if signal:
                        venue.delay_seconds = delay
                    if bool(delay) != was_delayed and outage_since is None:
                        was_delayed = bool(delay)
                        eng._event("warn" if delay else "info",
                                   f"Prices are arriving about {round(delay / 60)} minutes late. Signals are still sent, marked DELAYED: check the live price "
                                   f"before you enter." if delay else "Prices are on time again.")
                        rt.message = "Running on DELAYED prices: check the live price before you enter." if delay else "Running."
                        _persist(bot_id, cfg, rt, trades, events)
                newest = max(merged) if merged else None
                for t in sorted(merged):
                    # A broker feed that answers again after a short failure returns every missed bar at once: those may exit, never enter.
                    if not pushed and (newest - t).total_seconds() > LATE_ENTRY_SECONDS and (eng.no_entries_before is None or t > eng.no_entries_before):
                        eng.no_entries_before = t
                    before = (len(trades), tuple(sorted((x.symbol, x.ticket) for x in eng.open_positions())))
                    if pushed:
                        hold_late_entry(eng, t, time.time(), delay)
                    eng.on_bars(t, merged[t])
                    if (len(trades), tuple(sorted((x.symbol, x.ticket) for x in eng.open_positions()))) != before:
                        _persist(bot_id, cfg, rt, trades, events)      # a fill or a close hits the database at once, not at the end of the poll
                    if alerts is not None:
                        alerts.check()
                    if rt.status != "running":
                        break
                if merged:
                    _persist(bot_id, cfg, rt, trades, events)
                if merged and time.time() - scored_at > 300:          # follow recorded signals to their outcome
                    scored_at = time.time()
                    _quietly(_score, cfg, eng, windows, trades, faded)
                if outage_since is not None:
                    next_fetch = time.time() + (15.0 if outage_flat else min(5.0, max(1.0, poll_seconds)))
                    if outage_flat:
                        _persist(bot_id, cfg, rt, trades, events)
                elif getattr(adapter, "local_bars", False):
                    next_fetch = time.time() + 1.0           # pushed bars sit in a local file: looking is free, and a ticket should be quick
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


class TradeAlerts:
    """"Auto trade AND tell me": a message for every position a broker bot opens or closes. Read-only: it can never place or change an order."""

    def __init__(self, cfg: BotConfig, eng, trades: list):
        self.cfg, self.eng, self.trades = cfg, eng, trades
        self._open = self._positions()
        self._done = {self._key(r) for r in trades}           # what happened before this start is old news

    @staticmethod
    def _key(row: dict) -> tuple:
        return (row.get("leg"), row.get("entry_time"), row.get("exit_time"))

    def _positions(self) -> dict:
        return {(p.symbol, p.leg, p.entry_time): p for p in self.eng.open_positions()}

    def _send(self, title: str, text: str) -> None:
        try:
            from app.web.notifications import send_alert
            send_alert(f"{self.cfg.name}: {title}", text)
        except Exception:  # noqa: BLE001 -- an alert channel problem must never stop the bot
            pass

    def check(self) -> None:
        now = self._positions()
        for k, p in now.items():
            if k not in self._open:
                self._send("BOT ENTERED", f"{'LONG' if p.direction > 0 else 'SHORT'} {p.qty} {p.kind} {p.symbol} at {p.entry_price:,.2f}, "
                                          f"stop {p.stop_price:,.2f}. Placed automatically: do not enter it again by hand.")
        self._open = now
        for row in self.trades[-20:]:
            k = self._key(row)
            if k not in self._done:
                self._done.add(k)
                self._send("BOT EXITED", f"{row.get('leg')}: {row.get('side')} closed at {row.get('exit')}, "
                                         f"P&L ${float(row.get('pnl') or 0):+,.2f} ({row.get('reason', '')}).")


def _quietly(fn, *args) -> None:
    try:
        fn(*args)
    except Exception:  # noqa: BLE001 -- bookkeeping must never stop a bot
        pass


DESK_FLATTEN_LEAD_MIN = 10        # a person needs time to act before the firm's flat-by time


def _desk_flatten_time(cfg: BotConfig) -> str:
    """The earlier of the bot's flat-by time and (the firm's flat-by time minus the lead), New York "HH:MM"."""
    best = cfg.flatten_hhmm_et
    try:
        from app.prop.presets import get_preset
        ct = get_preset(cfg.account.preset_key).flatten_time_ct
        if ct:
            h, m = (int(x) for x in ct.split(":"))
            et = (h + 1) * 60 + m - DESK_FLATTEN_LEAD_MIN
            best = min(best, f"{et // 60:02d}:{et % 60:02d}")
    except Exception:  # noqa: BLE001 -- no preset: the bot's own time
        pass
    return best


def _seed_desk_account(eng, cfg: BotConfig) -> None:
    """A new signal-desk run starts from the account as it really is: balance, loss floor and stage as typed in at setup."""
    a, r = eng.acct, eng.rules
    link = cfg.account
    bal = float(link.balance_at_start or r.account_size)
    a.balance = a.day_start = a.last_payout_balance = bal
    a.peak_equity = max(bal, a.start_balance)
    if r.profit_target < 1e11:
        lock = a.start_balance + r.lock_floor_offset
        a.floor = float(link.floor_at_start or min(bal - r.loss_limit, lock))
        a.eod_high = max(a.start_balance, a.floor + r.loss_limit)
    if link.stage == "funded":
        a.phase = "funded"
    eng._persist_state()


# Complete sessions of REAL 1-minute bars each shipped strategy needs before its signals equal the backtest's (measured by replaying the live
# warm-up against the full-history signals). Stub sessions made from hourly / daily bars do not count: they carry a day's range, not its minutes.
REAL_SESSIONS = {
    "ContextDriveLong_NQ_1m_v2": 15, "ContextDriveLongBracket_NQ_1m_v1": 15, "OpenDrive_NQ_5m_v1": 14, "TimeOfDayMomentum_NQ_1m_v1": 14,
    "ORB15Compression_NQ_1m_v1": 14, "ORB15Compression_ES_1m_v1": 14,
    # Ranks today's volatility against 120 sessions: on rebuilt (hourly) history it traded days the backtest skips.
    "PriorDayBreak_GC_1m_v1": 134,
}
REAL_SESSION_BARS = 312                                          # 80% of the 390 regular-hours minutes


def real_sessions(win: Optional[pd.DataFrame]) -> int:
    """Complete regular-hours 1-minute sessions BEFORE the newest bar's day."""
    if win is None or not len(win):
        return 0
    from app.bots.engine import ET
    rs = _rth_sessions(win)
    today = _utc(win["timestamp"].iloc[-1]).tz_convert(ET).strftime("%Y-%m-%d")
    return int(((rs["n"] >= REAL_SESSION_BARS) & (rs["day"] < today)).sum())


def held_legs(cfg: BotConfig, windows: dict) -> list:
    """One plain line per strategy that cannot signal yet for lack of real 1-minute history."""
    out = []
    for lg in cfg.legs:
        need = REAL_SESSIONS.get(Path(str(lg.strategy)).stem, 0)
        if need and lg.symbol in windows:
            got = real_sessions(windows[lg.symbol])
            if got < need:
                out.append(f"{lg.label}: not signalling. Needs {need} complete days of 1-minute bars to match its backtest, has {got}.")
    return out


def _leg_gate(eng, cfg: BotConfig, windows: dict, *, history_matters: bool):
    """label -> (size multiplier, reason). 0 = do not enter: on the signal desk a strategy without enough price history is not the strategy
    that was tested. Otherwise the multiplier is what the bot has learned from real results (never above 1)."""
    by_label = {lg.label: lg for lg in cfg.legs}

    def gate(label: str) -> tuple:
        lg = by_label[label]
        if history_matters:
            w = windows.get(lg.symbol)
            have = 0.0 if w is None or not len(w) else (w["timestamp"].iloc[-1] - w["timestamp"].iloc[0]).total_seconds() / 86400.0
            if have + 1 < lg.lookback_days * 0.6:
                return 0.0, f"waiting for price history ({have:.0f} of {lg.lookback_days} days)"
        need = REAL_SESSIONS.get(Path(str(lg.strategy)).stem, 0)
        if need:
            got = real_sessions(windows.get(lg.symbol))
            if got < need:
                return 0.0, f"held: needs {need} complete days of 1-minute bars to match its backtest, has {got}"
        try:
            return learning.leg_multiplier(label)
        except Exception:  # noqa: BLE001
            return 1.0, ""

    return gate


def sync_account_floor(eng, cfg: BotConfig, events: list) -> None:
    """Start a live run from the account's REAL loss floor, not the fresh-account one (size - loss limit).

    The prop firm's trailing floor is not readable over the broker API. Two sources, the higher wins (a floor that is too high only stops the bot early;
    one that is too low lets it trade past the real liquidation level):
      * ``cfg.account.floor_at_start``: the liquidation threshold the user copied from the prop firm's dashboard;
      * a lower bound from the broker balance: the end-of-day trailing floor is at least (balance - loss limit), capped at the lock level.
    The trailing high (``eod_high``) is lifted to match, so the floor keeps trailing from there."""
    a, rules = eng.acct, eng.rules
    if rules.profit_target >= 1e11 or float(rules.loss_limit) <= 0:
        return                                                   # a rule-free account has no floor
    try:
        if eng.venue.supports_sync:
            eng.venue.sync_state(a)
    except Exception:  # noqa: BLE001
        pass
    lock = float(a.start_balance) + float(getattr(rules, "lock_floor_offset", 0.0) or 0.0)
    old = float(a.floor)
    cands = [old]
    derived = min(float(a.balance) - float(rules.loss_limit), lock)
    cands.append(derived)
    user = float(getattr(cfg.account, "floor_at_start", 0.0) or 0.0)
    if user > 0:
        cands.append(user)
    new = max(cands)
    if new > old + 1e-6:
        a.floor = new
        if new < lock:
            a.eod_high = max(float(a.eod_high), new + float(rules.loss_limit))
        src = "the floor you entered" if user > 0 and new == user else "the broker balance"
        events.append({"t": now_iso(), "kind": "info", "text": f"Loss floor set to ${new:,.2f} from {src} (was ${old:,.2f}); the bot stops before it, never after."})
    if float(a.balance) <= a.floor:
        events.append({"t": now_iso(), "kind": "warn", "text": f"The balance ${a.balance:,.2f} is at or below the loss floor ${a.floor:,.2f}: no trade will be taken."})
    eng._persist_state()


MAX_OUTAGE_WAIT_SECONDS = 6 * 3600     # a feed that stays down this long ends the run (flattened, halted): something is wrong beyond a network blip


def _flatten_for_outage(eng, reason: str) -> None:
    """Close every position (and every follower's) and drop pending entries, WITHOUT halting: the run continues once data returns."""
    now = pd.Timestamp.now(tz="UTC")
    for ln in eng.lanes.values():
        eng._drop_pending(ln)
        if ln.pos is not None:
            eng._lane = ln
            eng._close_position(ln.last_price or float(eng.rt.last_price), now, reason)
    if eng.copier is not None:
        eng.copier.flatten_all(reason)
    if any(ln.pos is not None for ln in eng.lanes.values()):
        try:
            eng.venue.flatten_all()
        except Exception:  # noqa: BLE001 -- the broker-side stops still protect what could not be closed
            pass
    eng._persist_state()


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
            if cfg.account.venue == "traderspost":
                ok = live_enabled() if callable(live_enabled) else _live_enabled_default()
                if not ok:
                    raise RuntimeError("Deploy Live is not enabled, so the bot was not resumed.")
                r = start_feed(bid, desk_feed(cfg, adapter_builder), live_ok=True, poll_seconds=float(res.get("poll_seconds", 5.0)))
                if not r.get("ok"):
                    raise RuntimeError(r.get("message", ""))
                out[bid] = "resumed"
                continue
            if cfg.account.venue == "signal":
                adapter = desk_feed(cfg, adapter_builder)
                r = start_feed(bid, adapter, live_ok=False, poll_seconds=float(res.get("poll_seconds", 5.0)))
                if not r.get("ok"):
                    raise RuntimeError(r.get("message", ""))
                out[bid] = "resumed"
                continue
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


def desk_feed(cfg: BotConfig, adapter_builder=None):
    """The read-only price source of a signal-desk bot: pushed bars, a saved broker account used for data only, or free delayed data (practice)."""
    from app.bots.price_push import PushFeed
    if cfg.account.feed == "delayed":
        from app.bots.free_feed import DelayedFeed
        return DelayedFeed()
    if not cfg.account.feed or cfg.account.feed == "push":
        return PushFeed()
    return (adapter_builder or _default_adapter_builder)(cfg.account.feed)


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
