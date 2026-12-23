"""TradersPost: send a bot's orders to a prop-firm account through the user's own TradersPost webhook (2026-12-23).

Some futures prop firms give no API access but allow automation through TradersPost (Lucid accounts on Tradovate, for one). The user
creates a TradersPost strategy, connects their account there and pastes the webhook URL into Settings. This module is the whole link.

What it can and cannot do (the TradersPost webhook is one-way):
  * ENTRY   one market order carrying the stop and target as prices (the subscription must have "Allow signal override" on, or they are ignored).
  * EXIT    ``exit`` with ``cancel: true``: closes the position and removes the resting bracket. An exit with nothing open is rejected, never reversed.
  * NO FEEDBACK  success means TradersPost received the message, not that the broker filled it. The app's balance, fills and P&L are therefore
    MODELLED from the price feed, exactly like the signal desk. The broker's numbers are the truth.
  * A moved stop (profit lock / break-even) is managed by the app (it sends an exit); the broker keeps the original, wider stop as the backstop.

The webhook URL is a password: it is kept in the OS keyring (obfuscated file when there is none) and never written to logs or pages.
"""
from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass
from typing import Callable, Optional

import pandas as pd

from app.accounts.api_keys import SERVICE_NAME, _config_dir, _deobfuscate, _obfuscate, _try_keyring
from app.bots.models import OpenPos
from app.bots.venues import Venue

_KEY = "traderspost_webhook_url"
_URL = re.compile(r"^https://webhooks\.traderspost\.io/trading/webhook/[A-Za-z0-9-]+/[A-Za-z0-9-]+/?$")
# research instrument -> (mini root, micro root, tick)
_ROOTS = {"NQ": ("NQ", "MNQ", 0.25), "ES": ("ES", "MES", 0.25), "GC": ("GC", "MGC", 0.10), "YM": ("YM", "MYM", 1.0), "RTY": ("RTY", "M2K", 0.10)}


@dataclass
class TradersPostSettings:
    url: str = ""
    firm: str = ""                 # the prop firm behind the connected account (checked against the firms that ban bots)
    override_on: bool = False      # the user confirmed "Allow signal override" is enabled, so stops and targets reach the broker

    @property
    def ready(self) -> bool:
        return bool(valid_url(self.url) and self.firm.strip() and self.override_on)


def valid_url(url: str) -> bool:
    return bool(_URL.match(str(url or "").strip()))


def load_settings() -> TradersPostSettings:
    """Never raises."""
    s = TradersPostSettings()
    try:
        meta = json.loads((_config_dir() / "traderspost.json").read_text(encoding="utf-8"))
        s.firm, s.override_on = str(meta.get("firm", "")), bool(meta.get("override_on"))
    except Exception:  # noqa: BLE001
        pass
    kr = _try_keyring()
    if kr is not None:
        try:
            s.url = kr.get_password(SERVICE_NAME, _KEY) or ""
        except Exception:  # noqa: BLE001
            pass
    if not s.url:
        try:
            s.url = _deobfuscate((_config_dir() / f"api_key_{_KEY}.txt").read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
    return s


def save_settings(s: TradersPostSettings) -> None:
    (_config_dir() / "traderspost.json").write_text(json.dumps({"firm": s.firm.strip(), "override_on": bool(s.override_on)}), encoding="utf-8")
    url, fallback, kr = s.url.strip(), _config_dir() / f"api_key_{_KEY}.txt", _try_keyring()
    if kr is not None:
        try:
            if url:
                kr.set_password(SERVICE_NAME, _KEY, url)
            else:
                kr.delete_password(SERVICE_NAME, _KEY)
            fallback.unlink(missing_ok=True)
            return
        except Exception:  # noqa: BLE001 -- fall back to the file
            pass
    if url:
        fallback.write_text(_obfuscate(url), encoding="utf-8")
    else:
        fallback.unlink(missing_ok=True)


def contract_symbol(root: str, now: Optional[pd.Timestamp] = None) -> str:
    """The dated front-month contract TradersPost understands, e.g. ``MNQH2027`` (rolls on the same dates as the broker connectors)."""
    from app.live_deploy.broker_tradovate import _MONTH_CODES, _year_of, parse_contract, pick_front_month
    now = pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)
    months = "GJMQVZ" if root in ("GC", "MGC") else "HMUZ"
    names = [f"{root}{m}{y % 10}" for y in (now.year, now.year + 1) for m in months if m in _MONTH_CODES]
    pick = pick_front_month(root, names, now)
    _r, month, digit = parse_contract(pick)
    return f"{root}{month}{_year_of(digit, now.tz_localize(None) if now.tzinfo else now)}"


