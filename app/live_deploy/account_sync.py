"""
Live sync of every saved broker account: balance, equity, open positions and working orders, read from the platform.

Read only -- nothing here can send, change or cancel an order. One adapter is kept per account so a refresh does not sign in again
(platforms rate-limit logins), and it is rebuilt when the saved credentials change or a read fails. Accounts are read in parallel,
except MT4/MT5: the MetaTrader terminal holds ONE login at a time, so switching it while a bot or forward test is using it would
move that session to another account. Those accounts are skipped while ``terminal_busy`` is true and read one at a time otherwise.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Iterable, Optional

from app.live_deploy.broker_registry import build_adapter
from app.live_deploy.live_settings import LiveAccount, normalize_platform

MIN_REFRESH_SECONDS = 10.0          # a page refresh inside this window gets the previous reading instead of hitting the platform again


def _fingerprint(account: LiveAccount) -> str:
    raw = json.dumps([account.platform, account.login, account.password, account.server, account.terminal_path,
                      account.firm_name, sorted((account.extra_credentials or {}).items())], default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class AccountSync:
    def __init__(self, adapter_factory: Callable = build_adapter):
        self._factory = adapter_factory
        self._adapters: dict = {}       # account id -> (fingerprint, adapter)
        self._last: dict = {}           # account id -> (fingerprint, snapshot)
        self._locks: dict = {}
        self._guard = threading.Lock()
        self._terminal_lock = threading.Lock()

    def _lock_for(self, account_id: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(account_id, threading.Lock())

    def forget(self, account_id: str) -> None:
        with self._guard:
            entry = self._adapters.pop(account_id, None)
            self._last.pop(account_id, None)
        if entry is not None:
            try:
                entry[1].disconnect()
            except Exception:  # noqa: BLE001
                pass

    def snapshot(self, account: LiveAccount, *, terminal_busy: bool = False, force: bool = False) -> dict:
        aid = str(account.id or "")
        platform = normalize_platform(account.platform)
        base = {"id": aid, "nickname": account.nickname, "firm": account.firm_name, "platform": platform, "ok": False,
                "balance": None, "equity": None, "open_pnl": None, "currency": None, "positions": [], "orders": [],
                "message": "", "synced_at": None}
        if platform == "MT4/MT5" and terminal_busy:
            return {**base, "message": "Not read while a bot or forward test is using the MetaTrader terminal."}
        fp = _fingerprint(account)
        with self._lock_for(aid):
            prev = self._last.get(aid)
            if prev and prev[0] == fp and not force and time.time() - (prev[1].get("synced_at") or 0) < MIN_REFRESH_SECONDS:
                return prev[1]
            if platform == "MT4/MT5":
                with self._terminal_lock:
                    out = self._read(account, fp, base, fresh=True)
            else:
                out = self._read(account, fp, base)
            self._last[aid] = (fp, out)
            return out

    def _read(self, account: LiveAccount, fp: str, base: dict, fresh: bool = False) -> dict:
        aid = base["id"]
        cached = self._adapters.get(aid)
        adapter = cached[1] if cached and cached[0] == fp and not fresh else None
        try:
            for attempt in (0, 1):
                if adapter is None:
                    adapter = self._factory(account)
                    res = adapter.connect()
                    if not res.ok:
                        self._adapters.pop(aid, None)
                        return {**base, "message": res.message, "synced_at": time.time()}
                    self._adapters[aid] = (fp, adapter)
                    just_connected = True
                else:
                    just_connected = False
                try:
                    summary = adapter.account_summary()
                    if summary is None:
                        raise RuntimeError("the platform did not return the account")
                    positions = adapter.get_open_positions_strict()
                    orders = adapter.get_pending_orders()
                    break
                except Exception:
                    self._adapters.pop(aid, None)
                    adapter = None
                    if just_connected or attempt:
                        raise
            balance, equity = summary.get("balance"), summary.get("equity")
            return {**base, "ok": True, "balance": balance, "equity": equity,
                    "open_pnl": (equity - balance) if equity is not None and balance is not None else None,
                    "currency": summary.get("currency") or "USD",
                    "positions": [{"symbol": p.symbol, "side": "long" if p.direction > 0 else "short", "volume": p.volume,
                                   "open_price": p.open_price, "sl": p.sl or None, "tp": p.tp or None, "profit": p.profit} for p in positions],
                    "orders": [{"symbol": o.symbol, "side": "buy" if o.direction > 0 else "sell", "volume": o.volume, "type": o.order_type,
                                "price": o.price or None, "stop_price": o.stop_price or None} for o in orders],
                    "message": "Synced.", "synced_at": time.time()}
        except Exception as exc:  # noqa: BLE001
            return {**base, "message": f"Could not read the account: {exc}", "synced_at": time.time()}
        finally:
            if fresh:                                   # MT5: release the single terminal login
                entry = self._adapters.pop(aid, None)
                if entry is not None:
                    try:
                        entry[1].disconnect()
                    except Exception:  # noqa: BLE001
                        pass

    def sync_all(self, accounts: Iterable[LiveAccount], *, terminal_busy: bool = False, force: bool = False) -> list[dict]:
        accounts = [a for a in accounts if a.is_usable]
        if not accounts:
            return []
        with ThreadPoolExecutor(max_workers=min(6, len(accounts))) as pool:
            return list(pool.map(lambda a: self.snapshot(a, terminal_busy=terminal_busy, force=force), accounts))


SYNC = AccountSync()
