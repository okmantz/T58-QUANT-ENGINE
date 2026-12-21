"""The Signal desk: a bot decides, a person trades.

For accounts at firms that ban automated order placement (Alpha Futures and others, see app/prop/automation_policy.py). Nothing here can send an
order. The bot runs on live prices exactly as it would on a broker, and every decision becomes a TICKET: what to buy or sell, how many, where the
stop and target go, when to move the stop and when to get out. The person places it in the firm's own platform and types in the fills.

Bookkeeping. The bot first books each trade at its own model price. When the person's result is known, the difference is applied to the bot's
account (balance, day P&L, floor), so position sizing and the daily stop follow the REAL account, and the trade ledger shows the real fills.
Tickets the person has not confirmed are shown as unconfirmed and carry the model's numbers until then.
"""
from __future__ import annotations

import json
import math
import uuid
from datetime import datetime
from typing import Optional

from app.bots import store
from app.bots.models import OpenPos, now_iso
from app.bots.venues import Venue

CHASE_FRACTION = 0.25                # do not chase an entry more than this share of the stop distance past the signal price
STOP_NOTICE_FRACTION = 0.25          # tell the person to move the stop once it has moved this share of the original stop distance
_MICRO = {"NQ": "MNQ", "ES": "MES", "GC": "MGC"}
_HEDGE_GROUP = {"NQ": "equity", "ES": "equity", "GC": "gold"}
_TICK = {"NQ": 0.25, "ES": 0.25, "GC": 0.1}


def on_tick(symbol: str, price: float, toward: int = 0) -> float:
    """A price that can actually be typed into an order: nearest tick, or (``toward`` +1 / -1) the tick below / above it."""
    tick = _TICK.get(symbol, 0.01)
    n = float(price) / tick
    n = math.floor(n + 1e-9) if toward > 0 else math.ceil(n - 1e-9) if toward < 0 else round(n)
    return round(n * tick, 2)
ACTIVE = ("live", "closing")


# ------------------------------------------------------------------------------------------------------------------------- storage
def _put(cx, t: dict) -> None:
    t["updated"] = now_iso()
    cx.execute("INSERT OR REPLACE INTO tickets(id, bot_id, status, created, body) VALUES(?,?,?,?,?)",
               (t["id"], t["bot_id"], t["status"], t["created"], json.dumps(t)))


def get_ticket(ticket_id: str) -> Optional[dict]:
    cx = store.connect()
    try:
        row = cx.execute("SELECT body FROM tickets WHERE id=?", (ticket_id,)).fetchone()
        return json.loads(row["body"]) if row else None
    finally:
        cx.close()


def list_tickets(bot_id: Optional[str] = None, *, limit: int = 100) -> list[dict]:
    """Newest first. Active tickets are always included, however old."""
    cx = store.connect()
    try:
        where, args = ("WHERE bot_id=?", [bot_id]) if bot_id else ("", [])
        rows = cx.execute(f"SELECT body FROM tickets {where} ORDER BY created DESC, rowid DESC LIMIT ?", [*args, int(limit)]).fetchall()
        return [json.loads(r["body"]) for r in rows]
    finally:
        cx.close()


def update_ticket(ticket_id: str, fn) -> Optional[dict]:
    with store._Tx() as cx:
        row = cx.execute("SELECT body FROM tickets WHERE id=?", (ticket_id,)).fetchone()
        if row is None:
            return None
        t = json.loads(row["body"])
        fn(t)
        _put(cx, t)
        return t


def delete_bot_tickets(bot_id: str) -> None:
    with store._Tx() as cx:
        cx.execute("DELETE FROM tickets WHERE bot_id=?", (bot_id,))


def _notify(title: str, text: str) -> None:
    try:
        from app.web.notifications import send_alert
        send_alert(title, text)
    except Exception:  # noqa: BLE001 -- an alert channel problem must never stop the bot
        pass


def _status(t: dict) -> str:
    if t.get("skipped"):
        return "skipped" if t.get("model_closed") else "live"
    if t.get("your_pnl") is not None:
        return "done" if t.get("model_closed") else "live"
    return "closing" if t.get("model_closed") else "live"


