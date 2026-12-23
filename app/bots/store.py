"""Persistence for Trading Bots: SQLite (WAL, one file under data/config/trading_bots.sqlite), thread-safe.

A restart must not forget an open position, a pending order or the day's trades, so every mutation is committed to disk in one transaction:

    bots(id, config, runtime, updated)       runtime carries the open position, the pending order, the day's trade count and realised P&L
    trades(bot_id, seq, body)                the closed-trade ledger (last MAX_TRADES kept)
    events(bot_id, seq, body)                the activity log (last MAX_EVENTS kept)
    day_ledger(account_key, day, ...)        the shared per-account, per-day counters used by the risk arbiter (app/bots/arbiter.py)

The public API is unchanged from the old JSON store (a record is still {config, runtime, trades, events}); an existing trading_bots.json is imported
once and renamed ``.migrated``. The three shipped presets are seeded on first load and can be reset to their calibrated defaults at any time."""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Optional

from app.bots.models import BotConfig, BotRuntime, now_iso
from app.data.storage import get_app_base_dir

MAX_TRADES = 5000
MAX_EVENTS = 300
_FILE = "trading_bots.sqlite"
_LEGACY = "trading_bots.json"
_LOCK = threading.RLock()
_GEN = 0                    # bumped by every write made by this process (with the file stamps it tells the read cache when to reload)
_READ_CACHE: dict = {}      # database path -> (stamp, [records]) for the read-only API used by the web page


def _dir() -> Path:
    d = get_app_base_dir() / "data" / "config"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _path() -> Path:
    return _dir() / _FILE


_SCHEMA = """
CREATE TABLE IF NOT EXISTS bots(id TEXT PRIMARY KEY, config TEXT NOT NULL, runtime TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS trades(bot_id TEXT NOT NULL, seq INTEGER NOT NULL, body TEXT NOT NULL, PRIMARY KEY(bot_id, seq));
CREATE TABLE IF NOT EXISTS events(bot_id TEXT NOT NULL, seq INTEGER NOT NULL, body TEXT NOT NULL, PRIMARY KEY(bot_id, seq));
CREATE TABLE IF NOT EXISTS day_ledger(account_key TEXT NOT NULL, day TEXT NOT NULL, trades INTEGER NOT NULL DEFAULT 0,
    realised REAL NOT NULL DEFAULT 0, PRIMARY KEY(account_key, day));
CREATE TABLE IF NOT EXISTS arbiter_positions(account_key TEXT NOT NULL, bot_id TEXT NOT NULL, leg TEXT NOT NULL, symbol TEXT NOT NULL,
    direction INTEGER NOT NULL, qty REAL NOT NULL, risk_dollars REAL NOT NULL, opened TEXT NOT NULL, PRIMARY KEY(account_key, bot_id, leg));
CREATE TABLE IF NOT EXISTS tickets(id TEXT PRIMARY KEY, bot_id TEXT NOT NULL, status TEXT NOT NULL, created TEXT NOT NULL, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS tickets_by_bot ON tickets(bot_id, created);
CREATE TABLE IF NOT EXISTS learning(key TEXT PRIMARY KEY, leg TEXT NOT NULL, symbol TEXT NOT NULL, r REAL, slip REAL, at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS learning_by_leg ON learning(leg, at);
"""


def connect() -> sqlite3.Connection:
    """A new connection (cheap) to the bots database, schema ensured. Callers use it as a context manager so a mutation commits atomically."""
    cx = sqlite3.connect(str(_path()), timeout=30, isolation_level=None)
    cx.row_factory = sqlite3.Row
    cx.execute("PRAGMA journal_mode=WAL")
    cx.execute("PRAGMA synchronous=NORMAL")
    cx.executescript(_SCHEMA)
    return cx


