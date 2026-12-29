"""
ProjectX Gateway (TopstepX) adapter -- READ ONLY: login, accounts, balance, open positions, working orders and price bars.

Sign-in is a user name plus an API key created in the TopstepX platform (Settings -> API; Topstep sells API access as a monthly
subscription). Request shapes follow the published Gateway API reference (gateway.docs.projectx.com):

    POST /api/Auth/loginKey          {userName, apiKey} -> {token}   (token lives 24 h; a failed login is still HTTP 200)
    POST /api/Account/search         {onlyActiveAccounts} -> accounts[{id, name, balance, canTrade}]
    POST /api/Contract/search        {searchText, live}   -> contracts[{id, name, tickSize, tickValue, activeContract}]
    POST /api/Position/searchOpen    {accountId}          -> positions[{id, contractId, type (1 long, 2 short), size, averagePrice}]
    POST /api/Order/searchOpen       {accountId}          -> orders[{id, contractId, type, side, size, limitPrice, stopPrice}]
    POST /api/History/retrieveBars   {contractId, live, startTime, endTime, unit, unitNumber, limit, includePartialBar}

Why read only: brackets on this API are only accepted when the account is set to "Auto OCO Brackets", and in the other mode an order
carrying them is still created while the call reports an error. Without a real account to prove the order path on, sending orders from
this adapter could leave a position without a stop. Every order method therefore refuses.

Not exercised against a live account by this project; the tests drive it against a fake server with the documented shapes.
"""
from __future__ import annotations

import time
from typing import Optional

import pandas as pd
import requests

from app.live_deploy.broker_base import BrokerAdapter, ConnectionResult, OpenPosition, OrderResult, PendingOrder

BASE_URL = "https://api.topstepx.com"
READ_ONLY_REASON = ("The TopstepX (ProjectX) connection is read only: it shows balances, positions, orders and prices. "
                    "T58 sends no orders through it.")
_TOKEN_SECONDS = 23 * 60 * 60
_UNITS = {1: (2, 1), 5: (2, 5), 15: (2, 15), 30: (2, 30), 60: (3, 1), 240: (3, 4), 1440: (4, 1)}
_LOGIN_ERRORS = {3: "the user name or API key is wrong", 7: "required agreements are not signed in TopstepX",
                 9: "no active API subscription", 10: "API key sign-in is disabled for this user"}