def _side(t: dict) -> str:
    return "BUY" if t["direction"] > 0 else "SELL"


def entry_message(t: dict) -> tuple:
    """(subject, body) of a new trade. The subject alone is enough to act on; the body's first line is the action."""
    target = f" | target {t['target']:,.2f}" if t.get("target") else ""
    subject = f"{_side(t)} {t['qty']} {t['contract']} @ {t['model_entry']:,.2f} | stop {t['stop']:,.2f}{target}"
    lines = [f"{_side(t)} {t['qty']} {t['contract']}",
             f"ENTRY   {t['model_entry']:,.2f}   (skip it past {t['chase_limit']:,.2f})",
             f"STOP    {t['stop']:,.2f}   ({t['stop_points']:g} pts)"]
    lines.append(f"TARGET  {t['target']:,.2f}   ({t['target_points']:g} pts)" if t.get("target") else "TARGET  none: wait for the EXIT message")
    if t.get("risk"):
        lines.append(f"RISK    ${t['risk']:,.0f}")
    late = int(t.get("delay_minutes") or 0)
    if late:
        lo, hi = sorted((t["stop"], t["chase_limit"]))
        subject = f"DELAYED {late}m, CHECK PRICE: {subject}"
        lines[1:1] = [f"PRICES ARE ABOUT {late} MIN OLD. Look at the live price on your platform first.",
                      f"Enter only if it is between {lo:,.2f} and {hi:,.2f}. Otherwise skip this one."]
        lines.append(f"Set the stop and target with your entry: move-stop and exit messages also arrive about {late} min late.")
    return subject, "\n".join(lines)


def _late_note(t: dict) -> str:
    late = int(t.get("delay_minutes") or 0)
    return f"\nThis message is about {late} min behind the market: check your live price." if late else ""


def _clock() -> str:
    return datetime.now().astimezone().strftime("%I:%M %p %Z").lstrip("0")


