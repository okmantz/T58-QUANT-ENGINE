"""BotCopier: mirrors a live bot's broker trades onto follower accounts (copy trading wired to the bots).

The leader is the bot's own broker venue. Every follower is a full ``BrokerVenue`` on its own connected account, so it gets exactly the same
safeguards as the leader: whole-contract sizing with the 10x guard, a broker-side stop that is confirmed after the fill (or the position is
flattened), anchoring on the follower's own fill, and tracking by contract and direction rather than by order id.

A follower holds one copied position PER INSTRUMENT, exactly like the leader's lanes. Every mirror call is matched to the leader's instrument (and
leg): a leader long NQ and short ES gives the follower both positions, and moving the ES stop or closing ES never touches the follower's NQ copy.

  * ``mirror_open``   after the leader's entry fills: each follower is sized (``risk`` / ``multiplier`` / ``fixed``) and sent the same trade with the
                      leader's stop and target distances.
  * ``mirror_stop``   the leader's stop moved (profit lock): each follower's stop moves by the same distance.
  * ``mirror_close``  the leader's position closed (signal, stop, flatten): each follower is closed.
  * ``poll``          followers are watched on their own: a follower stopped out or closed by hand is noticed, booked and cleared.
  * ``flatten_all``   session flatten / halt / breach: every follower position is closed.
  * guard             optional per-follower ``loss_floor`` / ``daily_loss_limit``: the follower's own net liquidation is checked on every poll and a
                      follower that reaches its own limit is flattened and switched off (the leader and the other followers carry on).
  * ``snapshot`` / ``restore`` / ``reconcile``   a restart remembers what each follower holds and checks it against the broker.

A follower can fail (rejected order, no stop, disconnected) without touching the leader or the other followers: the error is logged and after
``MAX_FAILURES`` consecutive failures that follower is switched off until the bot is restarted. A follower is never opened while the leader is flat.
"""
from __future__ import annotations

import math
import threading
from typing import Callable, Optional

from app.bots.models import OpenPos, now_iso
from app.bots.venues import BrokerVenue

MAX_FAILURES = 3
SIZE_MODES = ("risk", "multiplier", "fixed")


class Follower:
    """One follower account. It holds AT MOST ONE copied position PER INSTRUMENT (keyed by the leader's research symbol: "NQ", "ES", "GC"), the same
    shape as the leader's lanes, so a leader long NQ and short ES is mirrored as two positions, and a stop move or a close on one instrument never
    touches the other."""

    def __init__(self, account_id: str, venue: Optional[BrokerVenue], size_mode: str = "multiplier", size_value: float = 1.0, account_size: float = 0.0,
                 label: str = "", enabled: bool = True, pos: Optional[OpenPos] = None, failures: int = 0, note: str = "", pnl_total: float = 0.0,
                 trades: int = 0, positions: Optional[dict] = None, loss_floor: float = 0.0, daily_loss_limit: float = 0.0):
        self.account_id, self.venue = account_id, venue
        self.size_mode, self.size_value, self.account_size = size_mode, size_value, account_size
        self.label, self.enabled, self.failures, self.note = label, enabled, failures, note
        self.pnl_total, self.trades = pnl_total, trades
        self.positions: dict = dict(positions or {})
        if pos is not None:
            self.positions[pos.symbol] = pos
        # the follower's own prop-firm guard (0 = off): net liquidation at or below ``loss_floor`` (plus a small buffer), or a day's loss of
        # ``daily_loss_limit`` from the day's starting equity, flattens THIS follower and switches it off. The leader is never touched.
        self.loss_floor, self.daily_loss_limit = float(loss_floor or 0.0), float(daily_loss_limit or 0.0)
        self.day_key: str = ""
        self.day_start_equity: Optional[float] = None

    # a single-instrument view kept for callers / tests that only ever copy one instrument
    @property
    def pos(self) -> Optional[OpenPos]:
        return next(iter(self.positions.values()), None)

    def holding(self) -> bool:
        return bool(self.positions)

    def to_dict(self) -> dict:
        return {"account_id": self.account_id, "enabled": self.enabled, "failures": self.failures, "note": self.note, "pnl_total": self.pnl_total,
                "trades": self.trades, "positions": {s: p.to_dict() for s, p in self.positions.items()},
                "pos": self.pos.to_dict() if self.pos else None}       # "pos" kept so an older build can still read a snapshot

    def status(self) -> dict:
        d = self.to_dict()
        d.update(label=self.label, size_mode=self.size_mode, size_value=self.size_value, holding=self.holding())
        return d


