"""Where a bot's orders go. Three venues, one interface:

  PaperVenue   the bot's own sandbox account (default for a custom bot); nothing outside the bot is touched.
  DemoVenue    the T58 demo account (the default for the three shipped bots): every closed trade is booked into it, the account's trailing
               floor / daily limit / target decide pass and breach, and the bot sizes from the account's real state.
  TradersPost  app/bots/traderspost.py: orders mirrored to the user's TradersPost webhook (live feed only).
  BrokerVenue  a connected live or prop-firm account through the existing ``BrokerAdapter`` (Tradovate, MT5, cTrader, TradeLocker,
               DXtrade). Orders are market orders with the stop and target attached at the broker; ``poll`` notices a broker-side exit.

Simulated venues fill inside the engine (``simulated_fills = True``); the broker venue returns the real fill.
"""
from __future__ import annotations

import math
from typing import Optional

import pandas as pd

from app.bots.models import OpenPos
from app.bots.risk_governor import AccountRulesLite, AccountState


class Venue:
    kind = "paper"
    label = "Bot sandbox"
    simulated_fills = True
    supports_sync = False
    immediate = False                  # True: act on a signal the moment the bar closes and run the session clock (the signal desk)
    anchors_protection = False         # True: the venue sets entry / stop / target from the real fill (the engine then leaves them alone)
    equity: Optional[float] = None     # net liquidation value incl. open P&L when the venue knows it (live broker accounts)

    def update_stop(self, pos: OpenPos, new_stop: float) -> bool:
        """Move the working stop of an open position at the venue. False = not done / not supported (the engine keeps managing the stop itself)."""
        return False

    def held_summary(self) -> Optional[list]:
        """Positions the venue really holds for the bot's instruments (None = unknown / not applicable)."""
        return None

    def sync_state(self, state: AccountState) -> None:  # noqa: D401
        """Overwrite ``state`` from the venue's own source of truth (no-op for the sandbox)."""

    def roll_day(self, day: str) -> None:
        """The bot's first bar of a new trading day (``YYYY-MM-DD``): venues that keep their own day counters move them forward (no-op elsewhere)."""

    def open(self, pos: OpenPos, *, symbol_hint: str = "") -> tuple[bool, Optional[float], str, str]:
        return True, None, "", ""

    def close(self, pos: OpenPos, price: float, reason: str) -> tuple[bool, Optional[float], str]:
        return True, None, ""

    def poll(self, pos: OpenPos) -> Optional[dict]:
        return None

    def book(self, trade: dict) -> None:
        return None

    def flatten_all(self) -> None:
        return None

    def describe(self) -> dict:
        return {"kind": self.kind, "label": self.label}


class PaperVenue(Venue):
    kind = "paper"
    label = "Bot sandbox (own paper account)"