# --------------------------------------------------------------------------------------------------------------------------- venue
class SignalVenue(Venue):
    """Fills are modelled from the live bars (like paper), every action is also written out for a person to carry out."""
    kind = "signal"
    label = "Signal desk (you place the trades)"
    simulated_fills = True
    immediate = True                 # decide and tell the person the moment the bar closes; run the session clock
    owns_payouts = True              # a real account: the person requests payouts, the bot never assumes one

    def __init__(self, bot_id: str = "", bot_name: str = "", account_label: str = "", notify: bool = True, practice: bool = False):
        self.bot_id, self.bot_name, self.account_label, self.notify = bot_id, bot_name, account_label, notify
        self.delay_seconds = 0                       # set by the feed loop when the exchange data runs late
        self.practice = practice                     # delayed prices: tickets are for learning the desk, never for trading

    def bind(self, cfg) -> "SignalVenue":
        self.bot_id, self.bot_name = cfg.id, cfg.name
        self.account_label = cfg.account.account_id
        return self

    def request_payout(self) -> dict:
        return {"ok": False}

    def _alert(self, title: str, text: str) -> None:
        if self.notify and not self.practice:      # practice signals are late: they must not buzz your phone like a real one
            who = " · ".join(x for x in (self.bot_name, self.account_label) if x)
            _notify(title, f"{text}\n{who} · sent {_clock()}")

    def hedge_conflict(self, symbol: str, direction: int) -> str:
        """Opposite positions on correlated contracts, across any of your signal-desk accounts, are hedging: firms ban it."""
        for t in list_tickets(limit=200):
            if t.get("status") != "live" or t.get("skipped") or t.get("your_pnl") is not None or bool(t.get("practice")) != self.practice:
                continue
            if _HEDGE_GROUP.get(t["symbol"]) == _HEDGE_GROUP.get(symbol) and int(t["direction"]) == -int(direction):
                return f"would hedge the open {t['contract']} ticket on {t['bot_name']} (firms ban opposite positions across your accounts)"
        return ""

    def open(self, pos: OpenPos, *, symbol_hint: str = ""):
        why = self.hedge_conflict(pos.symbol, pos.direction)
        if why:
            return False, None, "", why
        d = int(pos.direction)
        tid = uuid.uuid4().hex[:12]
        contract = _MICRO.get(pos.symbol, pos.symbol) if pos.kind == "micro" else pos.symbol
        t = {"id": tid, "bot_id": self.bot_id, "bot_name": self.bot_name, "account": self.account_label, "created": now_iso(),
             "signal_time": pos.entry_time, "leg": pos.leg, "symbol": pos.symbol, "contract": contract, "kind": pos.kind, "qty": int(pos.qty),
             "direction": d, "side": "long" if d > 0 else "short", "model_entry": on_tick(pos.symbol, pos.entry_price),
             "chase_limit": on_tick(pos.symbol, pos.entry_price + d * CHASE_FRACTION * pos.stop_points, toward=d),
             "stop_points": round(pos.stop_points, 2), "stop": on_tick(pos.symbol, pos.stop_price),
             "stop_notified": on_tick(pos.symbol, pos.stop_price),
             "target": on_tick(pos.symbol, pos.tp_price) if pos.tp_price else None,
             "target_points": round(abs(pos.tp_price - pos.entry_price), 2) if pos.tp_price else None,
             "risk": round(pos.risk_dollars, 2), "status": "live", "model_closed": False, "model_exit": None, "model_pnl": None,
             "exit_reason": "", "your_entry": None, "your_exit": None, "your_qty": None, "your_pnl": None, "skipped": False,
             "day": "", "applied": False, "practice": self.practice,
             "delay_minutes": int(round(self.delay_seconds / 60.0))}
        with store._Tx() as cx:
            _put(cx, t)
        self._alert(*entry_message(t))
        return True, None, tid, ""

    def update_stop(self, pos: OpenPos, new_stop: float) -> bool:
        if not pos.ticket:
            return False
        moved = {}

        def fn(t):
            t["stop"] = on_tick(t["symbol"], new_stop)
            if abs(t["stop"] - t["stop_notified"]) >= STOP_NOTICE_FRACTION * max(t["stop_points"], 1e-9):
                t["stop_notified"] = t["stop"]
                moved.update(t)

        update_ticket(pos.ticket, fn)
        if moved and not moved.get("skipped"):
            self._alert(f"MOVE STOP on {moved['contract']} to {moved['stop']:,.2f}",
                        f"MOVE STOP to {moved['stop']:,.2f}\n{moved['contract']} {moved['side']}: change the stop order only" + _late_note(moved))
        return True

    def poll(self, pos: OpenPos) -> Optional[dict]:
        """The person already got out (or never got in): the bot's model position closes too."""
        t = get_ticket(pos.ticket) if pos.ticket else None
        if not t or t.get("model_closed"):
            return None
        if t.get("skipped"):
            return {"exit_price": t["model_entry"], "why": "you skipped this trade"}
        if t.get("your_pnl") is not None:
            return {"exit_price": t.get("your_exit") or t["model_entry"], "why": "you closed this trade"}
        return None

    def book(self, trade: dict) -> None:
        tid = trade.get("ticket")
        if not tid:
            return
        before = get_ticket(tid)
        if before is None:
            return

        def fn(t):
            t.update(model_closed=True, model_exit=trade.get("exit"), model_pnl=float(trade.get("pnl") or 0.0),
                     exit_reason=str(trade.get("reason") or ""), day=str(trade.get("day") or ""))
            t["status"] = _status(t)

        update_ticket(tid, fn)
        if not before.get("skipped") and before.get("your_pnl") is None:
            self._alert(f"EXIT {before['contract']} NOW (close the {before['side']}, about {trade.get('exit'):,.2f})",
                        f"EXIT {before['contract']} NOW\nClose the {before['side']} at market, about {trade.get('exit'):,.2f}\nWhy: {trade.get('reason')}" + _late_note(before))

    def flatten_all(self) -> None:
        return None

    def describe(self) -> dict:
        return {"kind": self.kind, "label": self.label, "account": self.account_label}