def _default_post(url: str, payload: dict) -> tuple[int, dict]:
    import requests
    r = requests.post(url, json=payload, timeout=(5, 10), allow_redirects=False)
    try:
        body = r.json()
    except ValueError:
        body = {}
    return r.status_code, body if isinstance(body, dict) else {}


def send(url: str, payload: dict, post: Optional[Callable] = None) -> tuple[str, str]:
    """("ok" | "rejected" | "unknown", detail). "unknown" = it may or may not have reached TradersPost. The URL never appears in ``detail``."""
    try:
        status, body = (post or _default_post)(url, payload)
    except Exception as exc:  # noqa: BLE001
        return "unknown", type(exc).__name__
    if status == 200 and body.get("success"):
        return "ok", str(body.get("id") or body.get("logId") or "")
    detail = str(body.get("message") or body.get("messageCode") or f"HTTP {status}")
    return ("rejected" if 400 <= status < 500 else "unknown"), detail


def start_problem(cfg, adapter=None, settings: Optional[TradersPostSettings] = None) -> Optional[str]:
    """Why this bot must not be started on TradersPost (None = nothing blocks it). Used by Start and by the resume after a restart."""
    from app.prop.automation_policy import ban_reason
    s = settings or load_settings()
    if not s.ready:
        return "Set up TradersPost first: Settings, then TradersPost (webhook URL, your prop firm, and confirm signal override)."
    banned = ban_reason(preset_key=cfg.account.preset_key, firm_name=s.firm)
    if banned:
        return banned
    if any(lg.kind == "gate27" for lg in cfg.legs):
        return "This bot holds multi-day swing tranches. TradersPost's exit closes a whole symbol, so it cannot run them: remove that strategy first."
    unknown = sorted({lg.symbol for lg in cfg.legs} - set(_ROOTS))
    if unknown:
        return f"TradersPost orders are not set up for {', '.join(unknown)}."
    if adapter is not None and getattr(adapter, "delayed", False):
        return "Delayed price data cannot send real orders. Use TradingView price alerts or a broker data connection."
    return None