class ProjectXBrokerAdapter(BrokerAdapter):
    platform_name = "ProjectX"
    read_only = True
    supports_bars = True
    supports_broker_stops = False

    def __init__(self, username: str, api_key: str, account_id: str | None = None, base_url: str = BASE_URL):
        self.username = username
        self.api_key = api_key
        self.base_url = (base_url or BASE_URL).rstrip("/")
        self._pick = str(account_id or "").strip()
        self.account_id: int | None = None
        self.account_name: str | None = None
        self.token: str | None = None
        self._token_at = 0.0
        self._session = requests.Session()
        self._contracts: dict = {}          # symbol root -> (contract dict, fetched at)
        self._names: dict = {}              # contract id -> short name

    # ------------------------------------------------------------------ http
    def _login(self) -> Optional[str]:
        """None on success, else the reason."""
        try:
            r = self._session.post(f"{self.base_url}/api/Auth/loginKey", json={"userName": self.username, "apiKey": self.api_key}, timeout=15)
            d = r.json()
        except Exception as exc:  # noqa: BLE001
            return f"request failed: {exc}"
        if not isinstance(d, dict) or not d.get("success") or not d.get("token"):
            code = d.get("errorCode") if isinstance(d, dict) else None
            return _LOGIN_ERRORS.get(code) or (isinstance(d, dict) and d.get("errorMessage")) or f"HTTP {r.status_code}, error code {code}"
        self.token, self._token_at = d["token"], time.time()
        self._session.headers.update({"Authorization": f"Bearer {self.token}"})
        return None

    def _call(self, path: str, body: dict, timeout: float = 20) -> dict:
        """POST ``path``; signs in again once on an expired token. Raises when the read failed, so an outage never looks like "flat"."""
        if not self.token:
            raise RuntimeError("ProjectX is not connected")
        if time.time() - self._token_at > _TOKEN_SECONDS:
            self._login()
        for attempt in (0, 1):
            r = self._session.post(f"{self.base_url}{path}", json=body, timeout=timeout)
            if r.status_code == 401 and attempt == 0 and self._login() is None:
                continue
            break
        if r.status_code >= 400:
            raise RuntimeError(f"ProjectX {path} failed (HTTP {r.status_code})")
        d = r.json()
        if not isinstance(d, dict) or not d.get("success", False):
            raise RuntimeError(f"ProjectX {path} failed: {d.get('errorMessage') if isinstance(d, dict) else d}")
        return d

    # ------------------------------------------------------------------ session
    def list_accounts(self) -> list[dict]:
        rows = self._call("/api/Account/search", {"onlyActiveAccounts": True}).get("accounts") or []
        return [{"id": str(a.get("id")), "name": str(a.get("name") or a.get("id")), "balance": a.get("balance")} for a in rows]

    def connect(self) -> ConnectionResult:
        why = self._login()
        if why:
            return ConnectionResult(ok=False, message=f"TopstepX login rejected: {why}.")
        try:
            accounts = self.list_accounts()
        except Exception as exc:  # noqa: BLE001
            return ConnectionResult(ok=False, message=f"Signed in, but the account list could not be read: {exc}")
        if not accounts:
            return ConnectionResult(ok=False, message="Signed in, but this user has no active accounts.")
        chosen = accounts[0]
        if self._pick:
            chosen = next((a for a in accounts if self._pick.lower() in (a["id"].lower(), a["name"].lower())), None)
            if chosen is None:
                listing = ", ".join(f"{a['name']} (id {a['id']})" for a in accounts)
                return ConnectionResult(ok=False, message=f"This login has no account '{self._pick}'. Accounts on the login: {listing}.")
        self.account_id, self.account_name = int(chosen["id"]), chosen["name"]
        return ConnectionResult(ok=True, message="Connected (read only).", account_login=str(self.account_id), account_server="TopstepX",
                                balance=chosen.get("balance"), equity=chosen.get("balance"), currency="USD")

    def disconnect(self) -> None:
        self.token = None
        self._session.headers.pop("Authorization", None)

    def is_alive(self) -> bool:
        try:
            return self.account_summary() is not None
        except Exception:  # noqa: BLE001
            return False

    def account_summary(self) -> Optional[dict]:
        if not self.token or self.account_id is None:
            return None
        try:
            acct = next((a for a in self.list_accounts() if a["id"] == str(self.account_id)), None)
        except Exception:  # noqa: BLE001
            return None
        if acct is None:
            return None
        # The API reports the account balance only; open P&L is not part of it, so equity is left equal to balance.
        return {"login": self.account_id, "server": "TopstepX", "balance": acct.get("balance"), "equity": acct.get("balance"), "currency": "USD"}

    # ------------------------------------------------------------------ contracts and bars
    def _contract(self, symbol: str) -> dict:
        sym = str(symbol or "").strip().upper().lstrip("@")
        hit = self._contracts.get(sym)
        if hit and time.time() - hit[1] < 1800:
            return hit[0]
        from app.live_deploy.broker_tradovate import contract_root, is_contract_of, parse_contract
        root = contract_root(sym)
        rows = self._call("/api/Contract/search", {"live": False, "searchText": root}).get("contracts") or []
        if parse_contract(sym):
            match = [c for c in rows if str(c.get("name", "")).upper() == sym]
        else:
            match = [c for c in rows if is_contract_of(str(c.get("name", "")), root) and c.get("activeContract", True)]
        if not match:
            raise ValueError(f"No active '{sym}' futures contract found on TopstepX.")
        c = match[0]
        self._contracts[sym] = (c, time.time())
        self._names[c["id"]] = str(c.get("name"))
        return c

    def resolve_symbol(self, symbol: str) -> str:
        try:
            return str(self._contract(symbol).get("name") or symbol)
        except Exception:  # noqa: BLE001
            return str(symbol or "").strip().upper()

    def tick_size(self, symbol: str) -> float:
        try:
            return float(self._contract(symbol).get("tickSize") or 0.0)
        except Exception:  # noqa: BLE001
            return 0.0

    def fetch_completed_bars(self, symbol: str, timeframe_minutes: int, count: int) -> pd.DataFrame:
        if timeframe_minutes not in _UNITS:
            raise ValueError(f"Unsupported timeframe: {timeframe_minutes} minutes. Supported: {sorted(_UNITS)}.")
        unit, number = _UNITS[timeframe_minutes]
        contract = self._contract(symbol)
        count = max(int(count), 1)
        cols = ["timestamp", "open", "high", "low", "close", "volume"]
        end = pd.Timestamp.now(tz="UTC")
        start = end - pd.Timedelta(minutes=timeframe_minutes * count * 2 + 3 * 24 * 60)      # covers weekends and the daily break
        rows: list = []
        upto = end
        while len(rows) < count:
            page = self._call("/api/History/retrieveBars", {
                "contractId": contract["id"], "live": False, "startTime": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "endTime": upto.strftime("%Y-%m-%dT%H:%M:%SZ"), "unit": unit, "unitNumber": number,
                "limit": min(count - len(rows), 20000), "includePartialBar": False,
            }, timeout=30).get("bars") or []
            if not page:
                break
            rows.extend(page)
            oldest = min(pd.Timestamp(b["t"]) for b in page)
            oldest = oldest.tz_localize("UTC") if oldest.tzinfo is None else oldest.tz_convert("UTC")
            if oldest <= start or oldest >= upto:
                break
            upto = oldest - pd.Timedelta(seconds=1)
        if not rows:
            return pd.DataFrame(columns=cols)
        df = pd.DataFrame([{"timestamp": pd.to_datetime(b["t"], utc=True), "open": float(b["o"]), "high": float(b["h"]), "low": float(b["l"]),
                            "close": float(b["c"]), "volume": float(b.get("v", 0) or 0)} for b in rows])
        return df.drop_duplicates("timestamp").sort_values("timestamp").tail(count).reset_index(drop=True)

    # ------------------------------------------------------------------ positions and orders
    def _name(self, contract_id: str) -> str:
        if contract_id in self._names:
            return self._names[contract_id]
        # "CON.F.US.MNQ.H27" -> "MNQH7"
        parts = str(contract_id).split(".")
        if len(parts) >= 2 and len(parts[-1]) == 3:
            return f"{parts[-2]}{parts[-1][0]}{parts[-1][2]}"
        return str(contract_id)

    def get_open_positions(self, symbol: Optional[str] = None) -> list[OpenPosition]:
        try:
            return self.get_open_positions_strict(symbol)
        except Exception:  # noqa: BLE001
            return []

    def get_open_positions_strict(self, symbol: Optional[str] = None) -> list[OpenPosition]:
        from app.live_deploy.broker_tradovate import is_contract_of
        out = []
        for p in self._call("/api/Position/searchOpen", {"accountId": self.account_id}).get("positions") or []:
            name = self._name(p.get("contractId"))
            if symbol and not is_contract_of(name, str(symbol).upper()):
                continue
            kind = p.get("type")
            if kind not in (1, 2) or not p.get("size"):
                continue
            out.append(OpenPosition(ticket=str(p.get("id")), symbol=name, direction=1 if kind == 1 else -1, volume=float(p["size"]),
                                    open_price=float(p.get("averagePrice") or 0.0), sl=0.0, tp=0.0,
                                    open_time=pd.to_datetime(p.get("creationTimestamp") or pd.Timestamp.now(tz="UTC"), utc=True), profit=0.0))
        return out

    def get_pending_orders(self, symbol: Optional[str] = None) -> list[PendingOrder]:
        from app.live_deploy.broker_tradovate import is_contract_of
        try:
            rows = self._call("/api/Order/searchOpen", {"accountId": self.account_id}).get("orders") or []
        except Exception:  # noqa: BLE001
            return []
        out = []
        for o in rows:
            name = self._name(o.get("contractId"))
            if symbol and not is_contract_of(name, str(symbol).upper()):
                continue
            kind = {1: "limit", 3: "stop_limit", 4: "stop", 5: "stop"}.get(o.get("type"), "limit")
            out.append(PendingOrder(order_id=str(o.get("id")), symbol=name, direction=1 if o.get("side") == 0 else -1,
                                    volume=float(o.get("size") or 0), order_type=kind, price=float(o.get("limitPrice") or 0.0),
                                    stop_price=float(o.get("stopPrice") or 0.0)))
        return out

    # ------------------------------------------------------------------ orders: refused
    def to_broker_qty(self, units: float, contract_size: Optional[float], units_per_lot: Optional[float]) -> float:
        return 0.0

    def place_market_order(self, symbol, direction, volume, sl_price=None, tp_price=None, comment="T58 Live", deviation=20) -> OrderResult:
        return OrderResult(ok=False, message=READ_ONLY_REASON)

    def place_limit_order(self, symbol, direction, volume, limit_price, sl_price=None, tp_price=None, comment="T58 Live",
                          reduce_only=False) -> OrderResult:
        return OrderResult(ok=False, message=READ_ONLY_REASON)

    def place_stop_order(self, symbol, direction, volume, stop_price, sl_price=None, tp_price=None, comment="T58 Live",
                         reduce_only=False, limit_price=None) -> OrderResult:
        return OrderResult(ok=False, message=READ_ONLY_REASON)

    def close_position(self, ticket: str, comment: str = "T58 Live close") -> OrderResult:
        return OrderResult(ok=False, message=READ_ONLY_REASON)

    def cancel_order(self, order_id: str) -> OrderResult:
        return OrderResult(ok=False, message=READ_ONLY_REASON)

    def cancel_all_orders(self, symbol: Optional[str] = None) -> int:
        return 0
