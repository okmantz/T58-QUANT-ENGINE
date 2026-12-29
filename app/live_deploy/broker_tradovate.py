"""
Tradovate adapter -- closes the futures-prop-firm gap flagged in
prop_firms.py (Apex Trader Funding, TopStep, MyFundedFutures all route
through Tradovate on at least one account type; this app previously had
zero futures-platform connectivity).

Tradovate's API is plain REST + JSON (no protobuf, no local terminal),
which makes it the most straightforward of the four new adapters. Setup:
  1. Register a free developer application at https://api.tradovate.com
     (v7 link fix 2026-10-05: the old https://tradovate.com/api returns 404;
     an "app id" and "app secret" -- the app registration itself is
     free; verify current terms there, they do change access tiers over
     time). For development/testing, Tradovate's demo environment at
     demo.tradovateapi.com works against a free practice/sim account with
     no live funding needed.
  2. This adapter authenticates with your Tradovate username/password
     (same credentials as the Tradovate web/desktop platform) plus the
     app id/secret, and exchanges them for a short-lived access token it
     refreshes automatically.

2026-12 live-readiness rewrite (what changed and why):
  * BARS. Tradovate serves chart history only over a WebSocket, so ``fetch_completed_bars`` used to raise and a bot on a Lucid / Tradovate account
    halted about a minute after starting (five failed polls). It now reads ``md/getChart`` through app/live_deploy/tradovate_md.py.
  * STOPS. ``place_market_order`` sent a bare market order, so a position had NO stop at the broker. With ``sl_price`` / ``tp_price`` it now sends an
    order-sends-order bracket (``/order/placeOSO``: stop + target, linked OCO) so the protective orders are live the moment the entry fills.
    ``modify_position_stops`` moves them afterwards (break-even / profit lock) and re-creates a missing one as a linked OCO pair.
  * CONTRACT NAMES. Tradovate trades ``MNQZ6``, not ``MNQ``. ``resolve_symbol`` maps a root to the front-month contract (rolling a week before expiry for
    index futures), and every position / order lookup matches a root against any of its contract months.
  * IDS. ``place_market_order`` used to hand back the ORDER id as the ticket; ``close_position`` and the bot's poll look positions up by POSITION id, so
    the bot "lost" its position one bar after entry. The ticket is now the position id (the order id rides along in ``OrderResult.order_id``).
  * TOKEN. The access token expires after about 80 minutes; the adapter now renews it (and logs in again on a 401) instead of dying mid-session.

HONESTY NOTE (see broker_base.py's module docstring): written against Tradovate's published API reference and exercised against scripted fakes, not
against a live account by anyone on this project. Run it on a Tradovate DEMO account first (scripts/tradovate_smoke_test.py does a full
bars / bracket / modify / close round trip with one micro contract) before pointing it at a funded account.
"""
from __future__ import annotations

import math
import re
import time as _time
from typing import Callable, Optional

import pandas as pd
import requests

from app.live_deploy.broker_base import (
    BrokerAdapter, ConnectionResult, OpenPosition, OrderResult, PendingOrder,
)

_LIVE_BASE = "https://live.tradovateapi.com/v1"
_DEMO_BASE = "https://demo.tradovateapi.com/v1"
_MONTH_CODES = "FGHJKMNQUVXZ"
_MONTH_NUM = {c: i + 1 for i, c in enumerate(_MONTH_CODES)}
_CONTRACT_RE = re.compile(r"^([A-Z0-9]{1,4}?)([FGHJKMNQUVXZ])(\d{1,2})$")
_EQUITY_ROOTS = {"ES", "MES", "NQ", "MNQ", "YM", "MYM", "RTY", "M2K"}
_METAL_ROOTS = {"GC", "MGC", "SI", "SIL", "HG", "MHG", "PL"}
# The months where volume and open interest actually sit. CME lists every calendar month for metals, but the in-between months (gold: Jan, Mar, May,
# Jul, Sep, Nov) are thin: the front month is the next ACTIVE month, not the next listed one.
_ACTIVE_MONTHS = {"GC": "GJMQVZ", "MGC": "GJMQVZ", "SI": "HKNUZ", "SIL": "HKNUZ", "HG": "HKNUZ", "MHG": "HKNUZ", "PL": "FJNV"}
_TOKEN_RENEW_SECONDS = 60 * 60            # Tradovate tokens live ~80 minutes; renew with a margin
_WORKING = ("working", "pendingnew", "suspended", "pendingcancel", "pendingreplace")

_TIMEFRAME_TO_CHART = {
    1: ("MinuteBar", 1), 5: ("MinuteBar", 5), 15: ("MinuteBar", 15),
    30: ("MinuteBar", 30), 60: ("MinuteBar", 60), 1440: ("DailyBar", 1),
}


def is_available() -> bool:
    return True  # pure REST via `requests` (+ websocket-client for bars, imported lazily) -- no optional import to guard


# ------------------------------------------------------------------------------------------------------------------ contract naming (pure)
def parse_contract(name: str) -> Optional[tuple[str, str, int]]:
    """'MNQZ6' -> ('MNQ', 'Z', 6); None when ``name`` is not a futures contract name."""
    m = _CONTRACT_RE.match(str(name or "").strip().upper())
    return (m.group(1), m.group(2), int(m.group(3))) if m else None


def is_contract_of(name: str, root: str) -> bool:
    """True when ``name`` is a month of ``root`` ('MNQZ6' of 'MNQ'; 'NQZ6' is NOT a month of 'MNQ'), or is exactly ``root``."""
    n, r = str(name or "").strip().upper(), str(root or "").strip().upper()
    if not n or not r:
        return False
    if n == r:
        return True
    p = parse_contract(n)
    return bool(p and p[0] == r)