class _Tx:
    def __init__(self):
        self.cx = connect()

    def __enter__(self):
        self.cx.execute("BEGIN IMMEDIATE")
        return self.cx

    def __exit__(self, et, ev, tb):
        try:
            self.cx.execute("ROLLBACK" if et else "COMMIT")
        finally:
            self.cx.close()
        return False


def _migrate_legacy(cx: sqlite3.Connection) -> None:
    legacy = _dir() / _LEGACY
    if not legacy.exists() or cx.execute("SELECT 1 FROM bots LIMIT 1").fetchone():
        return
    try:
        d = json.loads(legacy.read_text(encoding="utf-8"))
        for rec in (d.get("bots") or {}).values():
            _put(cx, rec)
        legacy.replace(legacy.with_suffix(".json.migrated"))
    except Exception:  # noqa: BLE001 - a corrupt legacy file must never stop the app; presets are seeded instead
        pass


def _put(cx: sqlite3.Connection, rec: dict) -> None:
    global _GEN
    _GEN += 1
    bid = rec["config"]["id"]
    trades = rec.get("trades", [])[-MAX_TRADES:]
    events = rec.get("events", [])[-MAX_EVENTS:]
    cx.execute("INSERT OR REPLACE INTO bots(id, config, runtime, updated) VALUES(?,?,?,?)",
               (bid, json.dumps(rec["config"]), json.dumps(rec.get("runtime") or {}), now_iso()))
    for table, rows in (("trades", trades), ("events", events)):
        cx.execute(f"DELETE FROM {table} WHERE bot_id=?", (bid,))
        cx.executemany(f"INSERT INTO {table}(bot_id, seq, body) VALUES(?,?,?)", [(bid, i, json.dumps(r)) for i, r in enumerate(rows)])


def _rec(cx: sqlite3.Connection, row: sqlite3.Row) -> dict:
    bid = row["id"]
    return {"config": json.loads(row["config"]), "runtime": json.loads(row["runtime"]),
            "trades": [json.loads(r["body"]) for r in cx.execute("SELECT body FROM trades WHERE bot_id=? ORDER BY seq", (bid,))],
            "events": [json.loads(r["body"]) for r in cx.execute("SELECT body FROM events WHERE bot_id=? ORDER BY seq", (bid,))]}


def _seed(cx: sqlite3.Connection) -> None:
    from app.bots.presets import preset_configs
    _migrate_legacy(cx)
    have = {r["id"]: r for r in cx.execute("SELECT id, config, runtime FROM bots")}
    for cfg in preset_configs():
        if cfg.id not in have:
            _put(cx, {"config": cfg.to_dict(), "runtime": BotRuntime().to_dict(), "trades": [], "events": []})
            continue
        # A shipped bot whose recipe changed (a newer preset_rev) replaces an OLDER, idle copy: its history belongs to the old recipe, so the copy starts clean.
        try:
            old_cfg, old_rt = json.loads(have[cfg.id]["config"]), json.loads(have[cfg.id]["runtime"] or "{}")
        except Exception:  # noqa: BLE001 -- a corrupt row is left for the user to reset
            continue
        if int(old_cfg.get("preset_rev", 0) or 0) < int(cfg.preset_rev) and old_cfg.get("preset_key") == cfg.preset_key \
                and (old_rt.get("status") or "stopped") in ("stopped", "complete", "halted"):
            new_cfg = cfg.to_dict()
            # the user's own wiring survives a recipe update: the account the bot trades (a connected broker account, its loss floor) and its followers
            if isinstance(old_cfg.get("account"), dict) and old_cfg["account"].get("venue") in ("broker", "signal", "traderspost"):
                new_cfg["account"] = {**new_cfg["account"], **old_cfg["account"]}
            if old_cfg.get("copier"):
                new_cfg["copier"] = old_cfg["copier"]
            rec = {"config": new_cfg, "runtime": BotRuntime().to_dict(), "trades": [],
                   "events": [{"t": now_iso(), "kind": "info", "text": f"{cfg.name} was updated to the newest recipe (revision {cfg.preset_rev}); its earlier run history was cleared."}]}
            _put(cx, rec)