# ------------------------------------------------------------------------------------------------------------- the person's fills
def _costs(symbol: str, kind: str) -> tuple[float, float]:
    from app.bots.engine import instrument_costs
    cs = instrument_costs(symbol)
    return (cs.pv_mini, cs.comm_mini) if kind == "mini" else (cs.pv_micro, cs.comm_micro)


def record(ticket_id: str, action: str, *, price: Optional[float] = None, qty: Optional[int] = None, pnl: Optional[float] = None) -> dict:
    """``action``: "entry" (your fill price), "exit" (your exit price, or ``pnl`` straight from the platform), "skip" (you did not take it),
    "undo" (clear what you typed, while it has not been applied yet). Returns {"ok", "error", "ticket"}."""
    t = get_ticket(ticket_id)
    if t is None:
        return {"ok": False, "error": "Unknown ticket."}
    if t.get("applied"):
        return {"ok": False, "error": "This ticket is already booked. Use 'Match my account' to correct the balance."}
    ref = float(t["model_entry"])

    def sane(x) -> bool:
        return x is not None and x > 0 and abs(x - ref) <= ref * 0.2

    if action == "entry":
        if not sane(price):
            return {"ok": False, "error": f"Enter your fill price (the signal was {ref:,.2f})."}
        def fe(x):
            x.update(your_entry=float(price), your_qty=int(qty or x["qty"]), skipped=False)
            x["status"] = _status(x)

        t = update_ticket(ticket_id, fe)
    elif action == "exit":
        entry = t.get("your_entry")
        n = int(qty or t.get("your_qty") or t["qty"])
        if pnl is None:
            if entry is None:
                return {"ok": False, "error": "Log your entry price first (or type the P&L your platform shows)."}
            if not sane(price):
                return {"ok": False, "error": "Enter your exit price."}
            pv, comm = _costs(t["symbol"], t["kind"])
            pnl = t["direction"] * (float(price) - float(entry)) * n * pv - comm * n
        if abs(float(pnl)) > 1_000_000:
            return {"ok": False, "error": "That P&L looks wrong."}

        def fx(x):
            x.update(your_exit=float(price) if sane(price) else None, your_pnl=round(float(pnl), 2), your_qty=n, skipped=False)
            x["status"] = _status(x)

        t = update_ticket(ticket_id, fx)
    elif action == "skip":
        def fs(x):
            x.update(skipped=True, your_entry=None, your_exit=None, your_pnl=None)
            x["status"] = _status(x)

        t = update_ticket(ticket_id, fs)
    elif action == "undo":
        def fu(x):
            x.update(skipped=False, your_entry=None, your_exit=None, your_pnl=None, your_qty=None)
            x["status"] = _status(x)

        t = update_ticket(ticket_id, fu)
    else:
        return {"ok": False, "error": "Unknown action."}
    return {"ok": True, "ticket": t}


def pending_adjustments(bot_id: str) -> list[dict]:
    """Tickets whose real result is known and not yet applied to the bot's account."""
    return [t for t in list_tickets(bot_id, limit=500)
            if t.get("model_closed") and not t.get("applied") and (t.get("skipped") or t.get("your_pnl") is not None)]


def adjustment_of(t: dict) -> float:
    real = 0.0 if t.get("skipped") else float(t.get("your_pnl") or 0.0)
    return round(real - float(t.get("model_pnl") or 0.0), 2)


def apply_delta(state: dict, delta: float, day: str) -> None:
    """Move a bot account (the ``AccountState`` fields as a dict) by ``delta`` dollars booked on trading day ``day``."""
    if not state or not delta:
        return
    state["balance"] = float(state.get("balance", 0.0)) + delta
    if day and state.get("day") and day != state["day"]:          # an earlier session's result: today's P&L must not move
        state["day_start"] = float(state.get("day_start", 0.0)) + delta
        state["eod_high"] = max(float(state.get("eod_high", 0.0)), state["balance"])
    state["peak_equity"] = max(float(state.get("peak_equity", 0.0)), state["balance"])
    if state["balance"] <= float(state.get("floor", 0.0)):
        state["phase"] = "breached"


