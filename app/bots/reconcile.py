"""Restart reconciliation: a bot that was stopped, crashed or redeployed must not forget what it holds, and must not trust its memory over the broker.

``reconcile(engine, venue)`` compares the engine's persisted positions (restored from SQLite) with the broker and fixes the difference, never silently:

  * position in the bot's state AND at the broker   -> kept; quantity / ticket refreshed from the broker.
  * position in the bot's state, GONE at the broker -> it was closed while the bot was down (stop, target or by hand). The lane is cleared; no P&L is
                                                       invented: the event says so and the account balance is re-read from the broker.
  * position at the broker the bot does not know    -> an ORPHAN. It is adopted (so the bot's flatten rules and the arbiter's slot see it) with the broker's
                                                       own stop if it has one, and flagged loudly. It is never closed or opened without a rule saying so.
  * working orders at the broker the bot did not place with this tag are reported, not cancelled.

The arbiter's slots are then rebuilt from the result and the day ledger is raised to the bot's persisted day counters. For simulated venues there is no
broker to ask: only the arbiter is rebuilt from the restored lanes. Returns the list of messages (also written to the bot's event log).
"""
from __future__ import annotations

import pandas as pd

from app.bots.models import OpenPos, now_iso


def _broker_symbol(venue, sym: str) -> str:
    return getattr(venue, "symbol_map", {}).get(sym, getattr(venue, "symbol", sym))


def _same_contract(held_symbol: str, wanted: str, root: str) -> bool:
    """The broker's position symbol matches the contract the bot opened (an exact contract, MNQZ6) or its root (MNQ) when no contract was recorded."""
    h, w = str(held_symbol).upper(), str(wanted).upper()
    if h == w:
        return True
    try:
        from app.live_deploy.broker_tradovate import is_contract_of
        return bool(is_contract_of(h, w)) or bool(is_contract_of(h, str(root).upper()))
    except Exception:  # noqa: BLE001
        return h.startswith(str(root).upper())


def _broker_units(venue, pos: OpenPos) -> float:
    try:
        return float(venue.broker_qty(pos)[0])
    except Exception:  # noqa: BLE001
        return float(pos.qty)


def _verify_stop(eng, venue, pos: OpenPos, bp, say) -> None:
    """A restored position must still have its protective stop at the broker. When the broker shows none, one is placed from the bot's own stop price."""
    if pos.stop_points <= 0 or pos.stop_price <= 0:
        return                                          # a swing tranche (no stop by design)
    if float(bp.sl or 0.0) > 0:
        pos.stop_price = float(bp.sl)                  # the broker's working stop is the truth (a moved profit-lock stop survives a restart)
        if bp.tp:
            pos.tp_price = float(bp.tp)
        return
    if not getattr(venue.adapter, "reports_protection", False):
        return                                          # this broker does not report stops: nothing to compare against
    try:
        ok = venue.update_stop(pos, float(pos.stop_price))
    except Exception:  # noqa: BLE001
        ok = False
    say("warn" if ok else "error", f"Reconcile: {pos.symbol} had NO stop at the broker; " + ("it was re-placed." if ok else "re-placing it FAILED. Close the position by hand or the bot will flatten it."))
    if not ok:
        _emergency_stop(eng, venue, pos, say)


def _emergency_stop(eng, venue, pos: OpenPos, say) -> None:
    """An unprotected position (an orphan with no stop, or a restored one whose stop vanished): protect it with a stop one bot-stop away from the
    entry, and if even that fails flatten it. Never leave it naked."""
    pts = float(pos.stop_points) or 0.0
    if pts <= 0:
        try:
            pts = float(getattr(eng.cfg, "orphan_stop_points", 0) or 0) or max(abs(float(pos.entry_price)) * 0.004, 1.0)
        except Exception:  # noqa: BLE001
            pts = 1.0
    stop = float(pos.entry_price) - pos.direction * pts
    try:
        ok = venue.update_stop(pos, stop)
    except Exception:  # noqa: BLE001
        ok = False
    if ok:
        pos.stop_price, pos.stop_points = float(stop), pts
        say("warn", f"Reconcile: an emergency stop was placed on {pos.symbol} at {stop:g}.")
        return
    say("error", f"Reconcile: could not protect {pos.symbol}; flattening it.")
    try:
        venue.flatten_all()
    except Exception:  # noqa: BLE001
        pass