def _open() -> sqlite3.Connection:
    cx = connect()
    _seed(cx)
    return cx


def list_bots() -> list[dict]:
    with _LOCK:
        cx = _open()
        try:
            rows = [_rec(cx, r) for r in cx.execute("SELECT * FROM bots")]
        finally:
            cx.close()
        order = {"A": 0, "B": 1, "NET": 2}
        rows.sort(key=lambda r: (0 if r["config"].get("preset_key") else 1, order.get(r["config"].get("objective"), 9), r["config"].get("created_at", "")))
        return rows


def get_bot(bot_id: str) -> Optional[dict]:
    with _LOCK:
        cx = _open()
        try:
            row = cx.execute("SELECT * FROM bots WHERE id=?", (bot_id,)).fetchone()
            return _rec(cx, row) if row else None
        finally:
            cx.close()


def save_bot(rec: dict) -> None:
    with _LOCK:
        _open().close()
        with _Tx() as cx:
            _put(cx, rec)


def update_bot(bot_id: str, fn) -> Optional[dict]:
    """Read-modify-write in one transaction: ``fn(rec)`` mutates the record in place; the result is on disk before this returns."""
    with _LOCK:
        _open().close()
        with _Tx() as cx:
            row = cx.execute("SELECT * FROM bots WHERE id=?", (bot_id,)).fetchone()
            if row is None:
                return None
            rec = _rec(cx, row)
            fn(rec)
            rec["trades"] = rec.get("trades", [])[-MAX_TRADES:]
            rec["events"] = rec.get("events", [])[-MAX_EVENTS:]
            _put(cx, rec)
            return rec


def add_event(rec: dict, kind: str, text: str, time: str = "") -> None:
    rec.setdefault("events", []).append({"t": time or now_iso(), "kind": kind, "text": text})


def save_progress(bot_id: str, runtime: dict, trades: list, events: list, *, new_trades: int) -> None:
    """Persist a running bot's progress WITHOUT reading it back: the runtime row, the ``new_trades`` newest trades appended, the (short) activity log.

    ``trades`` is the runner's in-memory ledger (the newest MAX_TRADES). The old path re-read every stored trade and re-wrote all of them at every
    save; this writes only what changed. If the stored ledger is not exactly the one these trades extend (a trimmed ledger, a reset, another writer)
    the whole ledger is written instead, so the result is always the same as ``update_bot`` would have produced."""
    global _GEN
    with _LOCK:                       # no seeding here: this is the hot path of a running bot, and the bot's row already exists
        with _Tx() as cx:
            if cx.execute("SELECT 1 FROM bots WHERE id=?", (bot_id,)).fetchone() is None:
                return
            _GEN += 1
            trades = trades[-MAX_TRADES:]
            events = events[-MAX_EVENTS:]
            cx.execute("UPDATE bots SET runtime=?, updated=? WHERE id=?", (json.dumps(runtime), now_iso(), bot_id))
            last = cx.execute("SELECT MAX(seq) AS m, COUNT(*) AS n FROM trades WHERE bot_id=?", (bot_id,)).fetchone()
            stored_last = -1 if last["m"] is None else int(last["m"])
            n_new = max(0, min(int(new_trades), len(trades)))
            if n_new == 0 and stored_last == len(trades) - 1 and int(last["n"]) == len(trades):
                pass                                                         # nothing new in the ledger
            elif stored_last == len(trades) - n_new - 1 and int(last["n"]) == stored_last + 1 and len(trades) < MAX_TRADES:
                base = len(trades) - n_new
                cx.executemany("INSERT INTO trades(bot_id, seq, body) VALUES(?,?,?)", [(bot_id, base + i, json.dumps(r)) for i, r in enumerate(trades[base:])])
            else:
                cx.execute("DELETE FROM trades WHERE bot_id=?", (bot_id,))
                cx.executemany("INSERT INTO trades(bot_id, seq, body) VALUES(?,?,?)", [(bot_id, i, json.dumps(r)) for i, r in enumerate(trades)])
            cx.execute("DELETE FROM events WHERE bot_id=?", (bot_id,))
            cx.executemany("INSERT INTO events(bot_id, seq, body) VALUES(?,?,?)", [(bot_id, i, json.dumps(r)) for i, r in enumerate(events)])