def contract_root(symbol: str) -> str:
    p = parse_contract(symbol)
    return p[0] if p else str(symbol or "").strip().upper()


def _year_of(digits: int, now: pd.Timestamp) -> int:
    """The year a contract-name year digit means: the first year >= last year whose last digit(s) match (Z6 in 2026 -> 2026; Z5 in 2026 -> 2035)."""
    mod = 10 if digits < 10 else 100
    y = now.year - 1
    while y % mod != digits % mod:
        y += 1
    return y


def _third_friday(year: int, month: int) -> pd.Timestamp:
    d = pd.Timestamp(year=year, month=month, day=1)
    first_fri = d + pd.Timedelta(days=(4 - d.weekday()) % 7)
    return first_fri + pd.Timedelta(days=14)


def _biz_days_back(d: pd.Timestamp, n: int) -> pd.Timestamp:
    while n > 0:
        d -= pd.Timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def roll_date(root: str, month_code: str, year: int) -> pd.Timestamp:
    """When the market moves to the next contract. Index futures: 8 days before the third-Friday expiry (the usual quarterly roll, when volume
    and open interest migrate). Metals: five business days before first notice (the last business day of the month before delivery). Anything
    else: seven days before the first of the contract month."""
    month = _MONTH_NUM[month_code]
    r = str(root).upper()
    if r in _EQUITY_ROOTS:
        return _third_friday(year, month) - pd.Timedelta(days=8)
    first = pd.Timestamp(year=year, month=month, day=1)
    if r in _METAL_ROOTS:
        fnd = _biz_days_back(first, 1)
        return _biz_days_back(fnd, 5)
    return first - pd.Timedelta(days=7)


def pick_front_month(root: str, names: list, now: Optional[pd.Timestamp] = None) -> Optional[str]:
    """The contract of ``root`` the market is trading now, from the contract names the broker lists: the earliest whose roll date is still ahead."""
    now = pd.Timestamp.now(tz="UTC").tz_localize(None) if now is None else pd.Timestamp(now).tz_localize(None) if pd.Timestamp(now).tzinfo is None else pd.Timestamp(now).tz_convert("UTC").tz_localize(None)
    cands = []
    for n in names:
        p = parse_contract(n)
        if not p or p[0] != str(root).upper():
            continue
        active = _ACTIVE_MONTHS.get(p[0])
        if active and p[1] not in active:
            continue                                    # a thin serial month: never the contract to trade
        y = _year_of(p[2], now)
        cands.append((y * 12 + _MONTH_NUM[p[1]], roll_date(p[0], p[1], y), str(n).upper()))
    if not cands:
        return None
    cands.sort()
    for _k, rd, n in cands:
        if rd > now:
            return n
    return cands[-1][2]