class DemoVenue(Venue):
    """Books into app.demo_account (the shared T58 demo prop account). Sizing reads the account's true balance / floor / day state."""
    kind = "demo"
    label = "T58 Demo account"
    supports_sync = True

    def _acct(self):
        from app.demo_account import account as demo
        return demo.load()

    def roll_day(self, day: str) -> None:
        from app.demo_account import account as demo
        demo.roll_day(day)

    def sync_state(self, state: AccountState) -> None:
        a = self._acct()
        rules = a.rules
        state.rules = AccountRulesLite.from_v2(rules)
        state.balance, state.start_balance, state.floor = float(a.balance), float(a.start_balance), float(a.floor)
        state.eod_high, state.day_start = float(a.eod_high), float(a.day_start)
        if state.day and a.day and a.day != state.day:
            # the demo account has not seen today yet (no trade booked, no roll): today starts from the current balance and nothing is stopped
            state.day_start = float(a.balance)
            state.eod_high = max(float(a.eod_high), float(a.balance))
        state.peak_equity = max(state.peak_equity, state.balance)
        if a.status == "active" and getattr(a, "phase", "evaluation") == "funded":
            state.phase = "funded"                       # the demo account was moved on to its funded stage by its owner
            state.last_payout_balance = float(a.last_payout_balance or a.start_balance)
        elif a.status == "active" and state.phase not in ("funded",):
            state.phase = "evaluation"
        elif a.status == "breached":
            state.phase = "breached"
        elif a.status == "passed" and state.phase == "evaluation":
            state.phase = "passed"
        state.stopped_today = bool(a.day_stopped) and not (state.day and a.day and a.day != state.day)

    def book(self, trade: dict) -> None:
        from app.demo_account import account as demo
        demo.record_trade(float(trade["pnl"]), root=trade.get("symbol", ""), side=trade.get("side", ""), qty=float(trade.get("qty", 1)),
                          entry=trade.get("entry"), exit=trade.get("exit"), why=f"{trade.get('bot', 'bot')}: {trade.get('leg', '')} ({trade.get('reason', '')})",
                          source="bot", closed_at=str(trade.get("exit_time") or ""), day=trade.get("day") or None,
                          opened_at=str(trade.get("entry_time") or ""),
                          extra={"bot": trade.get("bot", ""), "leg": trade.get("leg", ""), "strategy": trade.get("leg", ""), "risk": trade.get("risk"),
                                 "r_multiple": trade.get("r_multiple"), "kind": trade.get("kind", ""), "reason": trade.get("reason", "")})

    owns_payouts = True

    def request_payout(self) -> dict:
        from app.demo_account import account as demo
        return demo.request_payout()

    def describe(self) -> dict:
        a = self._acct()
        return {"kind": self.kind, "label": f"T58 Demo ${a.size / 1000:,.0f}K", "status": a.status, "balance": a.balance}