_ACCOUNT_KEYS = ("balance", "day_start", "eod_high", "peak_equity", "phase", "day", "floor", "start_balance")


def settle_engine(eng) -> int:
    """Apply every known real result to a RUNNING bot (called by the feed loop). Returns how many were applied."""
    todo = pending_adjustments(eng.cfg.id)[::-1]                   # oldest first
    if not todo:
        return 0
    for t in todo:
        delta = adjustment_of(t)
        state = {k: getattr(eng.acct, k) for k in _ACCOUNT_KEYS}
        apply_delta(state, delta, t.get("day", ""))
        if t.get("set_floor"):
            state["floor"] = float(t["set_floor"])
        for k, v in state.items():
            setattr(eng.acct, k, v)
        if t.get("day") and t["day"] == eng.rt.day_key:
            eng.rt.day_realised += delta
        eng.arbiter.adjust(t.get("day") or eng.rt.day_key, delta)
        eng._event("info", f"{t['contract']}: booked {'a correction' if t.get('sync') else 'your result'} "
                           f"({'skipped' if t.get('skipped') else '$%+.2f' % t['your_pnl']}), "
                           f"balance ${eng.acct.balance:,.2f}.")
    eng._persist_state()
    for t in todo:
        update_ticket(t["id"], lambda x: x.update(applied=True))
    return len(todo)


def settle_stopped(bot_id: str) -> int:
    """The same for a bot that is not running."""
    todo = pending_adjustments(bot_id)[::-1]
    if not todo:
        return 0

    def fn(rec):
        st = rec["runtime"].get("state") or {}
        for t in todo:
            apply_delta(st, adjustment_of(t), t.get("day", ""))
            if st and t.get("set_floor"):
                st["floor"] = float(t["set_floor"])
        rec["runtime"]["state"] = st

    if store.update_bot(bot_id, fn) is None:
        return 0
    for t in todo:
        update_ticket(t["id"], lambda x: x.update(applied=True))
    return len(todo)


def overlay_trades(trades: list, tickets: list) -> list:
    """The bot's ledger with the person's real fills in place of the model's. Skipped tickets are not trades and drop out."""
    by_id = {t["id"]: t for t in tickets}
    out = []
    for row in trades:
        t = by_id.get(row.get("ticket") or "")
        if t is None:
            out.append(row)
            continue
        if t.get("skipped"):
            continue
        r = dict(row)
        if t.get("your_pnl") is not None:
            r.update(pnl=t["your_pnl"], filled="yours", model_pnl=row.get("pnl"), qty=t.get("your_qty") or row.get("qty"),
                     entry=t.get("your_entry") or row.get("entry"), exit=t.get("your_exit") or row.get("exit"),
                     r_multiple=round(t["your_pnl"] / row["risk"], 2) if row.get("risk") else row.get("r_multiple"))
        else:
            r["filled"] = "model (unconfirmed)"
        out.append(r)
    return out


def pending_summary() -> dict:
    """What is waiting for YOU right now (a new entry, or a position to close). Shown as a banner on every page, desktop and phone."""
    waiting = [t for t in list_tickets(limit=30) if not t.get("sync") and not t.get("practice")
               and (t.get("status") == "closing" or (t.get("status") == "live" and not t.get("skipped") and t.get("your_pnl") is None
                                                     and t.get("your_entry") is None))]
    if not waiting:
        return {"count": 0, "line": "", "id": ""}
    t = waiting[0]
    if t["status"] == "closing":
        call = f"EXIT {t['contract']} NOW"
    else:
        late = int(t.get("delay_minutes") or 0)
        call = (f"DELAYED {late}m, check price: " if late else "") + f"{_side(t)} {t['qty']} {t['contract']} @ {t['model_entry']:,.2f} · stop {t['stop']:,.2f}" + (f" · target {t['target']:,.2f}" if t.get("target") else "")
    return {"count": len(waiting), "line": f"{call} · {t.get('bot_name', '')}", "id": f"{t['id']}:{t['status']}"}