class TradovateBrokerAdapter(BrokerAdapter):
    platform_name = "Tradovate"
    # Chart history comes from the market-data WebSocket (tradovate_md.py); orders carry a broker-side stop + target (OSO bracket); the stop of an
    # open position can be moved (modify_position_stops).
    supports_bars = True
    supports_broker_stops = True
    supports_position_stops = True
    reports_protection = True

    def __init__(self, username: str, password: str, app_id: str, app_secret: str,
                 cid: str, sec: str, is_live: bool = False, account_id: int | str | None = None,
                 symbol_overrides: Optional[dict] = None, md_factory: Optional[Callable] = None):
        self.username = username
        self.password = password
        self.app_id = app_id
        self.app_secret = app_secret
        self.cid = cid          # Tradovate "client id" issued with your app registration
        self.sec = sec          # Tradovate "client secret" issued with your app registration
        self.is_live = is_live
        # A login can own several accounts (typical when you hold several prop
        # evaluations). `account_id` may be the numeric id OR the account name
        # exactly as Tradovate lists it; blank = the login's first account
        # (the old behaviour, fine for a single-account login).
        self._account_pick: str = str(account_id).strip() if account_id not in (None, "") else ""
        self.account_id = None
        self.account_name: str | None = None
        if self._account_pick.isdigit():
            self.account_id = int(self._account_pick)
        self.base_url = _LIVE_BASE if is_live else _DEMO_BASE
        self.access_token: str | None = None
        self.md_access_token: str | None = None   # the MARKET-DATA token: Tradovate authorizes md.tradovateapi.com with this one, not accessToken
        self._token_at: float = 0.0
        self._session = requests.Session()
        self.symbol_overrides: dict = {str(k).upper(): str(v).upper() for k, v in (symbol_overrides or {}).items()}   # {"MNQ": "MNQH7"}: pin a month by hand
        self._front_cache: dict = {}            # root -> (contract name, fetched at)
        self._md = None
        self._md_factory = md_factory
        self.last_error: str = ""

    # ------------------------------------------------------------------------------------------------------------------ session
    def connect(self) -> ConnectionResult:
        try:
            resp = self._session.post(f"{self.base_url}/auth/accesstokenrequest", json={
                "name": self.username, "password": self.password,
                "appId": self.app_id, "appVersion": "1.0",
                "cid": self.cid, "sec": self.sec,
            }, timeout=15)
            data = resp.json()
        except Exception as exc:
            return ConnectionResult(ok=False, message=f"Tradovate auth request failed: {exc}")

        if "accessToken" not in data:
            return ConnectionResult(ok=False, message=f"Tradovate login rejected: {data.get('errorText', data)}")
        self._set_token(data["accessToken"], data.get("mdAccessToken"))

        if self.account_id is None or self.account_name is None:
            try:
                accounts = self._session.get(f"{self.base_url}/account/list", timeout=15).json()
                if not accounts:
                    return ConnectionResult(ok=False, message="Login succeeded but no Tradovate accounts were found.")
                chosen, why = self._pick_account(accounts)
                if chosen is None:
                    return ConnectionResult(ok=False, message=why)
                self.account_id = chosen["id"]
                self.account_name = chosen.get("name") or None
            except Exception as exc:
                return ConnectionResult(ok=False, message=f"Could not resolve account id: {exc}")

        summary = self.account_summary() or {}
        return ConnectionResult(
            ok=True, message="Connected.", account_login=str(self.account_id),
            account_server="Tradovate-live" if self.is_live else "Tradovate-demo",
            balance=summary.get("balance"), equity=summary.get("equity"), currency="USD",
        )

    def _set_token(self, token: str, md_token: Optional[str] = None) -> None:
        self.access_token = token
        if md_token:
            self.md_access_token = md_token
        self._token_at = _time.time()
        self._session.headers.update({"Authorization": f"Bearer {token}"})

    def _pick_account(self, accounts: list):
        """(account dict, "") or (None, reason). Matches the user's pick against
        the numeric id or the account name; with no pick, the first account."""
        if not self._account_pick:
            return accounts[0], ""
        for a in accounts:
            if str(a.get("id")) == self._account_pick or str(a.get("name", "")).lower() == self._account_pick.lower():
                return a, ""
        listing = ", ".join(f"{a.get('name', '?')} (id {a.get('id')})" for a in accounts)
        return None, (f"This Tradovate login has no account '{self._account_pick}'. "
                      f"Accounts on the login: {listing}.")

    def list_accounts(self) -> list[dict]:
        """Every account on this login (call after connect)."""
        resp = self._session.get(f"{self.base_url}/account/list", timeout=15)
        rows = resp.json()
        if not isinstance(rows, list):
            raise RuntimeError(f"Tradovate account list failed: {rows}")
        return [{"id": str(a.get("id")), "name": str(a.get("name") or a.get("id")), "balance": None} for a in rows]

    def disconnect(self) -> None:
        self.access_token = None
        self.md_access_token = None
        self._session.headers.pop("Authorization", None)

    def is_alive(self) -> bool:
        if not self.access_token:
            return False
        try:
            return self._session.get(f"{self.base_url}/account/item?id={self.account_id}", timeout=10).status_code == 200
        except Exception:
            return False

    def _renew_token(self) -> bool:
        """Extend the session token (GET /auth/renewaccesstoken); fall back to a full login when the renewal is refused."""
        try:
            r = self._session.get(f"{self.base_url}/auth/renewaccesstoken", timeout=15)
            data = r.json() if r.status_code == 200 else {}
            if isinstance(data, dict) and data.get("accessToken"):
                self._set_token(data["accessToken"], data.get("mdAccessToken"))
                return True
        except Exception:  # noqa: BLE001
            pass
        return bool(self.connect().ok)

    def _fresh(self) -> None:
        if self.access_token and (_time.time() - self._token_at) > _TOKEN_RENEW_SECONDS:
            self._renew_token()

    def _call(self, method: str, path: str, *, payload=None, params=None, timeout: float = 20):
        """(status, decoded body). Renews the token when it is old, logs in again once on a 401 and honours Tradovate's rate-limit penalty ticket."""
        self._fresh()
        for attempt in range(3):
            if method == "POST":
                r = self._session.post(f"{self.base_url}{path}", json=payload, timeout=timeout)
            else:
                r = self._session.get(f"{self.base_url}{path}", params=params, timeout=timeout)
            try:
                data = r.json()
            except ValueError:
                data = {"raw": getattr(r, "text", "")}
            if r.status_code == 401 and attempt == 0 and self._renew_token():
                continue
            if isinstance(data, dict) and data.get("p-ticket") and attempt < 2:      # rate limited: wait the penalty, retry with the ticket
                _time.sleep(min(float(data.get("p-time") or 1.0), 15.0))
                if method == "POST" and isinstance(payload, dict):
                    payload = {**payload, "p-ticket": data["p-ticket"]}
                continue
            return r.status_code, data
        return r.status_code, data

    def _post(self, path: str, payload: dict, timeout: float = 20):
        return self._call("POST", path, payload=payload, timeout=timeout)

    def _get(self, path: str, params: Optional[dict] = None, timeout: float = 15):
        return self._call("GET", path, params=params, timeout=timeout)

    def ensure_connected(self, max_attempts: int = 3, retry_delay_seconds: float = 2.0) -> ConnectionResult:
        if self.access_token and (_time.time() - self._token_at) > _TOKEN_RENEW_SECONDS:
            self._renew_token()
        return super().ensure_connected(max_attempts, retry_delay_seconds)

    def account_summary(self) -> Optional[dict]:
        if not self.access_token:
            return None
        try:
            # getcashbalancesnapshot is a POST taking {accountId}
            status, cash = self._post("/cashBalance/getcashbalancesnapshot", {"accountId": self.account_id}, 15)
            if status >= 400 or not isinstance(cash, dict):
                return None
            bal = cash.get("totalCashValue", cash.get("cashBalance"))
            net_liq = cash.get("netLiq")
            if net_liq is None:
                net_liq = (bal or 0) + (cash.get("openPnL") or 0) if bal is not None else None
            return {
                "login": self.account_id, "server": "Tradovate",
                "balance": bal, "equity": net_liq, "open_pnl": cash.get("openPnL"),
                "margin_free": None, "currency": "USD",
            }
        except Exception:
            return None

    # ------------------------------------------------------------------------------------------------------------------ symbols
    def resolve_symbol(self, symbol: str) -> str:
        """Root ('MNQ') -> the front-month contract ('MNQZ6'); a contract name passes through. Never raises: on failure the root is returned and
        the broker refuses the order (InvalidContract), which is the safe outcome."""
        sym = str(symbol or "").strip().upper()
        if not sym:
            return sym
        if sym in self.symbol_overrides:
            return self.symbol_overrides[sym]
        if sym.startswith("@"):
            return sym                          # a continuous chart symbol (@MNQ): charts only, never an order
        if parse_contract(sym) is not None:
            return sym
        hit = self._front_cache.get(sym)
        if hit and _time.time() - hit[1] < 1800:
            return hit[0]
        try:
            status, data = self._get("/contract/suggest", {"t": sym, "n": 20}, 10)
            names = [str(c.get("name", "")).upper() for c in data] if status < 400 and isinstance(data, list) else []
            best = pick_front_month(sym, names)
            if best:
                self._front_cache[sym] = (best, _time.time())
                return best
            self.last_error = f"no {sym} futures contract found at Tradovate"
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"contract lookup failed for {sym}: {exc}"
        return sym

    def tick_size(self, symbol: str) -> float:
        try:
            from app.data.instrument_specs import get_instrument_spec
            spec = get_instrument_spec(contract_root(symbol))
            return float(spec.tick_size) if spec is not None and getattr(spec, "tick_size", 0) else 0.0
        except Exception:  # noqa: BLE001
            return 0.0

    def _snap(self, symbol: str, price: Optional[float]) -> Optional[float]:
        """Snap a price to the contract's tick: the exchange rejects an off-tick stop or limit."""
        if price is None:
            return None
        t = self.tick_size(symbol)
        return round(round(float(price) / t) * t, 6) if t > 0 else float(price)

    # ------------------------------------------------------------------------------------------------------------------ bars
    def _market_data(self):
        if self._md is None:
            if self._md_factory is not None:
                self._md = self._md_factory(self)
            else:
                from app.live_deploy.tradovate_md import TradovateMarketData
                # The market-data socket is authorized with mdAccessToken (Tradovate's documented flow). The trading token is kept as a second
                # candidate only because some accounts have accepted it in practice; the client remembers whichever one the server accepts.
                self._md = TradovateMarketData(self._md_tokens, is_live=self.is_live)
        return self._md

    def _md_tokens(self) -> list:
        """Tokens to authorize the market-data socket with, best first: the md token, then the trading token as a fallback."""
        return [t for t in (self.md_access_token, self.access_token) if t]

    def fetch_completed_bars(self, symbol: str, timeframe_minutes: int, count: int) -> pd.DataFrame:
        """The last ``count`` COMPLETED bars of ``symbol`` (a root resolves to the front month), oldest first. Long histories are fetched in pages."""
        from app.live_deploy.tradovate_md import TradovateMDError, drop_incomplete
        if not self.access_token:
            raise ValueError("Tradovate is not connected")
        self._fresh()
        contract = self.resolve_symbol(symbol)
        tf, want = int(timeframe_minutes), max(int(count), 1)
        md, page = self._market_data(), 5000
        try:
            df = drop_incomplete(md.get_bars(contract, tf, min(want + 1, page)), tf)
            while len(df) < want:
                got = md.get_bars(contract, tf, min(want - len(df) + 1, page), until=df["timestamp"].iloc[0] - pd.Timedelta(seconds=1)) if len(df) else None
                if got is None or got.empty:
                    break
                got = drop_incomplete(got, tf)
                merged = pd.concat([got, df]).drop_duplicates("timestamp", keep="last").sort_values("timestamp").reset_index(drop=True)
                if len(merged) == len(df):
                    break
                df = merged
        except TradovateMDError as exc:
            self.last_error = str(exc)
            raise ValueError(str(exc)) from exc
        return df.tail(want).reset_index(drop=True)

    # ------------------------------------------------------------------------------------------------------------------ lookups
    def _contract_name(self, contract_id) -> str:
        cache = self.__dict__.setdefault("_contract_cache", {})
        if contract_id in cache:
            return cache[contract_id]
        try:
            r = self._session.get(f"{self.base_url}/contract/item", params={"id": contract_id}, timeout=10)
            name = r.json().get("name") or str(contract_id)
        except Exception:
            name = str(contract_id)
        cache[contract_id] = name
        return name

    def _contract_id(self, symbol: str):
        try:
            r = self._session.get(f"{self.base_url}/contract/find", params={"name": symbol}, timeout=10)
            return r.json().get("id")
        except Exception:
            return None

    def _raw_positions(self) -> list:
        status, data = self._get("/position/list", None, 15)
        return [p for p in data if isinstance(p, dict)] if status < 400 and isinstance(data, list) else []

    def _matches(self, name: str, symbol: Optional[str]) -> bool:
        if not symbol:
            return True
        return is_contract_of(name, symbol) or str(name).upper() == str(symbol).upper()

    def get_open_positions(self, symbol: Optional[str] = None) -> list[OpenPosition]:
        try:
            return self.get_open_positions_strict(symbol)
        except Exception:
            return []

    def get_open_positions_strict(self, symbol: Optional[str] = None) -> list[OpenPosition]:
        """Like get_open_positions, but a failed read RAISES instead of looking like "flat" (a bot must never mistake an outage for a closed position)."""
        status, data = self._get("/position/list", None, 15)
        if status >= 400 or not isinstance(data, list):
            raise ValueError(f"Tradovate position list unavailable (HTTP {status})")
        positions = [p for p in data if isinstance(p, dict)]
        out = []
        protective: Optional[dict] = None
        for p in positions:
            if p.get("accountId") != self.account_id or p.get("netPos", 0) == 0:
                continue
            sym = p.get("contractName") or self._contract_name(p.get("contractId"))
            if not self._matches(sym, symbol):
                continue
            net = p["netPos"]
            if protective is None:
                protective = self._protective_by_contract()
            sl, tp = protective.get((p.get("contractId"), 1 if net > 0 else -1), (0.0, 0.0))
            out.append(OpenPosition(
                ticket=str(p["id"]), symbol=sym, direction=1 if net > 0 else -1,
                volume=abs(net), open_price=float(p.get("netPrice") or p.get("prevPrice") or 0.0), sl=sl, tp=tp,
                open_time=pd.to_datetime(p.get("timestamp", pd.Timestamp.now(tz="UTC")), utc=True),
                profit=float(p.get("openPl") or 0.0),
            ))
        return out

    def to_broker_qty(
        self, units: float, contract_size: Optional[float], units_per_lot: Optional[float],
    ) -> float:
        # Tradovate's orderQty is a WHOLE NUMBER OF CONTRACTS. One contract
        # = contract_size sizing units (ES: 50.0 units = 1 contract).
        # Floor, never round up; refuse (0.0) when contract_size is
        # missing -- without it we'd be guessing, and a guess here is a
        # 50x order on real capital (v7 P0-1).
        if not contract_size or contract_size <= 0:
            return 0.0
        return float(math.floor(units / contract_size + 1e-9))

    # ------------------------------------------------------------------------------------------------------------------ working orders
    def _raw_orders(self) -> list:
        status, orders = self._get("/order/list", None, 15)
        if status >= 400 or not isinstance(orders, list):
            return []
        return [o for o in orders if isinstance(o, dict) and o.get("accountId") == self.account_id
                and str(o.get("ordStatus", "")).lower() in _WORKING]

    def _versions(self, orders: list) -> dict:
        """order id -> its current OrderVersion ({orderType, price, stopPrice, orderQty}). The REST Order entity has no price; the version has it."""
        need = [o["id"] for o in orders if "orderType" not in o and "price" not in o and "stopPrice" not in o and o.get("id") is not None]
        out: dict = {}
        if need:
            try:
                status, vers = self._get("/orderVersion/ldeps", {"masterids": ",".join(str(i) for i in need)}, 15)
                if status < 400 and isinstance(vers, list):
                    for v in sorted((x for x in vers if isinstance(x, dict)), key=lambda x: x.get("id") or 0):
                        out[v.get("orderId")] = v                  # the highest version id wins (the latest modification)
            except Exception:  # noqa: BLE001
                pass
        for o in orders:
            if "orderType" in o or "price" in o or "stopPrice" in o:
                out.setdefault(o.get("id"), o)
        return out

    @staticmethod
    def _otype(v: dict) -> str:
        return str(v.get("orderType") or v.get("ordType") or "").lower().replace("_", "")

    def _protective_by_contract(self) -> dict:
        """(contract id, position direction) -> (stop price, target price) from the working orders that close that direction."""
        res: dict = {}
        try:
            orders = self._raw_orders()
            vers = self._versions(orders)
        except Exception:  # noqa: BLE001
            return res
        for o in orders:
            v = vers.get(o.get("id"), o)
            kind = self._otype(v)
            held = -1 if o.get("action") == "Buy" else 1               # a SELL order closes a long (direction 1)
            sl, tp = res.get((o.get("contractId"), held), (0.0, 0.0))
            if kind in ("stop", "stoplimit", "trailingstop", "trailingstoplimit"):
                sl = float(v.get("stopPrice") or v.get("price") or 0.0)
            elif kind in ("limit", "mit"):
                tp = float(v.get("price") or 0.0)
            res[(o.get("contractId"), held)] = (sl, tp)
        return res

    def get_pending_orders(self, symbol=None) -> list[PendingOrder]:
        try:
            raw = self._raw_orders()
            vers = self._versions(raw)
        except Exception:  # noqa: BLE001
            return []
        out = []
        for o in raw:
            sym = o.get("contractName") or self._contract_name(o.get("contractId"))
            if symbol and not self._matches(sym, symbol):
                continue
            v = vers.get(o.get("id"), o)
            t = self._otype(v).replace("stoplimit", "stop_limit")
            out.append(PendingOrder(order_id=str(o.get("id")), symbol=sym, direction=1 if o.get("action") == "Buy" else -1,
                                    volume=float(v.get("orderQty") or o.get("orderQty") or 0), order_type=t if t in ("limit", "stop", "stop_limit") else "limit",
                                    price=float(v.get("price") or 0.0), stop_price=float(v.get("stopPrice") or 0.0)))
        return out

    # ------------------------------------------------------------------------------------------------------------------ orders
    def _check(self, status: int, data) -> Optional[str]:
        """None when the response is an accepted order, else the reason."""
        if status >= 400 or not isinstance(data, dict):
            return f"HTTP {status}: {data}"
        if data.get("failureReason") or data.get("failureText") or "orderId" not in data:
            return data.get("failureText") or data.get("failureReason") or data.get("errorText") or str(data)
        return None

    def _await_fill(self, order_id, qty: float, timeout: float = 8.0) -> tuple[Optional[float], float]:
        """(average fill price, quantity filled) -- polls the order's fills until ``qty`` is filled or ``timeout`` runs out."""
        deadline = _time.time() + timeout
        price, filled = None, 0.0
        while True:
            try:
                r = self._session.get(f"{self.base_url}/fill/ldeps", params={"masterids": order_id}, timeout=10)
                fills = r.json()
                if isinstance(fills, list) and fills:
                    q = sum(float(f.get("qty") or 0) for f in fills)
                    if q > 0:
                        filled = q
                        price = sum(float(f.get("price") or 0) * float(f.get("qty") or 0) for f in fills) / q
                        if q >= qty - 1e-9:
                            return price, filled
            except Exception:  # noqa: BLE001
                pass
            if _time.time() >= deadline:
                return price, filled
            _time.sleep(0.4)

    def _fill_price(self, order_id) -> Optional[float]:
        price, _q = self._await_fill(order_id, float("inf"), timeout=1.2)
        return price

    def place_market_order(
        self, symbol: str, direction: int, volume: float,
        sl_price: float | None = None, tp_price: float | None = None,
        comment: str = "T58 Live", deviation: int = 20,
    ) -> OrderResult:
        # `volume` here is broker-native: WHOLE CONTRACTS, converted via
        # to_broker_qty by the caller -- never raw sizing units (v7 P0-1).
        # With a stop and/or target the entry goes out as an OSO bracket: the protective orders exist at the broker from the instant the entry fills.
        if int(volume) < 1:
            return OrderResult(ok=False, message="Order quantity is below one contract.")
        try:
            sym = self.resolve_symbol(symbol)
            side, opp = ("Buy", "Sell") if direction == 1 else ("Sell", "Buy")
            body = {"accountSpec": self.account_name or self.username, "accountId": self.account_id, "symbol": sym,
                    "action": side, "orderQty": int(volume), "orderType": "Market", "isAutomated": True}
            path = "/order/placeorder"
            sl, tp = self._snap(sym, sl_price), self._snap(sym, tp_price)
            if sl is not None and tp is not None:
                body["bracket1"] = {"action": opp, "orderType": "Stop", "stopPrice": sl, "timeInForce": "GTC"}
                body["bracket2"] = {"action": opp, "orderType": "Limit", "price": tp, "timeInForce": "GTC"}
                path = "/order/placeoso"
            elif sl is not None:
                body["bracket1"] = {"action": opp, "orderType": "Stop", "stopPrice": sl, "timeInForce": "GTC"}
                path = "/order/placeoso"
            elif tp is not None:
                body["bracket1"] = {"action": opp, "orderType": "Limit", "price": tp, "timeInForce": "GTC"}
                path = "/order/placeoso"
            status, data = self._post(path, body)
            why = self._check(status, data)
            if why:
                return OrderResult(ok=False, message=why)
            order_id = data["orderId"]
            price, filled = self._await_fill(order_id, float(volume))
            if filled <= 0:
                cancel = self._post("/order/cancelorder", {"orderId": int(order_id)})
                price, filled = self._await_fill(order_id, float(volume), timeout=1.5)       # it may have filled while the cancel was in flight
                if filled <= 0:
                    return OrderResult(ok=False, message=f"The market order was not filled in time and was cancelled (cancel HTTP {cancel[0]}).",
                                       order_id=str(order_id))
            ticket = str(order_id)
            try:
                held = [p for p in self.get_open_positions(sym) if p.direction == direction]
                if held:
                    ticket = held[0].ticket                           # the POSITION id: what close_position and the bot's poll look up
            except Exception:  # noqa: BLE001
                pass
            o1, o2 = data.get("oso1Id"), data.get("oso2Id")
            if sl is not None:
                stop_id, tp_id = o1, (o2 if tp is not None else None)
            else:
                stop_id, tp_id = None, o1 if tp is not None else None
            return OrderResult(ok=True, message="Order filled." if filled >= volume - 1e-9 else f"Order part-filled ({filled:g} of {volume:g}).",
                               ticket=ticket, price=price, volume=filled, order_id=str(order_id), filled=filled,
                               stop_order_id=str(stop_id) if stop_id else None, target_order_id=str(tp_id) if tp_id else None)
        except Exception as exc:
            return OrderResult(ok=False, message=str(exc))

    def _position_by_ticket(self, ticket: str) -> Optional[dict]:
        pos = next((p for p in self._raw_positions() if str(p.get("id")) == str(ticket) and p.get("accountId", self.account_id) == self.account_id), None)
        return pos

    def close_position(self, ticket: str, comment: str = "T58 Live close") -> OrderResult:
        # v7 P0-4: verify the API response before reporting success -- the
        # old code returned ok=True even when Tradovate rejected the
        # liquidation, leaving the session journal believing a position
        # was flat while it was still open.
        try:
            pos = self._position_by_ticket(ticket)
            if pos is None:
                return OrderResult(ok=False, message=f"Position {ticket} not found on Tradovate.")
            status, data = self._post("/order/liquidateposition", {
                "accountId": self.account_id, "contractId": pos["contractId"],
                "admin": False, "customTag50": "T58",
            })
        except Exception as exc:
            return OrderResult(ok=False, message=str(exc))
        if status >= 400:
            detail = data.get("failureText") or data.get("errorText") if isinstance(data, dict) else None
            return OrderResult(ok=False, message=f"Tradovate rejected the close (HTTP {status}): {detail or data}")
        if isinstance(data, dict) and ("failureReason" in data or "failureText" in data):
            return OrderResult(
                ok=False,
                message=f"Tradovate rejected the close: {data.get('failureText') or data.get('failureReason')}",
            )
        px = self._fill_price(data["orderId"]) if isinstance(data, dict) and data.get("orderId") else None
        # the stop / target that protected the position must not outlive it: a stop left working would open a NEW position when it triggers
        self._cancel_for_contract(pos.get("contractId"))
        return OrderResult(ok=True, message="Close submitted.", ticket=ticket, price=px,
                           order_id=str(data.get("orderId")) if isinstance(data, dict) and data.get("orderId") else None)

    def _cancel_for_contract(self, contract_id) -> int:
        n = 0
        try:
            for o in self._raw_orders():
                if o.get("contractId") == contract_id and o.get("id") is not None:
                    status, data = self._post("/order/cancelorder", {"orderId": int(o["id"])})
                    if status < 400 and not (isinstance(data, dict) and (data.get("failureReason") or data.get("failureText"))):
                        n += 1
        except Exception:  # noqa: BLE001
            pass
        return n

    def cancel_all_orders(self, symbol: Optional[str] = None) -> int:
        n = 0
        try:
            for o in self._raw_orders():
                name = o.get("contractName") or self._contract_name(o.get("contractId"))
                if symbol and not self._matches(name, symbol):
                    continue
                status, data = self._post("/order/cancelorder", {"orderId": int(o["id"])})
                if status < 400 and not (isinstance(data, dict) and (data.get("failureReason") or data.get("failureText"))):
                    n += 1
        except Exception:  # noqa: BLE001
            pass
        return n

    def close_all(self, symbol: Optional[str] = None) -> list[OrderResult]:
        out = super().close_all(symbol)
        self.cancel_all_orders(symbol)
        return out

    # ------------------------------------------------------------------------------------------------------------------ protective orders
    def modify_position_stops(self, ticket: str, sl_price: float | None = None, tp_price: float | None = None) -> OrderResult:
        """Move (or create) the stop / target of an open position. A changed price modifies the working order in place; a missing one is created
        together with its partner as a linked OCO pair, so a stop and a target can never both fill."""
        try:
            pos = self._position_by_ticket(ticket)
            if pos is None or not pos.get("netPos"):
                return OrderResult(ok=False, message=f"Position {ticket} not found on Tradovate.")
            net, cid = pos["netPos"], pos["contractId"]
            sym = pos.get("contractName") or self._contract_name(cid)
            held = 1 if net > 0 else -1
            close_side = "Sell" if held > 0 else "Buy"
            orders = [o for o in self._raw_orders() if o.get("contractId") == cid and o.get("action") == close_side]
            vers = self._versions(orders)
            stop_o = next((o for o in orders if self._otype(vers.get(o["id"], o)) in ("stop", "stoplimit")), None)
            lim_o = next((o for o in orders if self._otype(vers.get(o["id"], o)) in ("limit", "mit")), None)
            sl, tp = self._snap(sym, sl_price), self._snap(sym, tp_price)
            qty = abs(int(net))
            want_stop, want_tp = sl is not None, tp is not None
            if (want_stop and stop_o is None) or (want_tp and lim_o is None):
                # something is missing: rebuild the protection as one linked pair (or a single order) at the requested prices
                keep_sl = sl if sl is not None else (float(vers.get(stop_o["id"], stop_o).get("stopPrice") or 0.0) or None if stop_o else None)
                keep_tp = tp if tp is not None else (float(vers.get(lim_o["id"], lim_o).get("price") or 0.0) or None if lim_o else None)
                for o in (stop_o, lim_o):
                    if o is not None:
                        self._post("/order/cancelorder", {"orderId": int(o["id"])})
                return self._place_protection(sym, held, qty, keep_sl, keep_tp, ticket)
            ok_ids = []
            for want, price_key, o in ((sl, "stopPrice", stop_o), (tp, "price", lim_o)):
                if want is None or o is None:
                    continue
                v = vers.get(o["id"], o)
                body = {"orderId": int(o["id"]), "orderQty": int(v.get("orderQty") or o.get("orderQty") or qty), "orderType": v.get("orderType") or ("Stop" if price_key == "stopPrice" else "Limit"),
                        "timeInForce": v.get("timeInForce") or "GTC", "isAutomated": True, price_key: float(want)}
                status, data = self._post("/order/modifyorder", body)
                if status >= 400 or (isinstance(data, dict) and (data.get("failureReason") or data.get("failureText"))):
                    return OrderResult(ok=False, message=f"Tradovate refused the stop/target change: {data}")
                ok_ids.append(o["id"])
            return OrderResult(ok=True, message="Stop / target updated.", ticket=ticket,
                               stop_order_id=str(stop_o["id"]) if stop_o else None, target_order_id=str(lim_o["id"]) if lim_o else None)
        except Exception as exc:  # noqa: BLE001
            return OrderResult(ok=False, message=str(exc))

    def _place_protection(self, sym: str, held: int, qty: int, sl: Optional[float], tp: Optional[float], ticket: str) -> OrderResult:
        close_side = "Sell" if held > 0 else "Buy"
        base = {"accountSpec": self.account_name or self.username, "accountId": self.account_id, "symbol": sym, "action": close_side,
                "orderQty": int(qty), "isAutomated": True}
        if sl is not None and tp is not None:
            body = {**base, "orderType": "Stop", "stopPrice": sl, "timeInForce": "GTC",
                    "other": {"action": close_side, "orderType": "Limit", "price": tp, "timeInForce": "GTC"}}
            status, data = self._post("/order/placeoco", body)
        elif sl is not None:
            status, data = self._post("/order/placeorder", {**base, "orderType": "Stop", "stopPrice": sl, "timeInForce": "GTC"})
        elif tp is not None:
            status, data = self._post("/order/placeorder", {**base, "orderType": "Limit", "price": tp, "timeInForce": "GTC"})
        else:
            return OrderResult(ok=True, message="Nothing to place.", ticket=ticket)
        why = self._check(status, data)
        if why:
            return OrderResult(ok=False, message=f"Could not place the protective order(s): {why}")
        return OrderResult(ok=True, message="Protective orders placed.", ticket=ticket, order_id=str(data["orderId"]),
                           stop_order_id=str(data["orderId"]) if sl is not None else None,
                           target_order_id=str(data.get("ocoId")) if (sl is not None and tp is not None and data.get("ocoId")) else (str(data["orderId"]) if sl is None else None))

    def last_exit_fill(self, symbol: str, direction: int, since: Optional[pd.Timestamp] = None) -> Optional[tuple[float, float]]:
        """Average price and quantity of the fills that closed a ``direction`` position on ``symbol`` (a stop or target hit at the broker, a liquidation)."""
        try:
            status, fills = self._get("/fill/list", None, 20)
            if status >= 400 or not isinstance(fills, list):
                return None
            action = "Sell" if direction > 0 else "Buy"
            since_ts = pd.Timestamp(since).tz_convert("UTC") if since is not None and pd.Timestamp(since).tzinfo else (pd.Timestamp(since, tz="UTC") if since is not None else None)
            qty = notional = 0.0
            for f in fills:
                if not isinstance(f, dict) or f.get("action") != action or f.get("active") is False:
                    continue
                if not self._matches(f.get("contractName") or self._contract_name(f.get("contractId")), symbol):
                    continue
                if since_ts is not None and f.get("timestamp") and pd.Timestamp(f["timestamp"]).tz_convert("UTC") < since_ts:
                    continue
                q = float(f.get("qty") or 0)
                qty += q
                notional += q * float(f.get("price") or 0)
            return (notional / qty, qty) if qty > 0 else None
        except Exception:  # noqa: BLE001
            return None

    # ------------------------------------------------------------ stop / limit orders (mocked-tested, NOT live-tested)
    supports_limit_orders = True
    supports_stop_orders = True
    supports_order_modify = True

    def _place(self, order_type: str, symbol: str, direction: int, volume: float, price=None, stop=None, comment: str = "") -> OrderResult:
        try:
            sym = self.resolve_symbol(symbol)
            body = {
                "accountSpec": self.account_name or self.username, "accountId": self.account_id, "symbol": sym,
                "action": "Buy" if direction == 1 else "Sell", "orderQty": int(volume), "orderType": order_type, "isAutomated": True,
            }
            if price is not None:
                body["price"] = self._snap(sym, price)
            if stop is not None:
                body["stopPrice"] = self._snap(sym, stop)
            status, data = self._post("/order/placeorder", body)
            why = self._check(status, data)
            if why:
                return OrderResult(ok=False, message=why)
            return OrderResult(ok=True, message="Order working.", ticket=str(data["orderId"]), volume=volume, order_id=str(data["orderId"]))
        except Exception as exc:  # noqa: BLE001
            return OrderResult(ok=False, message=str(exc))

    def place_limit_order(self, symbol, direction, volume, limit_price, sl_price=None, tp_price=None, comment="T58 Live", reduce_only=False) -> OrderResult:
        return self._place("Limit", symbol, direction, volume, price=limit_price, comment=comment)

    def place_stop_order(self, symbol, direction, volume, stop_price, sl_price=None, tp_price=None, comment="T58 Live", reduce_only=False,
                         limit_price=None) -> OrderResult:
        if limit_price:
            return self._place("StopLimit", symbol, direction, volume, price=limit_price, stop=stop_price, comment=comment)
        return self._place("Stop", symbol, direction, volume, stop=stop_price, comment=comment)

    def cancel_order(self, order_id: str) -> OrderResult:
        try:
            status, data = self._post("/order/cancelorder", {"orderId": int(order_id)})
            if status >= 400 or (isinstance(data, dict) and (data.get("failureReason") or data.get("failureText"))):
                return OrderResult(ok=False, message=f"Cancel refused: {data}")
            return OrderResult(ok=True, message="Cancelled.", ticket=str(order_id))
        except Exception as exc:  # noqa: BLE001
            return OrderResult(ok=False, message=str(exc))

    def modify_order(self, order_id, *, price=None, stop_price=None, volume=None, sl_price=None, tp_price=None) -> OrderResult:
        try:
            cur = next((o for o in self._raw_orders() if str(o.get("id")) == str(order_id)), None)
            if cur is None:
                return OrderResult(ok=False, message=f"Order {order_id} is not working on Tradovate.")
            v = self._versions([cur]).get(cur.get("id"), cur)
            body = {"orderId": int(order_id), "orderQty": int(volume if volume is not None else (v.get("orderQty") or cur.get("orderQty") or 0)),
                    "orderType": v.get("orderType") or "Limit", "timeInForce": v.get("timeInForce") or "GTC", "isAutomated": True}
            if price is not None:
                body["price"] = float(price)
            if stop_price is not None:
                body["stopPrice"] = float(stop_price)
            status, data = self._post("/order/modifyorder", body)
            if status >= 400 or (isinstance(data, dict) and (data.get("failureReason") or data.get("failureText"))):
                return OrderResult(ok=False, message=f"Modify refused: {data}")
            return OrderResult(ok=True, message="Modified.", ticket=str(order_id))
        except Exception as exc:  # noqa: BLE001
            return OrderResult(ok=False, message=str(exc))