class BrokerVenue(Venue):
    """A connected live / prop-firm account. ``adapter`` is a connected ``BrokerAdapter``; ``symbol`` the broker's own contract root ("MNQ").

    Everything that decides whether real money is placed correctly lives here:

      SIZE      The engine sizes in contracts of a ``kind`` (mini | micro) of a research instrument. The broker symbol may be a different contract (the
                micro MNQ for the research NQ). The order quantity is ``floor(engine dollars-per-point / broker dollars-per-point)`` and an order whose
                exposure differs from the engine's by more than a rounding error is REFUSED, never sent: 3 minis are 30 micros, not 3.
      SYMBOL    A root resolves to the front-month contract at the broker. The contract a position was opened on is stored on the position
                (``OpenPos.contract``), so polling, stop moves and the close always address that contract, also after a roll.
      PRICES    Stops and targets are snapped to the contract's tick (a stop off the tick is rejected by the exchange) and never moved AWAY from the
                entry by the snap. They are anchored on the real fill: the order goes out with the best estimate, then the stop is re-anchored to the fill.
      STOP      A position never exists without a broker-side stop. After the fill the venue reads the broker back; a stop that is not there is
                re-placed, and if it still cannot be confirmed the position is flattened and the entry reported as failed.
      TRACKING  ``poll`` answers from the broker's own position list (matched by contract and direction, not by an order id), distinguishes "flat" from
                "could not read", confirms a disappearance before believing it, and reports the exit price from the broker's fills.
    """
    kind = "broker"
    simulated_fills = False
    supports_sync = True
    anchors_protection = True          # the venue sets the position's entry / stop / target from the real fill; the engine must not overwrite them

    def __init__(self, adapter, symbol: str, label: str = "Broker account", *, contract_size: float = 2.0, units_per_lot: float | None = None,
                 allow_unprotected: bool = False, confirm_delay: float = 1.5, sleep=None):
        self.adapter, self.symbol, self.label = adapter, symbol, label
        self.contract_size, self.units_per_lot = float(contract_size), units_per_lot
        self.allow_unprotected = bool(allow_unprotected)
        self.confirm_delay = float(confirm_delay)
        self._sleep = sleep or __import__("time").sleep
        self._start_balance: Optional[float] = None
        self.symbol_map: dict = {}               # research instrument (NQ / ES / GC) -> the broker's contract symbol; empty = everything on ``symbol``
        self.equity: Optional[float] = None      # last net liquidation value the broker reported (open P&L included)
        self.open_pnl: float = 0.0
        self.last_open: dict = {}                # details of the most recent open(): filled / flattened / exit_price / message
        self.last_error: str = ""

    # -------------------------------------------------------------------------------------------------------------------- symbols and prices
    def _sym(self, pos: OpenPos) -> str:
        return self.symbol_map.get(pos.symbol, self.symbol)

    def contract_of(self, pos: OpenPos) -> str:
        return pos.contract or self.adapter.resolve_symbol(self._sym(pos))

    def _tick(self, contract: str) -> float:
        try:
            return float(self.adapter.tick_size(contract) or 0.0)
        except Exception:  # noqa: BLE001
            return 0.0

    def snap(self, symbol_or_pos, price: Optional[float], direction: int, kind: str) -> Optional[float]:
        """Round ``price`` to the tick. A stop is rounded TOWARD the entry (a long's stop up, a short's down: the risk never grows past the sized risk);
        a target to the nearest tick."""
        if price is None:
            return None
        sym = self._sym(symbol_or_pos) if isinstance(symbol_or_pos, OpenPos) else str(symbol_or_pos)
        t = self._tick(sym)
        if t <= 0:
            return float(price)
        q = float(price) / t
        if kind == "stop":
            n = math.ceil(q - 1e-9) if direction > 0 else math.floor(q + 1e-9)
        else:
            n = round(q)
        return round(n * t, 6)

    def protect_prices(self, pos: OpenPos, entry: float, tp_dist: Optional[float] = None) -> tuple[float, Optional[float]]:
        """(stop, target) for ``pos`` anchored on ``entry``, tick-snapped. ``tp_dist`` is the sized target distance (taken from the position's own
        entry when not given: pass it once the position's entry has been overwritten with the fill)."""
        d = int(pos.direction)
        stop = self.snap(pos, entry - d * pos.stop_points, d, "stop")
        tp = None
        if pos.tp_price is not None and pos.stop_points:
            dist = float(tp_dist) if tp_dist is not None else abs(float(pos.tp_price) - float(pos.entry_price))
            tp = self.snap(pos, entry + d * dist, d, "target")
        return float(stop), tp

    # -------------------------------------------------------------------------------------------------------------------------------- sizing
    def _point_values(self, pos: OpenPos) -> tuple[float, float]:
        """(dollars per point of ONE engine contract of ``pos.kind``, dollars per point of ONE broker contract)."""
        from app.bots.engine import instrument_costs
        from app.data.instrument_specs import get_instrument_spec
        cs = instrument_costs(pos.symbol)
        mine = float(cs.pv_mini if pos.kind == "mini" else cs.pv_micro)
        root = self._sym(pos)
        try:
            from app.live_deploy.broker_tradovate import contract_root
            spec = get_instrument_spec(contract_root(root))
        except Exception:  # noqa: BLE001
            spec = None
        theirs = float(spec.contract_size) if spec is not None and getattr(spec, "contract_size", 0) else (float(cs.pv_micro) if root.upper().startswith("M") else float(cs.pv_mini))
        return mine, theirs

    def broker_qty(self, pos: OpenPos) -> tuple[float, str]:
        """(whole broker contracts for the engine's position, "" or the reason it cannot be sent)."""
        mine, theirs = self._point_values(pos)
        if mine <= 0 or theirs <= 0:
            return 0.0, "contract size unknown"
        exposure = float(pos.qty) * mine                                 # dollars per point the engine sized
        qty = float(self.adapter.to_broker_qty(exposure, theirs, self.units_per_lot))
        sent = qty * theirs
        if qty < 1:
            return 0.0, "broker quantity rounds to zero: order skipped"
        if sent > exposure * (1 + 1e-9):
            return 0.0, f"size mismatch: {qty:g} x ${theirs:g}/pt is more than the {exposure:g} $/pt sized"
        if sent < exposure * 0.9:
            return 0.0, f"size mismatch: {qty:g} x ${theirs:g}/pt is far below the {exposure:g} $/pt sized"
        return qty, ""

    # --------------------------------------------------------------------------------------------------------------------------------- state
    def sync_state(self, state: AccountState) -> None:
        try:
            s = self.adapter.account_summary() or {}
        except Exception:  # noqa: BLE001
            return
        bal = s.get("balance") if isinstance(s, dict) else None
        if bal is None:
            return
        if self._start_balance is None:
            self._start_balance = float(bal)
        state.balance = float(bal)
        state.peak_equity = max(state.peak_equity, state.balance)
        eq = s.get("equity")
        self.equity = float(eq) if eq is not None else None
        self.open_pnl = float(s.get("open_pnl") or ((self.equity - state.balance) if self.equity is not None else 0.0))

    def _held(self, contract: str, *, strict: bool = True) -> Optional[list]:
        """The broker's open positions on ``contract``; None when the broker could not be read (never confused with "flat")."""
        fn = getattr(self.adapter, "get_open_positions_strict", None) if strict else None
        try:
            return list(fn(contract) if fn else self.adapter.get_open_positions(contract))
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"could not read positions: {exc}"
            return None

    def positions(self, root_or_contract: str) -> Optional[list]:
        return self._held(root_or_contract)

    # ---------------------------------------------------------------------------------------------------------------------------------- open
    def open(self, pos: OpenPos, *, symbol_hint: str = "") -> tuple[bool, Optional[float], str, str]:
        self.last_open = {}
        if getattr(self.adapter, "read_only", False):
            return False, None, "", f"{self.adapter.platform_name} is connected for viewing only; the bot cannot trade through it"
        qty, why = self.broker_qty(pos)
        if qty < 1:
            return False, None, "", why
        contract = self.adapter.resolve_symbol(self._sym(pos))
        protected_order = pos.stop_points > 0 and pos.stop_price > 0
        if protected_order and not getattr(self.adapter, "supports_broker_stops", True) and not getattr(self.adapter, "supports_position_stops", False) \
                and not self.allow_unprotected:
            return False, None, "", f"{self.adapter.platform_name} cannot place a broker-side stop; the bot will not trade an unprotected position"
        d = int(pos.direction)
        stop0, tp0 = self.protect_prices(pos, float(pos.entry_price)) if protected_order else (None, None)
        res = self.adapter.place_market_order(contract, d, qty, sl_price=stop0, tp_price=tp0, comment=f"T58 bot {pos.leg}"[:31])
        if not res.ok:
            return False, None, "", str(res.message or "order rejected")
        filled = float(res.filled if res.filled is not None else qty)
        fill = float(res.price) if res.price else float(pos.entry_price)
        ticket = str(res.ticket or "")
        pos.contract = contract
        tp_dist = abs(float(pos.tp_price) - float(pos.entry_price)) if pos.tp_price is not None else None     # the SIZED distance, before the entry becomes the fill
        if filled < qty - 1e-9:                                           # a part fill: the position (and its risk) is what really filled
            mine, theirs = self._point_values(pos)
            pos.qty = max(int(filled * theirs / mine), 1) if mine > 0 else pos.qty
            self.last_open["partial"] = filled
        pos.entry_price = fill
        if not protected_order:                                           # a swing tranche: intentionally no stop
            pos.ticket, pos.stop_order, pos.target_order = ticket, str(res.stop_order_id or ""), str(res.target_order_id or "")
            self.last_open.update(filled=filled, price=fill)
            return True, fill, ticket, ""
        stop, tp = self.protect_prices(pos, fill, tp_dist)
        pos.stop_price, pos.tp_price = stop, tp
        pos.ticket, pos.stop_order, pos.target_order = ticket, str(res.stop_order_id or ""), str(res.target_order_id or "")
        # re-anchor the broker's stop / target on the real fill (the order carried an estimate)
        if abs(stop - float(stop0)) > 1e-9 or (tp is not None and tp0 is not None and abs(tp - float(tp0)) > 1e-9):
            mod = self.adapter.modify_position_stops(ticket, sl_price=stop, tp_price=tp) if getattr(self.adapter, "supports_position_stops", False) else None
            if mod is not None and not mod.ok:
                self.last_error = f"stop re-anchor refused: {mod.message}"
                pos.stop_price, pos.tp_price = float(stop0), tp0         # the broker still holds the original stop: that is what protects the position
        if getattr(self.adapter, "reports_protection", False) and not self._confirm_protection(pos, contract):
            self._emergency_flatten(pos, contract, "the protective stop could not be confirmed at the broker")
            return False, None, "", "the protective stop could not be confirmed at the broker; the position was flattened"
        self.last_open.update(filled=filled, price=fill)
        return True, fill, ticket, ""

    def _confirm_protection(self, pos: OpenPos, contract: str) -> bool:
        """True when the broker shows a stop on the position; one repair attempt (re-place it) before giving up."""
        for attempt in range(2):
            held = self._held(contract)
            mine = [p for p in (held or []) if p.direction == pos.direction]
            if mine and float(mine[0].sl or 0.0) > 0:
                pos.ticket = str(mine[0].ticket)
                return True
            if attempt == 0:
                self._sleep(self.confirm_delay)
                held = self._held(contract)
                mine = [p for p in (held or []) if p.direction == pos.direction]
                if mine and float(mine[0].sl or 0.0) > 0:
                    pos.ticket = str(mine[0].ticket)
                    return True
                tk = str(mine[0].ticket) if mine else pos.ticket
                try:
                    self.adapter.modify_position_stops(tk, sl_price=pos.stop_price, tp_price=pos.tp_price)
                except Exception:  # noqa: BLE001
                    pass
        return False

    def _emergency_flatten(self, pos: OpenPos, contract: str, why: str) -> None:
        self.last_open = {"flattened": True, "why": why}
        try:
            held = [p for p in (self._held(contract) or []) if p.direction == pos.direction]
            for p in held:
                res = self.adapter.close_position(str(p.ticket))
                if res.ok and res.price:
                    self.last_open["exit_price"] = float(res.price)
            self.adapter.cancel_all_orders(contract)
        except Exception as exc:  # noqa: BLE001
            self.last_open["error"] = str(exc)

    # ---------------------------------------------------------------------------------------------------------------------------------- close
    def close(self, pos: OpenPos, price: float, reason: str) -> tuple[bool, Optional[float], str]:
        contract = self.contract_of(pos)
        held = self._held(contract)
        if held is None:
            return False, None, f"could not read the broker's positions to close {contract}"
        mine = [p for p in held if p.direction == pos.direction]
        if not mine:                                                      # already flat (stopped out a moment ago): nothing to send, never open a reverse
            self.adapter.cancel_all_orders(contract)
            px = self._exit_price(pos, contract)
            return True, px, ""
        res = self.adapter.close_position(str(mine[0].ticket), comment=f"T58 bot exit: {reason}"[:31])
        if not res.ok:
            return False, None, str(res.message or "close rejected")
        for attempt in range(3):                                          # flat means flat: read it back
            again = self._held(contract)
            if again is not None and not [p for p in again if p.direction == pos.direction]:
                break
            self._sleep(self.confirm_delay)
            if attempt == 1:
                for p in [p for p in (again or []) if p.direction == pos.direction]:
                    self.adapter.close_position(str(p.ticket))
        else:
            return False, None, f"the close was accepted but {contract} is still open at the broker"
        self.adapter.cancel_all_orders(contract)
        px = float(res.price) if res.price else self._exit_price(pos, contract)
        return True, px, ""

    def _exit_price(self, pos: OpenPos, contract: str) -> Optional[float]:
        try:
            got = self.adapter.last_exit_fill(contract, pos.direction, pd.Timestamp(pos.entry_time))
        except Exception:  # noqa: BLE001
            got = None
        return float(got[0]) if got else None

    # ----------------------------------------------------------------------------------------------------------------------------------- poll
    def poll(self, pos: OpenPos) -> Optional[dict]:
        """None while the broker still holds the position (or cannot be read); {'closed': True, 'exit_price': ...} once it is gone (stop / target hit,
        or closed by hand); {'reversed': True} when the broker holds the OPPOSITE side."""
        contract = self.contract_of(pos)
        for attempt in range(2):
            held = self._held(contract)
            if held is None:
                return None                                               # unreadable is not flat: keep the position, keep trying
            mine = [p for p in held if p.direction == pos.direction]
            if mine:
                bp = mine[0]
                if str(bp.ticket) != str(pos.ticket):
                    pos.ticket = str(bp.ticket)                           # the broker's position id is the truth (it can change across sessions)
                return None
            if [p for p in held if p.direction != pos.direction]:
                return {"closed": True, "reversed": True, "exit_price": self._exit_price(pos, contract)}
            if attempt == 0:
                self._sleep(self.confirm_delay)                           # a position list can lag a fill: believe "gone" only when it stays gone
        return {"closed": True, "exit_price": self._exit_price(pos, contract)}

    def update_stop(self, pos: OpenPos, new_stop: float) -> bool:
        """Move the broker-side stop (profit lock / break-even). False when the broker refused: the engine then keeps managing the stop itself."""
        if not getattr(self.adapter, "supports_position_stops", False):
            return False
        contract = self.contract_of(pos)
        held = [p for p in (self._held(contract) or []) if p.direction == pos.direction]
        if not held:
            return False
        stop = self.snap(pos, new_stop, pos.direction, "stop")
        res = self.adapter.modify_position_stops(str(held[0].ticket), sl_price=stop, tp_price=pos.tp_price)
        if not res.ok:
            self.last_error = str(res.message)
            return False
        pos.stop_price = float(stop)
        return True

    def roots(self) -> list:
        return sorted({*(self.symbol_map.values() or []), self.symbol})

    def mini_equivalents(self) -> Optional[float]:
        """Everything the ACCOUNT holds at the broker (every instrument, other bots and manual trades included) in mini-contract equivalents: a micro
        counts 1/10 (Lucid: 4 minis or 40 micros, account-wide). None when the broker could not be read."""
        try:
            fn = getattr(self.adapter, "get_open_positions_strict", None) or self.adapter.get_open_positions
            held = list(fn(None))
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"could not read positions: {exc}"
            return None
        return sum(abs(float(p.volume)) * mini_factor(p.symbol) for p in held)

    def held_summary(self) -> Optional[list]:
        """Every position the bot's instruments have at the broker (None when unreadable)."""
        out: list = []
        for root in self.roots():
            got = self._held(root)
            if got is None:
                return None
            out.extend(got)
        return out

    def flatten_all(self) -> None:
        for root in self.roots():
            for attempt in range(3):                     # a read that fails must not pass for "nothing to close"
                try:
                    self.adapter.close_all(root)
                    break
                except Exception as exc:  # noqa: BLE001
                    self.last_error = f"flatten {root} failed: {exc}"
                    if attempt < 2:
                        self._sleep(self.confirm_delay)
            try:
                self.adapter.cancel_all_orders(root)
            except Exception:  # noqa: BLE001
                continue

    def describe(self) -> dict:
        return {"kind": self.kind, "label": self.label, "symbol": self.symbol}


