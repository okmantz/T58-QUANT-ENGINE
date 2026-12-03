"""Tradovate market data: completed price bars over the market-data WebSocket (``md/getChart``).

Tradovate serves chart history ONLY over a WebSocket (there is no REST equivalent), which is why the adapter used to refuse bars and a bot on a
Lucid / Tradovate account halted a minute after it started: it had no price feed. This module is the missing feed.

Wire protocol (Tradovate "SockJS-like" framing, https://api.tradovate.com):
    server -> client   ``o``              the socket is open
                       ``h``              heartbeat
                       ``a[{...},{...}]`` one or more JSON messages (responses ``{"s":200,"i":<id>,"d":...}`` and events ``{"e":"chart","d":...}``)
                       ``c[code,"text"]`` the server closes
    client -> server   ``authorize\\n<id>\\n\\n<mdAccessToken>``      (the MARKET-DATA token from the login; the trading token is only a fallback)
                       ``md/getChart\\n<id>\\n\\n{json body}``        (an empty line is the query string)
                       ``md/cancelChart\\n<id>\\n\\n{"subscriptionId": ...}``
                       ``[]``                                       heartbeat; the server drops a socket that is silent for about 10 s

One call = one short-lived connection: open, authorize, request the chart, read the history packets until the end-of-history flag, cancel, close.
That is robust (no heartbeat thread, no stale socket after a network blip) and cheap at the bot's poll rate. The transport is injected, so the whole
protocol is unit-tested against a scripted fake socket; the real transport uses ``websocket-client``.

Bars are returned oldest first with a UTC ``timestamp`` = the bar's START time (the convention of the rest of the app), ``open high low close
volume``. The bar still forming is NOT filtered here (``drop_incomplete`` does that, so the caller decides what "now" is).
"""
from __future__ import annotations

import json
import time
from typing import Callable, Optional

import pandas as pd

MD_LIVE_URL = "wss://md.tradovateapi.com/v1/websocket"
MD_DEMO_URL = "wss://md-demo.tradovateapi.com/v1/websocket"
HEARTBEAT_SECONDS = 2.5
BAR_COLUMNS = ["timestamp", "open", "high", "low", "close", "volume"]

_CHART_TYPES = {1440: ("DailyBar", 1)}          # anything else is a MinuteBar of that many minutes


class TradovateMDError(RuntimeError):
    """The market-data service refused or could not answer (bad token, no market-data entitlement, unknown symbol, timeout)."""


# ------------------------------------------------------------------------------------------------------------------------------ transport
class WebSocketTransport:
    """Thin blocking wrapper over ``websocket-client`` (imported lazily so the rest of the app never needs it)."""

    def __init__(self, url: str, timeout: float = 10.0):
        try:
            import websocket  # type: ignore
        except ImportError as exc:  # pragma: no cover - exercised only where the package is missing
            raise TradovateMDError("Tradovate bars need the 'websocket-client' package: pip install websocket-client") from exc
        self._websocket = websocket
        self._ws = websocket.create_connection(url, timeout=timeout)

    def send(self, text: str) -> None:
        self._ws.send(text)

    def recv(self, timeout: float) -> Optional[str]:
        """The next frame, or None when nothing arrived within ``timeout`` seconds."""
        self._ws.settimeout(max(float(timeout), 0.05))
        try:
            return self._ws.recv()
        except self._websocket.WebSocketTimeoutException:
            return None
        except (self._websocket.WebSocketConnectionClosedException, OSError) as exc:
            raise TradovateMDError(f"market-data socket closed: {exc}") from exc

    def close(self) -> None:
        try:
            self._ws.close()
        except Exception:  # noqa: BLE001
            pass


# ------------------------------------------------------------------------------------------------------------------------------ framing
def parse_frame(raw) -> tuple[str, list]:
    """('open' | 'heartbeat' | 'messages' | 'close' | 'unknown', [decoded JSON messages])."""
    if raw is None:
        return "unknown", []
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    raw = str(raw)
    if not raw:
        return "unknown", []
    kind, rest = raw[0], raw[1:]
    if kind == "o":
        return "open", []
    if kind == "h":
        return "heartbeat", []
    if kind == "c":
        return "close", [rest]
    if kind == "a":
        try:
            data = json.loads(rest)
        except ValueError:
            return "unknown", []
        return "messages", data if isinstance(data, list) else [data]
    return "unknown", []