class TradersPostVenue(Venue):
    """Fills and stops are modelled by the engine from the price feed; this venue mirrors each decision to the webhook."""
    kind = "traderspost"
    label = "TradersPost (your prop account)"
    simulated_fills = True
    immediate = True
    anchors_protection = True
    modelled_equity = True             # no account feed: the engine's loss-floor and daily-limit guard uses balance + open P&L from prices

    def __init__(self, settings: Optional[TradersPostSettings] = None, *, post: Optional[Callable] = None, sleep=None, symbols: Optional[list] = None):
        self.settings = settings or load_settings()
        self.post = post
        self._sleep = sleep or time.sleep
        self.symbols = list(symbols or [])
        self.on_log: Callable[[str, str], None] = lambda _lvl, _msg: None

    # ------------------------------------------------------------------------------------------------------------------------------ helpers
    def _ticker(self, pos: OpenPos) -> str:
        if pos.contract:
            return pos.contract
        mini, micro, _t = _ROOTS[pos.symbol]
        return contract_symbol(mini if pos.kind == "mini" else micro)

    def _exit(self, ticker: str) -> tuple[bool, str]:
        """Close and cancel on one contract, with retries (repeating an exit is harmless)."""
        detail = ""
        for attempt in range(3):
            state, detail = send(self.settings.url, {"ticker": ticker, "action": "exit", "cancel": True}, self.post)
            if state == "ok":
                return True, detail
            if state == "rejected" and re.search(r"no (open )?position|not.{0,10}position|nothing", detail, re.I):
                return True, detail                       # already flat (the broker's own stop or target got there first)
            if state == "rejected":
                break
            if attempt < 2:
                self._sleep(1.0)
        return False, detail

    def _snap(self, price: float, symbol: str, direction: int, stop: bool) -> float:
        tick = _ROOTS[symbol][2]
        q = price / tick
        n = (math.ceil(q - 1e-9) if direction > 0 else math.floor(q + 1e-9)) if stop else round(q)
        return round(n * tick, 4)

    # -------------------------------------------------------------------------------------------------------------------------------- venue
    def open(self, pos: OpenPos, *, symbol_hint: str = "") -> tuple[bool, Optional[float], str, str]:
        d, qty = int(pos.direction), int(pos.qty)
        if qty < 1 or pos.symbol not in _ROOTS:
            return False, None, "", "nothing to send"
        if not pos.stop_points > 0:
            return False, None, "", "an order without a stop is never sent"
        ticker = self._ticker(pos)
        stop = self._snap(pos.entry_price - d * pos.stop_points, pos.symbol, d, True)
        payload = {"ticker": ticker, "action": "buy" if d > 0 else "sell", "orderType": "market", "quantity": qty,
                   "stopLoss": {"type": "stop", "stopPrice": stop}}
        tp = None
        if pos.tp_price is not None:
            tp = self._snap(float(pos.tp_price), pos.symbol, d, False)
            payload["takeProfit"] = {"limitPrice": tp}
        state, detail = send(self.settings.url, payload, self.post)
        if state == "rejected":
            return False, None, "", f"TradersPost refused the order: {detail}"
        if state == "unknown":                            # it may have arrived: never leave a position the bot is not tracking
            flat, _ = self._exit(ticker)
            self.on_log("warn" if flat else "error",
                        f"TradersPost did not confirm the {ticker} entry ({detail}). An exit was " + ("sent to be safe." if flat else
                        "attempted and ALSO failed: check your account now and close any open position."))
            return False, None, "", f"TradersPost did not confirm the order ({detail})"
        pos.contract, pos.stop_price, pos.tp_price = ticker, stop, tp
        self.on_log("info", f"Sent to TradersPost: {payload['action']} {qty} {ticker}, stop {stop:,.2f}" + (f", target {tp:,.2f}" if tp else "")
                    + ". Delivery is not a fill: check your account.")
        return True, float(pos.entry_price), detail, ""

    def close(self, pos: OpenPos, price: float, reason: str) -> tuple[bool, Optional[float], str]:
        ticker = self._ticker(pos)
        ok, detail = self._exit(ticker)
        if not ok:
            self.on_log("error", f"Could not send the {ticker} exit ({detail}). Close it by hand; your broker stop is still working.")
            return False, None, f"TradersPost exit not delivered: {detail}"
        return True, None, ""

    def update_stop(self, pos: OpenPos, new_stop: float) -> bool:
        self.on_log("info", f"{pos.leg}: the app now watches the tighter stop {new_stop:,.2f} and will send the exit; your broker keeps the original stop.")
        return False

    def flatten_all(self) -> None:
        """Exit every contract the bot can have traded (harmless where nothing is open)."""
        for sym in self.symbols:
            mini, micro, _t = _ROOTS.get(sym, (None, None, 0))
            for root in (mini, micro):
                if root is None:
                    continue
                ticker = contract_symbol(root)
                ok, detail = self._exit(ticker)
                if not ok and not re.search(r"ticker|symbol", detail, re.I):
                    self.on_log("error", f"Flatten {ticker} was not delivered ({detail}). Check your account and close by hand.")

    def describe(self) -> dict:
        return {"kind": self.kind, "label": f"TradersPost ({self.settings.firm or 'prop account'})"}