def _stamp() -> tuple:
    """Cheap change detector for the database: this process's write counter plus the size / mtime of the file and its WAL (another process's write shows there)."""
    base = _path()
    parts = [_GEN]
    for suffix in ("", "-wal"):
        try:
            st = Path(str(base) + suffix).stat()
            parts.append((st.st_mtime_ns, st.st_size))
        except OSError:
            parts.append(None)
    return tuple(parts)


def read_bots() -> list[dict]:
    """READ-ONLY view of every bot, cached until the database changes. The web page polls every few seconds; with nothing running this costs two
    ``stat`` calls instead of parsing every bot's trade ledger each time. The records are shared: callers must not modify them (use ``list_bots``)."""
    with _LOCK:
        key = str(_path())
        stamp = _stamp()
        hit = _READ_CACHE.get(key)
        if hit is not None and hit[0] == stamp:
            return hit[1]
        rows = list_bots()
        _READ_CACHE.clear()                       # one database at a time (a test with its own folder must not see another's)
        _READ_CACHE[key] = (_stamp(), rows)
        return rows


def read_bot(bot_id: str) -> Optional[dict]:
    """READ-ONLY view of one bot (see ``read_bots``)."""
    return next((r for r in read_bots() if r["config"].get("id") == bot_id), None)


def create_bot(cfg: BotConfig) -> dict:
    with _LOCK:
        _open().close()
        rec = {"config": cfg.to_dict(), "runtime": BotRuntime().to_dict(), "trades": [], "events": []}
        with _Tx() as cx:
            _put(cx, rec)
        return rec


def delete_bot(bot_id: str) -> bool:
    """Custom bots can be deleted; the three shipped presets can only be reset (they are re-seeded)."""
    with _LOCK:
        _open().close()
        with _Tx() as cx:
            row = cx.execute("SELECT config FROM bots WHERE id=?", (bot_id,)).fetchone()
            if row is None or json.loads(row["config"]).get("preset_key"):
                return False
            for t in ("bots", "trades", "events"):
                cx.execute(f"DELETE FROM {t} WHERE {'id' if t == 'bots' else 'bot_id'}=?", (bot_id,))
            cx.execute("DELETE FROM arbiter_positions WHERE bot_id=?", (bot_id,))
            cx.execute("DELETE FROM tickets WHERE bot_id=?", (bot_id,))
            return True


def reset_bot(bot_id: str, *, keep_config: bool = True) -> Optional[dict]:
    """Clear trades/runtime/events (a fresh run). With keep_config=False a preset also returns to its shipped calibration."""
    from app.bots.presets import preset_configs
    with _LOCK:
        _open().close()
        with _Tx() as cx:
            row = cx.execute("SELECT config FROM bots WHERE id=?", (bot_id,)).fetchone()
            if row is None:
                return None
            cfg = json.loads(row["config"])
            if not keep_config and cfg.get("preset_key"):
                fresh = next((c for c in preset_configs() if c.id == bot_id), None)
                if fresh is not None:
                    cfg = fresh.to_dict()
            rec = {"config": cfg, "runtime": BotRuntime().to_dict(), "trades": [], "events": []}
            _put(cx, rec)
            cx.execute("DELETE FROM arbiter_positions WHERE bot_id=?", (bot_id,))
            cx.execute("DELETE FROM tickets WHERE bot_id=?", (bot_id,))
            return rec