_MICRO_OF = {"MNQ": "NQ", "MES": "ES", "MGC": "GC", "MYM": "YM", "M2K": "RTY", "MCL": "CL", "MBT": "BTC", "MET": "ETH", "SIL": "SI", "M6E": "6E"}


def mini_factor(symbol: str) -> float:
    """Mini-contract equivalents of ONE contract of ``symbol`` (a root or a dated contract): 1.0 for a mini / full-size contract, the point-value ratio
    for a micro (MNQ = 0.1 NQ)."""
    try:
        from app.live_deploy.broker_tradovate import contract_root
        root = contract_root(symbol)
    except Exception:  # noqa: BLE001
        root = str(symbol or "").upper()
    big = _MICRO_OF.get(root)
    if not big:
        return 1.0
    try:
        from app.data.instrument_specs import get_instrument_spec
        a, b = get_instrument_spec(root), get_instrument_spec(big)
        if a is not None and b is not None and getattr(a, "contract_size", 0) and getattr(b, "contract_size", 0):
            return float(a.contract_size) / float(b.contract_size)
    except Exception:  # noqa: BLE001
        pass
    return 0.1


def venue_for(cfg_account, *, adapter=None) -> Venue:
    """Venue for a bot's AccountLink. ``adapter`` is only needed for the broker venue (the caller builds + connects it)."""
    if cfg_account.venue == "signal":
        from app.bots.signal_desk import SignalVenue
        return SignalVenue(account_label=cfg_account.account_id)
    if cfg_account.venue == "demo":
        return DemoVenue()
    if cfg_account.venue == "broker":
        if adapter is None:
            raise ValueError("a broker venue needs a connected account")
        return BrokerVenue(adapter, cfg_account.broker_symbol, label=f"Broker · {cfg_account.broker_symbol}")
    return PaperVenue()