def reconcile(eng, venue) -> list[str]:
    msgs: list[str] = []
    day = eng.rt.day_key or ""

    def say(kind: str, text: str) -> None:
        msgs.append(text)
        eng._event(kind, text)

    if not getattr(venue, "simulated_fills", True):
        adapter = venue.adapter
        held = venue.held_summary() if hasattr(venue, "held_summary") else None          # None = the broker could not be read (never mistaken for flat)
        if held is None:
            say("warn", "Reconcile: could not read the broker's positions. The saved state is kept and nothing is adopted or cleared; check the account by hand.")
        else:
            used: set = set()
            for sym, lane in eng.lanes.items():
                bsym = _broker_symbol(venue, sym)
                if lane.pos is not None:
                    want = (lane.pos.contract or bsym)
                    cand = [p for p in held if int(p.direction) == int(lane.pos.direction) and id(p) not in used and _same_contract(p.symbol, want, bsym)]
                    if not cand:
                        say("warn", f"Reconcile: {lane.pos.leg} {sym} was open in the bot but is gone at the broker (closed while the bot was down: stop, target or manual). "
                                    f"Lane cleared; P&L is not guessed, balance is re-read from the broker.")
                        eng.arbiter.release(eng.cfg.id, lane.pos.leg)
                        lane.pos = None
                        lane.pending = None
                    else:
                        bp = cand[0]
                        used.add(id(bp))
                        lane.pos.ticket = str(bp.ticket)                       # position ids can change between sessions: the broker's current one wins
                        lane.pos.contract = lane.pos.contract or str(bp.symbol)
                        if abs(float(bp.volume) - _broker_units(venue, lane.pos)) > 1e-9 and getattr(venue, "contract_size", 0):
                            say("warn", f"Reconcile: {sym} quantity differs (bot {lane.pos.qty} units = {_broker_units(venue, lane.pos):g} at the broker, broker holds {bp.volume}). "
                                        f"The broker's figure is trusted for the flatten; check the account.")
                        _verify_stop(eng, venue, lane.pos, bp, say)
                for bp in held:
                    if id(bp) in used or not _same_contract(bp.symbol, bsym, bsym) or lane.pos is not None:
                        continue
                    stop = float(bp.sl or 0.0)
                    lane.pos = OpenPos(leg="(adopted at restart)", symbol=sym, direction=int(bp.direction), kind="micro", qty=int(round(float(bp.volume))),
                                       entry_time=pd.Timestamp(bp.open_time).isoformat(), entry_price=float(bp.open_price), stop_price=stop,
                                       tp_price=float(bp.tp) if bp.tp else None, risk_dollars=0.0, stop_points=abs(float(bp.open_price) - stop) if stop else 0.0,
                                       mult=1.0, ticket=str(bp.ticket), broker=True, contract=str(bp.symbol))
                    used.add(id(bp))
                    say("error" if not stop else "warn",
                        f"Reconcile: the broker holds an UNMANAGED {'long' if bp.direction > 0 else 'short'} {bp.volume} {bp.symbol} @ {bp.open_price} that this bot did not "
                        f"know about{'' if stop else ' and it has NO STOP'}. It was adopted so the flatten window and the risk arbiter see it.")
                    if not stop:
                        _emergency_stop(eng, venue, lane.pos, say)
            try:
                for o in adapter.get_pending_orders():
                    say("warn", f"Reconcile: working {o.order_type} order {o.order_id} on {o.symbol} ({o.volume} @ {o.price or o.stop_price}) found at the broker; left untouched.")
            except Exception:  # noqa: BLE001
                pass
            try:
                venue.sync_state(eng.acct)
            except Exception:  # noqa: BLE001
                pass
    # the arbiter mirrors what is really held now
    rows = [{"leg": ln.pos.leg, "symbol": ln.pos.symbol, "direction": ln.pos.direction, "qty": ln.pos.qty, "risk_dollars": ln.pos.risk_dollars,
             "opened": ln.pos.entry_time} for ln in eng.lanes.values() if ln.pos is not None]
    eng.arbiter.sync_open(eng.cfg.id, rows)
    if day:
        eng.arbiter.ensure_day(day, int(eng.rt.day_trades), float(eng.rt.day_realised))
    if rows and not msgs:
        say("info", f"Reconcile: {len(rows)} open position(s) restored from the saved state: " + ", ".join(f"{r['symbol']} {r['leg']}" for r in rows) + ".")
    eng._persist_state()
    return msgs