def _restore_positions(d: dict) -> dict:
    """{symbol: OpenPos} from a saved follower snapshot (new ``positions`` dict, or the old single ``pos``)."""
    out: dict = {}
    for sym, pd_ in (d.get("positions") or {}).items():
        if isinstance(pd_, dict):
            out[str(sym)] = OpenPos.from_dict(pd_)
    if not out and isinstance(d.get("pos"), dict):
        p = OpenPos.from_dict(d["pos"])
        out[p.symbol] = p
    return out


class BotCopier:
    def __init__(self, followers: list, *, on_log: Optional[Callable[[str, str], None]] = None):
        self.followers: list[Follower] = followers
        self.on_log = on_log or (lambda level, msg: None)
        self._lock = threading.RLock()
        self.leader_pos: dict = {}

    # ------------------------------------------------------------------------------------------------------------------------ building
    @classmethod
    def from_config(cls, cfg, *, leader_adapter=None, restore=None, symbol_map: Optional[dict] = None, adapter_factory=None, accounts=None,
                    on_log=None) -> "BotCopier":
        """Followers from ``cfg.copier`` ([{account_id, size_mode, size_value, account_size, enabled}]). An account that cannot be reached becomes a
        disabled follower with the reason; it never stops the leader."""
        if adapter_factory is None:
            from app.live_deploy.broker_registry import build_adapter

            def adapter_factory(acct):                      # noqa: E306
                a = build_adapter(acct)
                r = a.connect()
                if not getattr(r, "ok", True):
                    raise RuntimeError(getattr(r, "message", "connection refused"))
                return a
        if accounts is None:
            from app.live_deploy.live_settings import load_accounts
            accounts = load_accounts()
        by_id = {a.id: a for a in accounts}
        saved = {d.get("account_id"): d for d in (restore or []) if isinstance(d, dict)}
        out: list = []
        for spec in cfg.copier or []:
            aid = str(spec.get("account_id") or "")
            if not aid or aid == getattr(cfg.account, "account_id", None):
                continue                                    # never copy a bot onto its own account
            mode = str(spec.get("size_mode") or "multiplier").lower()
            f = Follower(account_id=aid, venue=None, size_mode=mode if mode in SIZE_MODES else "multiplier",
                         size_value=float(spec.get("size_value") or (1.0 if mode != "risk" else 0.0)),
                         account_size=float(spec.get("account_size") or 0.0), enabled=bool(spec.get("enabled", True)),
                         loss_floor=float(spec.get("loss_floor") or 0.0), daily_loss_limit=float(spec.get("daily_loss_limit") or 0.0))
            acct = by_id.get(aid)
            if acct is None:
                f.enabled, f.note = False, "account not found"
            elif f.enabled:
                try:
                    adapter = adapter_factory(acct)
                    f.venue = BrokerVenue(adapter, cfg.account.broker_symbol, label=f"Follower · {getattr(acct, 'label', aid)}")
                    f.venue.symbol_map = dict(symbol_map or {})
                    f.label = str(getattr(acct, "label", "") or aid)
                except Exception as exc:  # noqa: BLE001
                    f.enabled, f.note = False, f"could not connect: {exc}"
            d = saved.get(aid)
            if d and f.venue is not None:
                f.positions = _restore_positions(d)
                f.pnl_total, f.trades = float(d.get("pnl_total") or 0.0), int(d.get("trades") or 0)
            out.append(f)
        return cls(out, on_log=on_log)

    def _log(self, level: str, msg: str) -> None:
        try:
            self.on_log(level, msg)
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------------------------------------------------------------- sizing
    def size_for(self, f: Follower, pos: OpenPos, risk_dollars: float) -> int:
        """Engine units (same ``kind`` as the leader: micros or minis) for this follower, 0 = skip."""
        if f.size_mode == "fixed":
            return max(int(f.size_value), 0)
        if f.size_mode == "multiplier":
            return max(int(math.floor(pos.qty * float(f.size_value) + 1e-9)), 0)
        per_unit = float(pos.risk_dollars) / max(pos.qty, 1) if pos.risk_dollars > 0 else 0.0     # dollars at risk per unit on the leader
        if per_unit <= 0:
            return 0
        risk = float(f.size_value)
        if risk <= 0:                                           # scale the leader's risk by the follower's account size
            lead = float(self.leader_pos.get("balance") or 0.0)
            risk = risk_dollars * (f.account_size / lead) if f.account_size > 0 and lead > 0 else risk_dollars
        return max(int(math.floor(risk / per_unit + 1e-9)), 0)

    # ------------------------------------------------------------------------------------------------------------------------ mirroring
    @staticmethod
    def _key(pos: OpenPos) -> str:
        return str(pos.symbol)

    def _mine(self, f: Follower, leader: OpenPos) -> Optional[OpenPos]:
        """The follower's copy of THIS leader position: same instrument and same leg (a stop move or close of one instrument never reaches another)."""
        fp = f.positions.get(self._key(leader))
        if fp is None or (leader.leg and fp.leg and fp.leg != leader.leg):
            return None
        return fp

    def mirror_open(self, pos: OpenPos, *, risk_dollars: float = 0.0) -> None:
        if pos.stop_points <= 0:
            return                                              # a swing tranche without a stop is not copied: a follower never holds an unprotected position
        key = self._key(pos)
        for f in self.followers:
            with self._lock:
                if not f.enabled or f.venue is None or key in f.positions:
                    continue
                try:
                    n = self.size_for(f, pos, risk_dollars)
                    if n < 1:
                        self._log("warn", f"{f.label}: size rounds to zero for {pos.symbol}: not copied.")
                        continue
                    fp = OpenPos(leg=pos.leg, symbol=pos.symbol, direction=pos.direction, kind=pos.kind, qty=n, entry_time=pos.entry_time,
                                 entry_price=pos.entry_price, stop_price=pos.stop_price, tp_price=pos.tp_price,
                                 risk_dollars=float(pos.risk_dollars) * n / max(pos.qty, 1), stop_points=pos.stop_points, mult=pos.mult)
                    ok, price, ticket, msg = f.venue.open(fp)
                    if not ok:
                        self._fail(f, f"entry rejected: {msg}")
                        continue
                    fp.broker = True
                    f.positions[key] = fp
                    f.failures = 0
                    self._log("info", f"{f.label}: copied {'long' if pos.direction > 0 else 'short'} {n} {pos.symbol} @ {price}.")
                except Exception as exc:  # noqa: BLE001 -- one follower never takes the leader (or the others) down
                    self._fail(f, f"entry failed: {type(exc).__name__}: {exc}")

    def mirror_stop(self, leader: OpenPos, new_stop: float) -> None:
        """The leader's stop on ONE instrument moved: the follower's copy of that instrument moves by the same distance from its own entry."""
        shift = float(new_stop) - float(leader.entry_price)
        for f in self.followers:
            with self._lock:
                fp = self._mine(f, leader)
                if fp is None or f.venue is None:
                    continue
                try:
                    if not f.venue.update_stop(fp, float(fp.entry_price) + shift):
                        self._log("warn", f"{f.label}: {fp.symbol} stop move refused; the original stop stays in place.")
                except Exception as exc:  # noqa: BLE001
                    self._log("warn", f"{f.label}: {fp.symbol} stop move failed: {exc}")

    def mirror_close(self, leader: OpenPos, reason: str) -> None:
        """The leader's position on ONE instrument closed: only the followers' copies of that instrument are closed."""
        for f in self.followers:
            fp = self._mine(f, leader)
            if fp is not None:
                self._close(f, fp, reason)

    def _close(self, f: Follower, fp: OpenPos, reason: str) -> None:
        with self._lock:
            if f.venue is None or f.positions.get(self._key(fp)) is not fp:
                return
            try:
                ok, px, msg = f.venue.close(fp, fp.entry_price, reason)
                if not ok:
                    self._fail(f, f"{fp.symbol} close failed: {msg}. The broker-side stop is still in place.")
                    return
                self._book(f, fp, px if px else fp.entry_price, reason)
            except Exception as exc:  # noqa: BLE001
                self._fail(f, f"{fp.symbol} close failed: {type(exc).__name__}: {exc}")

    def _book(self, f: Follower, p: OpenPos, exit_price: float, reason: str) -> None:
        if f.positions.get(self._key(p)) is not p:
            return
        try:
            mine, theirs = f.venue._point_values(p)
            usd = (float(exit_price) - float(p.entry_price)) * p.direction * float(p.qty) * mine
        except Exception:  # noqa: BLE001
            usd = 0.0
        f.pnl_total += usd
        f.trades += 1
        f.positions.pop(self._key(p), None)
        f.failures = 0
        self._log("info", f"{f.label}: closed {p.symbol} @ {exit_price} ({reason}), about ${usd:,.2f} before fees.")

    def _fail(self, f: Follower, msg: str) -> None:
        f.failures += 1
        f.note = msg
        self._log("error", f"{f.label}: {msg}")
        if f.failures >= MAX_FAILURES and not f.positions:
            f.enabled = False
            self._log("error", f"{f.label}: switched off after {f.failures} failures in a row.")

    # -------------------------------------------------------------------------------------------------------------------------- upkeep
    def poll(self, now=None) -> None:
        for f in self.followers:
            with self._lock:
                if f.venue is None:
                    continue
                for fp in list(f.positions.values()):
                    try:
                        gone = f.venue.poll(fp)
                    except Exception as exc:  # noqa: BLE001
                        self._log("warn", f"{f.label}: {fp.symbol} poll failed: {exc}")
                        continue
                    if gone:
                        self._book(f, fp, gone.get("exit_price") or fp.entry_price, "closed at the broker (stop / target)")
            self._guard(f, now)

    def _guard(self, f: Follower, now=None) -> None:
        """The follower's own prop-firm guard: its net liquidation against its own floor and daily loss limit (both optional)."""
        if f.venue is None or not f.enabled or (f.loss_floor <= 0 and f.daily_loss_limit <= 0):
            return
        try:
            s = f.venue.adapter.account_summary() or {}
            eq = s.get("equity", s.get("balance")) if isinstance(s, dict) else None
        except Exception:  # noqa: BLE001
            eq = None
        if eq is None:
            return
        eq = float(eq)
        import pandas as pd
        from app.bots.engine import ET, session_day
        t = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
        t = t.tz_localize("UTC") if t.tzinfo is None else t
        day = session_day(t.tz_convert(ET))
        if day != f.day_key:
            f.day_key, f.day_start_equity = day, eq
        why = ""
        if f.loss_floor > 0:
            buf = max(25.0, 0.05 * max(f.daily_loss_limit, 1000.0))
            if eq <= f.loss_floor + buf:
                why = f"equity ${eq:,.2f} is within ${buf:,.0f} of its loss floor ${f.loss_floor:,.2f}"
        if not why and f.daily_loss_limit > 0 and f.day_start_equity is not None and eq - f.day_start_equity <= -0.9 * f.daily_loss_limit:
            why = f"today's loss ${eq - f.day_start_equity:,.2f} reached 90% of its ${f.daily_loss_limit:,.0f} daily limit"
        if why:
            self._log("error", f"{f.label}: {why}: flattening this follower and switching it off.")
            for fp in list(f.positions.values()):
                self._close(f, fp, "follower guard")
            try:
                f.venue.flatten_all()
            except Exception:  # noqa: BLE001
                pass
            f.enabled, f.note = False, why

    def flatten_all(self, reason: str) -> None:
        for f in self.followers:
            for fp in list(f.positions.values()):
                self._close(f, fp, reason)
            if f.venue is not None and not f.positions:
                try:
                    held = f.venue.held_summary()
                    if held:
                        f.venue.flatten_all()
                except Exception:  # noqa: BLE001
                    pass

    def snapshot(self) -> list:
        return [f.to_dict() for f in self.followers]

    def reconcile(self) -> list:
        """After a restart: each follower's remembered positions against what its broker really holds, instrument by instrument."""
        msgs: list = []
        for f in self.followers:
            if f.venue is None:
                continue
            held = f.venue.held_summary()
            if held is None:
                msgs.append(f"{f.label}: could not read the account's positions; check it by hand.")
                continue
            known: list = []
            for key, fp in list(f.positions.items()):
                got = f.venue.positions(f.venue.contract_of(fp))
                if got is None:
                    msgs.append(f"{f.label}: could not read its {fp.symbol} position; check it by hand.")
                    continue
                mine = [h for h in got if h.direction == fp.direction]
                if not mine:
                    msgs.append(f"{f.label}: its copied {fp.symbol} position is gone at the broker (closed while the app was down); cleared.")
                    f.positions.pop(key, None)
                else:
                    known.extend(mine)
            ids = {str(h.ticket) for h in known}
            stray = [h for h in held if str(h.ticket) not in ids]
            if stray:
                msgs.append(f"{f.label}: holds {len(stray)} position(s) the bot does not know about; left untouched. Check the account.")
        return msgs

    def statuses(self) -> list:
        return [f.status() for f in self.followers]
