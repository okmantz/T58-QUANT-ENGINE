"""A scripted in-memory futures broker for the live-execution tests: positions, a working stop per position, fills with slippage, outages."""
from __future__ import annotations

import pandas as pd

from app.live_deploy.broker_base import BrokerAdapter, ConnectionResult, OpenPosition, OrderResult


class FakeBroker(BrokerAdapter):
    platform_name = "FakeBroker"
    supports_broker_stops = True
    supports_position_stops = True
    reports_protection = True

    def __init__(self, *, fill_slip: float = 0.0, tick: float = 0.25, contract_size: float = 2.0, balance: float = 50_000.0):
        self.fill_slip, self.tick, self.balance = fill_slip, tick, balance
        self.positions: list[OpenPosition] = []
        self.orders_sent: list[dict] = []
        self.closed: list[tuple] = []
        self.unreadable = False
        self.refuse_stop_modify = False
        self.drop_stop_on_fill = False
        self.last_price = 20_000.0
        self._id = 100
        self.exit_fills: list[tuple] = []
        self.equity_override = None

    # --- connection / account
    def connect(self): return ConnectionResult(True, "ok", balance=self.balance)
    def disconnect(self): pass
    def is_alive(self): return True
    def account_summary(self):
        open_pnl = sum((self.last_price - p.open_price) * p.direction * p.volume * 2.0 for p in self.positions)
        eq = self.equity_override if self.equity_override is not None else self.balance + open_pnl
        return {"balance": self.balance, "equity": eq, "open_pnl": eq - self.balance}

    # --- helpers the venue relies on
    def resolve_symbol(self, symbol): return symbol if symbol[-1].isdigit() else symbol + "Z6"
    def tick_size(self, symbol): return self.tick
    def to_broker_qty(self, units, contract_size, units_per_lot):
        if not contract_size or contract_size <= 0:
            return 0.0
        return float(int(units / contract_size + 1e-9))
    def fetch_completed_bars(self, symbol, timeframe_minutes, count): return pd.DataFrame()

    # --- positions / orders
    def get_open_positions(self, symbol=None):
        if self.unreadable:
            raise RuntimeError("broker unreachable")
        return [p for p in self.positions if symbol is None or p.symbol.startswith(symbol) or symbol.startswith(p.symbol.rstrip("0123456789Z"))]
    get_open_positions_strict = get_open_positions

    def place_market_order(self, symbol, direction, volume, *, sl_price=None, tp_price=None, comment=""):
        self.orders_sent.append(dict(symbol=symbol, direction=direction, volume=volume, sl=sl_price, tp=tp_price))
        self._id += 1
        fill = self.last_price + direction * self.fill_slip
        self.positions.append(OpenPosition(ticket=str(self._id), symbol=symbol, direction=direction, volume=float(volume), open_price=fill,
                                           sl=0.0 if self.drop_stop_on_fill else float(sl_price or 0.0), tp=float(tp_price or 0.0),
                                           open_time=pd.Timestamp.now(tz="UTC"), profit=0.0))
        return OrderResult(True, "filled", ticket=str(self._id), price=fill, volume=float(volume), filled=float(volume))

    def modify_position_stops(self, ticket, sl_price=None, tp_price=None):
        if self.refuse_stop_modify:
            return OrderResult(False, "refused")
        for p in self.positions:
            if p.ticket == str(ticket):
                if sl_price is not None:
                    p.sl = float(sl_price)
                if tp_price is not None:
                    p.tp = float(tp_price)
                return OrderResult(True, "modified", ticket=str(ticket))
        return OrderResult(False, "no such position")

    def close_position(self, ticket, comment=""):
        for p in list(self.positions):
            if p.ticket == str(ticket):
                self.positions.remove(p)
                px = self.last_price - p.direction * self.fill_slip
                self.closed.append((p.symbol, p.direction, p.volume, px))
                return OrderResult(True, "closed", ticket=str(ticket), price=px)
        return OrderResult(False, "no such position")

    def close_all(self, symbol=None):
        return [self.close_position(p.ticket) for p in list(self.get_open_positions(symbol))]
    def cancel_all_orders(self, symbol=None): return 0
    def get_pending_orders(self, symbol=None): return []
    def last_exit_fill(self, symbol, direction, since=None):
        return self.exit_fills[-1] if self.exit_fills else None

    # --- test controls
    def hit_stop(self, price=None):
        """The broker fills the working stop of every position (the position disappears with an exit fill at the stop)."""
        for p in list(self.positions):
            px = price if price is not None else p.sl
            self.positions.remove(p)
            self.exit_fills.append((float(px), float(p.volume)))