def build_request(endpoint: str, req_id: int, body=None) -> str:
    """``endpoint\\nid\\n\\nbody`` (the third line is the empty query string)."""
    payload = body if isinstance(body, str) else ("" if body is None else json.dumps(body, separators=(",", ":")))
    return f"{endpoint}\n{int(req_id)}\n\n{payload}"


def chart_params(timeframe_minutes: int) -> dict:
    kind, size = _CHART_TYPES.get(int(timeframe_minutes), ("MinuteBar", int(timeframe_minutes)))
    return {"underlyingType": kind, "elementSize": int(size), "elementSizeUnit": "UnderlyingUnits", "withHistogram": False}


def bars_to_frame(bars: list) -> pd.DataFrame:
    rows = []
    for b in bars:
        try:
            ts = pd.Timestamp(b["timestamp"])
            ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
            vol = b.get("volume")
            if vol is None:
                vol = float(b.get("upVolume") or 0) + float(b.get("downVolume") or 0)
            rows.append((ts, float(b["open"]), float(b["high"]), float(b["low"]), float(b["close"]), float(vol)))
        except (KeyError, TypeError, ValueError):
            continue                                   # a malformed bar is dropped, never guessed
    df = pd.DataFrame(rows, columns=BAR_COLUMNS)
    if df.empty:
        return df
    df = df.drop_duplicates("timestamp", keep="last").sort_values("timestamp").reset_index(drop=True)
    return df


def drop_incomplete(df: pd.DataFrame, timeframe_minutes: int, now: Optional[pd.Timestamp] = None) -> pd.DataFrame:
    """Keep only bars whose period has ended: ``start + timeframe <= now``."""
    if df is None or df.empty:
        return df
    now = pd.Timestamp.now(tz="UTC") if now is None else (pd.Timestamp(now).tz_localize("UTC") if pd.Timestamp(now).tzinfo is None else pd.Timestamp(now))
    end = df["timestamp"] + pd.Timedelta(minutes=int(timeframe_minutes))
    return df[end <= now].reset_index(drop=True)


