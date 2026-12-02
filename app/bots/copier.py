"""BotCopier: mirrors a live bot's broker trades onto follower accounts (copy trading wired to the bots).

The leader is the bot's own broker venue. Every follower is a full ``BrokerVenue`` on its own connected account, so it gets exactly the same
safeguards as the leader: whole-contract sizing with the 10x guard, a broker-side stop that is confirmed after the fill (or the position is
flattened), anchoring on the follower's own fill, and tracking by contract and direction rather than by order id.

  * ``mirror_open``   after the leader's entry fills: each follower is sized (``risk`` / ``multiplier`` / ``fixed``) and sent the same trade with the
                      leader's stop and target distances.
  * ``mirror_stop``   the leader's stop moved (profit lock): each follower's stop moves by the same distance.
  * ``mirror_close``  the leader's position closed (signal, stop, flatten): each follower is closed.
  * ``poll``          followers are watched on their own: a follower stopped out or closed by hand is noticed, booked and cleared.
  * ``flatten_all``   session flatten / halt / breach: every follower position is closed.
  * ``snapshot`` / ``restore`` / ``reconcile``   a restart remembers what each follower holds and checks it against the broker.

A follower can fail (rejected order, no stop, disconnected) without touching the leader or the other followers: the error is logged and after
``MAX_FAILURES`` consecutive failures that follower is switched off until the bot is restarted. A follower is never opened while the leader is flat.
"""
from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field
from typing import Callable, Optional

from app.bots.models import OpenPos, now_iso
from app.bots.venues import BrokerVenue

MAX_FAILURES = 3
SIZE_MODES = ("risk", "multiplier", "fixed")


@dataclass
class Follower:
    account_id: str
    venue: Optional[BrokerVenue]
    size_mode: str = "multiplier"
    size_value: float = 1.0
    account_size: float = 0.0
    label: str = ""
    enabled: bool = True
    pos: Optional[OpenPos] = None
    failures: int = 0
    note: str = ""
    pnl_total: float = 0.0
    trades: int = 0

    def to_dict(self) -> dict:
        return {"account_id": self.account_id, "enabled": self.enabled, "failures": self.failures, "note": self.note, "pnl_total": self.pnl_total,
                "trades": self.trades, "pos": self.pos.to_dict() if self.pos else None}

    def status(self) -> dict:
        d = self.to_dict()
        d.update(label=self.label, size_mode=self.size_mode, size_value=self.size_value, holding=bool(self.pos))
        return d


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
                         account_size=float(spec.get("account_size") or 0.0), enabled=bool(spec.get("enabled", True)))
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
            if d and d.get("pos") and f.venue is not None:
                f.pos = OpenPos.from_dict(d["pos"])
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
    def mirror_open(self, pos: OpenPos, *, risk_dollars: float = 0.0) -> None:
        if pos.stop_points <= 0:
            return                                              # a swing tranche without a stop is not copied: a follower never holds an unprotected position
        for f in self.followers:
            with self._lock:
                if not f.enabled or f.venue is None or f.pos is not None:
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
                    f.pos, f.failures = fp, 0
                    self._log("info", f"{f.label}: copied {'long' if pos.direction > 0 else 'short'} {n} {pos.symbol} @ {price}.")
                except Exception as exc:  # noqa: BLE001 -- one follower never takes the leader (or the others) down
                    self._fail(f, f"entry failed: {type(exc).__name__}: {exc}")

    def mirror_stop(self, leader: OpenPos, new_stop: float) -> None:
        shift = float(new_stop) - float(leader.entry_price)
        for f in self.followers:
            with self._lock:
                if f.pos is None or f.venue is None:
                    continue
                try:
                    if not f.venue.update_stop(f.pos, float(f.pos.entry_price) + shift):
                        self._log("warn", f"{f.label}: stop move refused; the original stop stays in place.")
                except Exception as exc:  # noqa: BLE001
                    self._log("warn", f"{f.label}: stop move failed: {exc}")

    def mirror_close(self, leader: OpenPos, reason: str) -> None:
        for f in self.followers:
            self._close(f, reason)

    def _close(self, f: Follower, reason: str) -> None:
        with self._lock:
            if f.pos is None or f.venue is None:
                return
            try:
                ok, px, msg = f.venue.close(f.pos, f.pos.entry_price, reason)
                if not ok:
                    self._fail(f, f"close failed: {msg}. The broker-side stop is still in place.")
                    return
                self._book(f, px if px else f.pos.entry_price, reason)
            except Exception as exc:  # noqa: BLE001
                self._fail(f, f"close failed: {type(exc).__name__}: {exc}")

    def _book(self, f: Follower, exit_price: float, reason: str) -> None:
        p = f.pos
        if p is None:
            return
        try:
            mine, theirs = f.venue._point_values(p)
            usd = (float(exit_price) - float(p.entry_price)) * p.direction * float(p.qty) * mine
        except Exception:  # noqa: BLE001
            usd = 0.0
        f.pnl_total += usd
        f.trades += 1
        f.pos, f.failures = None, 0
        self._log("info", f"{f.label}: closed {p.symbol} @ {exit_price} ({reason}), about ${usd:,.2f} before fees.")

    def _fail(self, f: Follower, msg: str) -> None:
        f.failures += 1
        f.note = msg
        self._log("error", f"{f.label}: {msg}")
        if f.failures >= MAX_FAILURES and f.pos is None:
            f.enabled = False
            self._log("error", f"{f.label}: switched off after {f.failures} failures in a row.")

    # -------------------------------------------------------------------------------------------------------------------------- upkeep
    def poll(self) -> None:
        for f in self.followers:
            with self._lock:
                if f.pos is None or f.venue is None:
                    continue
                try:
                    gone = f.venue.poll(f.pos)
                except Exception as exc:  # noqa: BLE001
                    self._log("warn", f"{f.label}: poll failed: {exc}")
                    continue
                if gone:
                    self._book(f, gone.get("exit_price") or f.pos.entry_price, "closed at the broker (stop / target)")

    def flatten_all(self, reason: str) -> None:
        for f in self.followers:
            if f.pos is not None:
                self._close(f, reason)
            if f.venue is not None and f.pos is None:
                try:
                    held = f.venue.held_summary()
                    if held:
                        f.venue.flatten_all()
                except Exception:  # noqa: BLE001
                    pass

    def snapshot(self) -> list:
        return [f.to_dict() for f in self.followers]

    def reconcile(self) -> list:
        """After a restart: each follower's remembered position against what its broker really holds."""
        msgs: list = []
        for f in self.followers:
            if f.venue is None:
                continue
            held = f.venue.held_summary()
            if held is None:
                msgs.append(f"{f.label}: could not read the account's positions; check it by hand.")
                continue
            if f.pos is not None and not [h for h in held if h.direction == f.pos.direction]:
                msgs.append(f"{f.label}: its copied {f.pos.symbol} position is gone at the broker (closed while the app was down); cleared.")
                f.pos = None
            elif f.pos is None and held:
                msgs.append(f"{f.label}: holds {len(held)} position(s) the bot does not know about; left untouched. Check the account.")
        return msgs

    def statuses(self) -> list:
        return [f.status() for f in self.followers]