# ------------------------------------------------------------------------------------------------------------------------------ client
class TradovateMarketData:
    """Fetches chart history. ``transport_factory(url)`` returns an object with ``send(str)``, ``recv(timeout) -> str | None`` and ``close()``."""

    def __init__(self, access_token_provider: Callable[[], object], *, is_live: bool = False,
                 transport_factory: Optional[Callable[[str], object]] = None, clock: Callable[[], float] = time.monotonic,
                 request_timeout: float = 25.0):
        self._token = access_token_provider
        self.url = MD_LIVE_URL if is_live else MD_DEMO_URL
        self._factory = transport_factory or (lambda url: WebSocketTransport(url))
        self._clock = clock
        self.request_timeout = float(request_timeout)
        self.authorized_with: Optional[int] = None      # index of the candidate token the server last accepted (0 = the md token)

    def _candidates(self) -> list:
        """The provider may return one token or a list of candidates (best first: the md token, then the trading token)."""
        got = self._token()
        if not got:
            return []
        toks = [got] if isinstance(got, str) else [t for t in got if t]
        if self.authorized_with is not None and 0 < self.authorized_with < len(toks):
            toks = [toks[self.authorized_with]] + [t for i, t in enumerate(toks) if i != self.authorized_with]
        return toks

    # -- one request/response round trip on an open socket
    def _await(self, ws, want_id: int, deadline: float, on_event=None) -> dict:
        last_hb = self._clock()
        while True:
            now = self._clock()
            if now >= deadline:
                raise TradovateMDError("market-data request timed out")
            if now - last_hb >= HEARTBEAT_SECONDS:
                ws.send("[]")
                last_hb = now
            kind, msgs = parse_frame(ws.recv(min(HEARTBEAT_SECONDS, max(deadline - now, 0.05))))
            if kind == "close":
                raise TradovateMDError(f"market-data socket closed by the server: {msgs[0] if msgs else ''}")
            for m in msgs:
                if not isinstance(m, dict):
                    continue
                if m.get("i") == want_id and "s" in m:
                    if int(m.get("s") or 0) != 200:
                        raise TradovateMDError(f"market-data request {want_id} refused: {m.get('d') or m}")
                    return m
                if on_event is not None and m.get("e"):
                    on_event(m)

    def _open(self):
        toks = self._candidates()
        if not toks:
            raise TradovateMDError("not logged in to Tradovate (no access token)")
        raw = self._token()
        all_toks = [raw] if isinstance(raw, str) else [t for t in (raw or []) if t]
        last_err: Optional[Exception] = None
        for token in toks:
            ws = self._factory(self.url)
            deadline = self._clock() + 10.0
            try:
                while True:                                         # wait for the 'o' frame
                    kind, _ = parse_frame(ws.recv(max(deadline - self._clock(), 0.05)))
                    if kind == "open":
                        break
                    if self._clock() >= deadline:
                        raise TradovateMDError("market-data socket did not open")
                ws.send(build_request("authorize", 0, token))
                self._await(ws, 0, self._clock() + 10.0)
            except TradovateMDError as exc:
                ws.close()
                last_err = exc
                if "refused" in str(exc) or "closed by the server" in str(exc):
                    continue                                        # the server rejected this token: try the next candidate
                raise
            except Exception:
                ws.close()
                raise
            try:
                self.authorized_with = all_toks.index(token)
            except ValueError:
                self.authorized_with = None
            return ws
        raise TradovateMDError(f"market-data login refused with every token ({last_err}). Check that the account has a CME market-data "
                               f"subscription and API access.")

    def get_bars(self, symbol: str, timeframe_minutes: int, count: int, *, until: Optional[pd.Timestamp] = None) -> pd.DataFrame:
        """Up to ``count`` bars of ``symbol`` ending at ``until`` (default: now), oldest first, INCLUDING the bar still forming."""
        count = max(int(count), 1)
        ws = self._open()
        sub_ids: list = []
        got: list = []
        state = {"hist": None, "eoh": False}
        try:
            body = {"symbol": symbol, "chartDescription": chart_params(timeframe_minutes), "timeRange": {"asMuchAsElements": count}}
            if until is not None:
                u = pd.Timestamp(until)
                u = u.tz_localize("UTC") if u.tzinfo is None else u.tz_convert("UTC")
                body["timeRange"]["closestTimestamp"] = u.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

            def on_event(m: dict) -> None:
                if m.get("e") != "chart":
                    return
                for ch in (m.get("d") or {}).get("charts", []) or []:
                    cid = ch.get("id")
                    if state["hist"] is not None and cid is not None and cid != state["hist"]:
                        continue                                    # a real-time packet (the forming bar) of the other subscription
                    got.extend(ch.get("bars") or [])
                    if ch.get("eoh"):
                        state["eoh"] = True

            ws.send(build_request("md/getChart", 1, body))
            resp = self._await(ws, 1, self._clock() + self.request_timeout, on_event)
            d = resp.get("d") or {}
            state["hist"] = d.get("historicalId", d.get("subscriptionId"))
            sub_ids = [x for x in (d.get("realtimeId"), d.get("historicalId"), d.get("subscriptionId")) if x is not None]
            deadline = self._clock() + self.request_timeout
            last_hb = self._clock()
            while not state["eoh"]:                                  # history arrives in packets after the response; the last one carries eoh
                now = self._clock()
                if now >= deadline:
                    if got:
                        break                                       # partial history is still the most recent bars: use what arrived
                    raise TradovateMDError(f"no chart data for {symbol} (is a CME market-data subscription active on this account?)")
                if now - last_hb >= HEARTBEAT_SECONDS:
                    ws.send("[]")
                    last_hb = now
                kind, msgs = parse_frame(ws.recv(min(HEARTBEAT_SECONDS, max(deadline - now, 0.05))))
                if kind == "close":
                    raise TradovateMDError("market-data socket closed by the server")
                for m in msgs:
                    if isinstance(m, dict):
                        on_event(m)
            for sid in sub_ids[:1]:
                try:
                    ws.send(build_request("md/cancelChart", 2, {"subscriptionId": sid}))
                except Exception:  # noqa: BLE001
                    pass
        finally:
            ws.close()
        df = bars_to_frame(got)
        return df.tail(count).reset_index(drop=True) if len(df) > count else df
