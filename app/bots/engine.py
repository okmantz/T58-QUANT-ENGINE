"""BotEngine: one bar at a time, the decision loop of a Trading Bot.

Per 1-minute bar (UTC bar-start time, OHLC):
  1. a decision taken at the previous leg-bar close is FILLED at this bar's open (the engine's next-bar-open rule);
  2. an open position's stop / target is checked against this bar's high-low (stop wins a same-bar tie, like the backtest engine);
  3. at the session flatten time anything still open is closed;
  4. when a leg's own timeframe bar has just closed, its strategy signal is read: signal-off or reversal exits at the next open, a NEW signal
     (an edge, never a level that was already on when the bot started) becomes an entry candidate;
  5. the entry is sized by the risk governor from the live account state, converted to whole contracts (mini else micro, floor, never above the
     cap), and queued for the next open.

Several instruments: every instrument a bot's legs use gets its own LANE (one open position and one pending order per instrument). ``on_bars`` feeds
one minute of bars for any number of instruments; ``on_bar`` is the single-instrument shorthand for the primary lane. The account, the day stop, the
trade cap and the open-risk budget are shared, so a second instrument can never take the account past what one position was allowed to.

Swing legs (``BotLeg.kind == "gate27"``) are not intraday strategies: they follow the monthly Gate 27 cycle (see ``app.bots.gate27``), are held through
the flatten window and are only run on a rule-free live account (NET), never on a prop account that requires flat positions.

All money is dollars. The engine never talks to a clock or the network: the runner feeds bars and persists the result, so the same code runs the
simulation, the real-time loop and the unit tests.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Optional

import pandas as pd

from app.bots.models import BotConfig, BotRuntime, OpenPos, now_iso
from app.bots.risk_governor import AccountRulesLite, AccountState, contracts_for_risk, decide_risk
from app.bots.signals import LegSignal
from app.bots import gate27 as g27
from app.bots.arbiter import Arbiter, Limits
from app.objectives import governor_objective

ET = "America/New_York"
_HEDGE_PAIR = ("NQ", "ES")         # the research hedge guard: these two never held in opposite directions at once
_ONE_MIN = pd.Timedelta(minutes=1)
_HOUR_NS = 3_600_000_000_000


@dataclass(frozen=True)
class InstrumentCosts:
    pv_mini: float
    pv_micro: float
    comm_mini: float
    comm_micro: float
    slip: float                  # price points per fill, adverse


def instrument_costs(symbol: str) -> InstrumentCosts:
    from app.backtest.risk import RiskConfig
    from app.data.instrument_specs import apply_instrument_spec
    r = apply_instrument_spec(RiskConfig(), symbol)
    return InstrumentCosts(pv_mini=float(r.contract_size or 20.0), pv_micro=float(r.micro_contract_size or (r.contract_size or 20.0) / 10.0),
                           comm_mini=float(r.commission_per_contract or 0.0), comm_micro=float(r.micro_commission_per_contract or 0.0),
                           slip=float(r.slippage_pips or 0.0) * float(r.pip_size or 1.0))


def session_day(et: pd.Timestamp) -> str:
    """The trading day a New York timestamp belongs to: the calendar day shifted by the 18:00 ET Globex open (Sunday 18:00 belongs to Monday).

    Prop-firm daily limits and the end-of-day trailing floor reset on this clock, not at midnight: an evening Globex trade counts for the NEXT day."""
    return str((et + pd.Timedelta(hours=6)).date())


def _hhmm(s: str) -> int:
    h, m = str(s).split(":")
    return int(h) * 60 + int(m)


def rules_for_account(account, preset_override: Optional[AccountRulesLite] = None, objective: Optional[str] = None) -> tuple[AccountRulesLite, int, int]:
    """(rules, max minis, max micros) for a bot's AccountLink. Objective B bots are paid under the "5 days of $250, wins bigger than losses"
    rule (``AccountRulesLite.with_winning_days_payout``; an account with its own winning-day terms, like LucidFlex's five $150 days, keeps them); every other objective keeps the account's own payout model."""
    rules, minis, micros = _rules_for_account(account, preset_override, objective)
    if objective is not None and governor_objective(objective) == "B" and rules.payout_mode == "standard":
        rules = rules.with_winning_days_payout(rules.winning_days, rules.winning_day_profit)   # the account's own terms when it has them, else 5 x $250
    return rules, minis, micros


def _rules_for_account(account, preset_override: Optional[AccountRulesLite] = None, objective: Optional[str] = None) -> tuple[AccountRulesLite, int, int]:
    """(rules for the governor, max minis, max micros) for a bot's AccountLink.

    Objective NET on a sandbox ("paper") account or an account with no prop-firm rule set is a LIVE account: no evaluation to pass, no
    trailing floor, no daily limit (``AccountRulesLite.live_account``). NET on a demo / prop-rule account keeps that account's rules."""
    if preset_override is not None:
        return preset_override, 4, 40
    if objective is not None and governor_objective(objective) == "NET" and account.venue != "demo" and (account.venue == "paper" or not account.preset_key):
        k = float(account.size) / 50_000.0
        return AccountRulesLite.live_account(account.size), max(1, int(round(4 * k))), max(10, int(round(40 * k)))
    if account.venue == "demo":
        from app.demo_account import account as demo
        a = demo.load()
        return AccountRulesLite.from_v2(a.rules), 4, 40
    if account.preset_key:
        try:
            from app.prop.lifecycle_v2 import V2Rules
            from app.prop.presets import get_preset
            pr = get_preset(account.preset_key).to_prop_rules()
            rl = AccountRulesLite.from_v2(V2Rules.from_prop_rules(pr))
            mc = int(getattr(pr, "max_contracts", 0) or 4)
            return rl, mc, mc * 10
        except Exception:  # noqa: BLE001 - unknown preset: fall back to the Lucid-shaped default scaled to the account size
            pass
    k = float(account.size) / 50_000.0
    base = AccountRulesLite.lucid_50k()
    return AccountRulesLite.tier(account.size), max(1, int(round(4 * k))), max(10, int(round(40 * k)))


@dataclass
class Lane:
    """Everything the engine tracks for ONE instrument: its open position, its pending order and the per-leg signal memory."""
    symbol: str
    pos: Optional[OpenPos] = None
    pending: Optional[dict] = None
    prev_sig: dict = field(default_factory=dict)
    skip_until_flat: dict = field(default_factory=dict)
    leg_day_trades: dict = field(default_factory=dict)
    last_price: float = 0.0
    last_time: str = ""


class BotEngine:
    def __init__(self, cfg: BotConfig, rt: BotRuntime, trades: list, events: list, venue, sources: dict, *,
                 rules: Optional[AccountRulesLite] = None, max_minis: int = 4, max_micros: int = 40,
                 on_trade: Optional[Callable[[dict], None]] = None, arbiter: Optional[Arbiter] = None, copier=None):
        self.cfg, self.rt, self.trades, self.events, self.venue, self.sources = cfg, rt, trades, events, venue, sources
        self.copier = copier                                  # app.bots.copier.BotCopier: follower accounts that mirror this bot's broker trades (None = none)
        self.live = not bool(getattr(venue, "simulated_fills", True))          # a real broker: orders go out the moment the signal is known, the clock matters
        self.immediate = self.live or bool(getattr(venue, "immediate", False))  # signal desk: same urgency, a person carries it out
        self.leg_gate: Optional[Callable[[str], tuple]] = None     # label -> (size multiplier 0..1, reason): warm-up readiness and live learning
        self.entry_filter = None                                   # app.bots.entry_filters.EntryFilters: the researched per-leg entry rules
        self.ledger = None                                         # app.bots.signal_ledger.recorder: forward record of every signal (real time only)
        self.extra_slip: Callable[[str], float] = lambda _sym: 0.0  # learned entry slippage in points, added to the sizing
        self.no_entries_before: Optional[pd.Timestamp] = None      # bars up to here are history being caught up: they may exit, never enter
        self._last_clock_poll = 0.0
        self._close_failures = 0
        # Simulation speed: the account state is serialised only when the runner asks (``flush_state``) instead of on every bar, and the New York
        # clock is converted once per UTC hour (every ET offset change happens on a whole UTC hour, so the minutes inside an hour never change it).
        self.lazy_state = False
        self._hb_key = None
        self._hb_base = None
        self._hb_day = ""
        self.gov = cfg.governor_cfg()
        self.rules = rules or (AccountRulesLite.live_account(cfg.account.size) if (governor_objective(cfg.objective) == "NET" and cfg.account.venue == "paper")
                               else AccountRulesLite.tier(cfg.account.size))
        if self.rules.profit_target >= 1e11 and self.gov.cushion_risk_frac is not None:
            self.gov = self.gov.with_(cushion_risk_frac=None)        # rule-free account: there is no prop cushion to cap the risk against
        self.max_minis, self.max_micros = max_minis, max_micros
        self.on_trade = on_trade
        # the account-wide arbiter: one position slot and one daily limit shared by every strategy (and every bot) on this account
        self.arbiter = arbiter or Arbiter.memory()
        self.costs = {lg.symbol: instrument_costs(lg.symbol) for lg in cfg.legs}
        self.leg_by_label = {lg.label: lg for lg in cfg.legs}
        self.tf = {lg.label: int(getattr(sources[lg.label], "tf", 1)) for lg in cfg.legs if lg.label in sources}
        self.intraday_legs = [lg for lg in cfg.legs if lg.kind != "gate27"]
        self.swing_legs = [lg for lg in cfg.legs if lg.kind == "gate27" and lg.label in sources]
        syms: list = []
        for lg in self.intraday_legs + self.swing_legs:
            if lg.symbol not in syms:
                syms.append(lg.symbol)
        self.primary = self.intraday_legs[0].symbol if self.intraday_legs else (syms[0] if syms else "NQ")
        self.lanes: dict = {s: Lane(s) for s in (syms or [self.primary])}
        self._lane: Lane = self.lanes[self.primary]
        self._last_skip: dict = {}
        self.acct = AccountState.fresh(self.rules)
        if rt.state:
            self._restore(rt.state)
        self.flatten_min = _hhmm(cfg.flatten_hhmm_et)
        self.reopen_min = _hhmm(cfg.reopen_hhmm_et)
        self.lanes[self.primary].pos = OpenPos.from_dict(rt.position) if rt.position else None
        self.lanes[self.primary].pending = rt.pending
        for sym, d in ((rt.state or {}).get("lanes") or {}).items():
            if sym in self.lanes and sym != self.primary:
                self.lanes[sym].pos = OpenPos.from_dict(d["position"]) if d.get("position") else None
                self.lanes[sym].pending = d.get("pending")
        for sym, label, dkey, n in ((rt.state or {}).get("leg_day_trades") or []):     # one-shot-per-day strategies stay used after a restart
            if sym in self.lanes:
                self.lanes[sym].leg_day_trades[(label, dkey)] = int(n)
        self.detached = bool(rt.state.get('detached')) if rt.state else False   # funded simulation: no longer mirrors the demo account
        # ---- swing (Gate 27) state: open tranches and the monthly cycle
        self.swing_pos: list = [OpenPos.from_dict(d) for d in ((rt.state or {}).get("swing_pos") or [])]
        self.g27: dict = dict((rt.state or {}).get("g27") or {"month": 0, "step": g27.PHASE_IN_DAYS, "start": {}, "target": {}, "session": "", "done": False})
        self._swing_warned = False
        self.swing_enabled = bool(self.swing_legs) and self.rules.profit_target >= 1e11
        if self.swing_legs and not self.swing_enabled:
            self._event("warn", "Gate 27 legs hold positions overnight and for weeks. This account has prop-firm rules that require flat positions, so they stay off; run the bot on a rule-free live or sandbox account to use them.")

    # ------------------------------------------------------------------------------------------------------------ primary-lane views
    @property
    def pos(self) -> Optional[OpenPos]:
        """The primary lane's open position (the only one for a single-instrument bot)."""
        return self.lanes[self.primary].pos

    @pos.setter
    def pos(self, v: Optional[OpenPos]) -> None:
        self.lanes[self.primary].pos = v

    def open_positions(self) -> list:
        return [ln.pos for ln in self.lanes.values() if ln.pos is not None] + list(self.swing_pos)

    def _open_risk(self, exclude: Optional[Lane] = None) -> float:
        tot = 0.0
        for ln in self.lanes.values():
            if ln is exclude:
                continue
            if ln.pos is not None:
                tot += float(ln.pos.risk_dollars)
            if ln.pending and ln.pending.get("type") == "entry":
                tot += float(ln.pending.get("risk", 0.0))
        return tot

    @property
    def _objective(self) -> str:
        """The goal this bot runs for: "A" (pass), "B" (payout) or "NET" (net profit); read by the governor and by ``_after_trade``."""
        return governor_objective(self.cfg.objective)

    # ----------------------------------------------------------------------------------------------------------------- state io
    def _restore(self, d: dict) -> None:
        a = self.acct
        for k in ("phase", "balance", "start_balance", "floor", "eod_high", "day_start", "day", "peak_equity", "trades_today", "stopped_today",
                  "last_payout_balance", "cycle_days", "start_day", "recent_r", "loss_streak", "day_high", "eval_days", "payouts_total", "eq_eod_peak"):
            if k in d:
                setattr(a, k, d[k])

    def _persist_state(self) -> None:
        self.rt.state = self.acct.to_dict()
        self.rt.state.pop("rules", None)
        self.rt.state["detached"] = self.detached
        prim = self.lanes[self.primary]
        self.rt.position = prim.pos.to_dict() if prim.pos else None
        self.rt.pending = prim.pending
        others = {s: {"position": ln.pos.to_dict() if ln.pos else None, "pending": ln.pending} for s, ln in self.lanes.items() if s != self.primary}
        if others:
            self.rt.state["lanes"] = others
        used = [[s, label, dkey, n] for s, ln in self.lanes.items() for (label, dkey), n in ln.leg_day_trades.items() if dkey == self.rt.day_key]
        if used:
            self.rt.state["leg_day_trades"] = used
        if self.copier is not None:
            self.rt.state["copier"] = self.copier.snapshot()
        if self.swing_legs:
            self.rt.state["swing_pos"] = [p.to_dict() for p in self.swing_pos]
            self.rt.state["g27"] = self.g27

    def _event(self, kind: str, text: str, t=None) -> None:
        if kind == "skip":                      # level signals re-fire every bar: log each distinct skip once per session day
            key = (text.split(":")[0], text.split("$")[0], self.rt.day_key)
            if self._last_skip.get(key[0]) == key:
                return
            self._last_skip[key[0]] = key
        self.events.append({"t": str(t or now_iso()), "kind": kind, "text": text})
        del self.events[:-300]

    # ----------------------------------------------------------------------------------------------------------------------- bar
    def on_bar(self, t: pd.Timestamp, o: float, h: float, l: float, c: float) -> None:
        """One 1-minute bar of the primary instrument (single-instrument bots and the unit tests)."""
        self.on_bars(t, {self.primary: (o, h, l, c)})

    def on_bars(self, t: pd.Timestamp, bars: dict) -> None:
        """One minute of bars for any of the bot's instruments: ``bars`` = {symbol: (open, high, low, close)}."""
        if self.rt.status != "running":
            return
        t = pd.Timestamp(t)
        t = t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
        et, day = self._et_and_day(t)
        if day != self.rt.day_key:
            self.rt.day_key, self.rt.day_trades, self.rt.day_realised = day, 0, 0.0
            if not self.detached:
                self.venue.roll_day(day)             # a venue with its own day counters (the demo account) moves them even when nothing was booked
        self.acct.roll_day(day)
        for sym, (o, h, l, c) in bars.items():
            lane = self.lanes.get(sym)
            if lane is None:
                continue
            self._lane = lane
            lane.last_price, lane.last_time = float(c), t.isoformat()
            if sym == self.primary:
                self.rt.last_bar_time, self.rt.last_price = t.isoformat(), float(c)
            self._lane_bar(t, et, o, h, l, c)
            if self.rt.status != "running":
                break
        if self.rt.status == "running" and self.swing_enabled:
            self._swing_step(t, et, bars)
        if not self.lazy_state:
            self._persist_state()

    def flush_state(self) -> None:
        """Write the engine's account / position state into the runtime now (a lazy-state simulation calls this before every save)."""
        self._persist_state()

    def _et_and_day(self, t: pd.Timestamp) -> tuple:
        """(New York time, trading day) of a UTC bar time. Same answer as ``t.tz_convert(ET)`` + ``session_day``, computed once per UTC hour."""
        key = t.value // _HOUR_NS
        if key != self._hb_key:
            base = t.floor("h")
            self._hb_key, self._hb_base = key, (base, base.tz_convert(ET))
            self._hb_day = session_day(self._hb_base[1])
        base_utc, base_et = self._hb_base
        return base_et + (t - base_utc), self._hb_day

    def _lane_bar(self, t: pd.Timestamp, et: pd.Timestamp, o: float, h: float, l: float, c: float) -> None:
        lane = self._lane
        if lane.pos is not None and not self.venue.simulated_fills:
            gone = self.venue.poll(lane.pos)
            if gone:
                self._broker_closed(lane, gone, self._broker_exit_price(h, l, c), t)

        # 1. fill the decision taken at the previous leg-bar close (a live broker already filled it the moment the signal was known: see _decide)
        self._fill_pending(lane, o, t, et)

        # 2. stop / target inside this bar (a rung earned on the previous bar takes effect first), then ratchet / cut for the next bar
        if lane.pos is not None:
            self._apply_pending_lock(lane.pos)
        if lane.pos is not None and self.venue.simulated_fills:
            self._check_stops(h, l, t)
        elif lane.pos is not None:
            self._soft_stop(h, l, t)
        if lane.pos is not None:
            self._manage_open(lane.pos, h, l, c, t)
        if lane.pos is not None and lane.pos.be_price is not None:
            self._move_to_breakeven(lane.pos, h, l)

        # 3. flatten
        if lane.pos is not None and self._in_flatten_zone(et):
            self._close_position(c - lane.pos.direction * self._slip(lane.pos.symbol), t, "session flatten")
        if self.rt.status != "running":
            return

        # 4/5. leg-bar closes
        bar_end = t + _ONE_MIN
        epoch_min = int(bar_end.value // 60_000_000_000)
        reported = {}
        for lg in self.intraday_legs:
            if lg.symbol != lane.symbol:
                continue
            src = self.sources.get(lg.label)
            if src is None or epoch_min % self.tf.get(lg.label, 1) != 0:
                continue
            ls: Optional[LegSignal] = src.at(bar_end)
            if ls is not None:
                reported[lg.label] = ls
        if reported:
            self._decide(reported, et, bar_end)

    def _fill_pending(self, lane: "Lane", px: float, t: pd.Timestamp, et: pd.Timestamp) -> None:
        """Execute the decision queued at the last leg-bar close at price ``px`` (the next open in a replay, the market now on a live broker)."""
        pend = lane.pending
        if not pend:
            return
        lane.pending = None
        if pend["type"] == "exit" and lane.pos is not None:
            self._close_position(px - lane.pos.direction * self._slip(lane.pos.symbol), t, pend.get("reason", "signal off"))
        elif pend["type"] == "entry" and lane.pos is None and self._entries_allowed(et):
            self._open_position(pend, px, t)
        elif pend["type"] == "entry":
            self.arbiter.release(self.cfg.id, pend["leg"])          # the reserved slot never filled

    def _broker_closed(self, lane: "Lane", info: dict, estimate: float, t: pd.Timestamp) -> None:
        """The broker no longer holds the lane's position (its stop / target filled, or someone closed it): book it at the broker's own fill."""
        px = info.get("exit_price") if isinstance(info, dict) else None
        why = (info.get("why") if isinstance(info, dict) else None) or "closed at the broker (stop / target)"
        if isinstance(info, dict) and info.get("reversed"):
            why = "the broker now holds the OPPOSITE side: the position was closed and reversed outside the bot"
            self._event("error", f"{lane.symbol}: {why}. Check the account.", t)
        self._close_position(float(px) if px else float(estimate), t, why, broker_closed=True)

    # ----------------------------------------------------------------------------------------------------------------- live clock
    def on_clock(self, now) -> None:
        """Wall-clock step for a live broker, called every few seconds by the feed loop (NOT only when a bar completes):

          * the session flatten happens BEFORE the deadline (``flatten_lead_seconds``), not after the bar that contains it has closed;
          * a stop / target filled at the broker is noticed within seconds, so the slot, the day counters and the sizing see it at once;
          * the account guard: net liquidation (open P&L included) against the prop floor and the daily limit.
        """
        if not self.immediate or self.rt.status != "running":
            return
        now = pd.Timestamp(now)
        now = now.tz_localize("UTC") if now.tzinfo is None else now.tz_convert("UTC")
        et = now.tz_convert(ET)
        changed = False
        if self._in_flatten_zone(et, float(self.cfg.flatten_lead_seconds)):
            for ln in self.lanes.values():
                if ln.pending and ln.pending.get("type") == "entry":
                    self._drop_pending(ln)
                if ln.pos is not None:
                    self._lane = ln
                    n0 = len(self.trades)
                    self._close_position(ln.last_price or float(self.rt.last_price), now, "session flatten")
                    if ln.pos is not None and len(self.trades) == n0:
                        self._close_failures += 1
                        if self._close_failures in (1, 5, 20):
                            self._event("error", f"Session flatten of {ln.symbol} FAILED ({self._close_failures}): {self.rt.message} Retrying every few seconds.", now)
                    changed = True
            if self.copier is not None:
                self.copier.flatten_all("session flatten")
        import time as _time
        mono = _time.monotonic()
        if mono - self._last_clock_poll >= 10.0:
            self._last_clock_poll = mono
            for ln in self.lanes.values():
                if ln.pos is None:
                    continue
                gone = self.venue.poll(ln.pos)
                if gone:
                    self._lane = ln
                    self._broker_closed(ln, gone, self._estimate_exit(ln.pos, ln.last_price), now)
                    changed = True
            if self.copier is not None:
                self.copier.poll(now)
            if self.venue.supports_sync and not self.detached:
                self.venue.sync_state(self.acct)
            if self.rt.status == "running":
                self._account_guard(now)
        if changed:
            self._persist_state()

    @staticmethod
    def _estimate_exit(p: OpenPos, last: float) -> float:
        """Best guess of the price a position left the broker at when the broker gave no fill: the stop / target if price is beyond it, else the last price."""
        if not last:
            return p.stop_price or p.entry_price
        if p.direction > 0:
            return p.stop_price if last <= p.stop_price else (p.tp_price if p.tp_price and last >= p.tp_price else last)
        return p.stop_price if last >= p.stop_price else (p.tp_price if p.tp_price and last <= p.tp_price else last)

    def _account_guard(self, now: pd.Timestamp) -> None:
        """Net liquidation (open P&L included) against the prop-firm floor and the daily limit. A gap or a bad fill can take equity through a limit
        before any trade closes; this flattens first. Rule-free accounts (Objective NET on a sandbox) have nothing to guard."""
        eq = getattr(self.venue, "equity", None)
        if eq is None and getattr(self.venue, "modelled_equity", False):       # no account feed (TradersPost): price the open positions ourselves
            eq = float(self.acct.balance) + sum((ln.last_price - ln.pos.entry_price) * ln.pos.direction * self._usd_per_point(ln.pos)
                                                for ln in self.lanes.values() if ln.pos is not None and ln.last_price)
        if eq is None or self.rules.profit_target >= 1e11:
            return
        floor, loss = float(self.acct.floor), float(self.rules.loss_limit)
        buf = max(25.0, 0.05 * loss)
        if eq <= floor + buf:
            self._event("halt", f"Equity ${eq:,.2f} is within ${buf:,.0f} of the loss floor ${floor:,.2f}: flattening everything and halting.", now)
            self._halt_all(f"Equity ${eq:,.2f} reached the loss-floor guard (floor ${floor:,.2f}).", now)
            return
        soft = float(getattr(self.rules, "soft_daily_limit", 0.0) or 0.0)
        if 0 < soft < 1e11 and eq - float(self.acct.day_start) <= -(soft - buf) and not self.acct.stopped_today:
            self.acct.stopped_today = True
            self._event("halt", f"Today's loss reached the daily limit guard (${eq - self.acct.day_start:,.2f}): flattening and standing down until the next session.", now)
            for ln in self.lanes.values():
                self._drop_pending(ln)
                if ln.pos is not None:
                    self._lane = ln
                    self._close_position(ln.last_price or float(self.rt.last_price), now, "daily loss limit guard")

    def _halt_all(self, reason: str, now: Optional[pd.Timestamp] = None) -> None:
        """Flatten every position (and every follower's), cancel what is pending and stop the bot."""
        now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
        for ln in self.lanes.values():
            self._drop_pending(ln)
            if ln.pos is not None:
                self._lane = ln
                self._close_position(ln.last_price or float(self.rt.last_price), now, "halt: " + reason[:60])
        if self.copier is not None:
            self.copier.flatten_all("leader halted")
        if any(ln.pos is not None for ln in self.lanes.values()):
            self.venue.flatten_all()
        self.rt.status, self.rt.halted_reason, self.rt.message = "halted", reason, f"Halted: {reason}"

    def _in_flatten_zone(self, et: pd.Timestamp, lead_seconds: float = 0.0) -> bool:
        if lead_seconds:
            et = et + pd.Timedelta(seconds=float(lead_seconds))      # the flatten order has to REACH the exchange before the deadline
        mod = et.hour * 60 + et.minute
        dow = et.weekday()
        if dow == 5:
            return True
        if dow == 6 and mod < self.reopen_min:
            return True
        return self.flatten_min <= mod < self.reopen_min

    def _entries_allowed(self, et: pd.Timestamp) -> bool:
        return not self._in_flatten_zone(et, float(self.cfg.flatten_lead_seconds) if self.immediate else 0.0)

    # -------------------------------------------------------------------------------------------------------------- decisions
    def _decide(self, reported: dict, et: pd.Timestamp, bar_end: pd.Timestamp) -> None:
        lane = self._lane
        # exits first
        if lane.pos is not None and lane.pos.leg in reported and not lane.pending:
            ls = reported[lane.pos.leg]
            if ls.sig != lane.pos.direction:
                lane.pending = {"type": "exit", "reason": "strategy signal off" if ls.sig == 0 else "strategy reversed"}
                self._execute_now(lane, bar_end)
        cands = []
        for label, ls in reported.items():
            prev = lane.prev_sig.get(label)
            if prev is None and ls.sig != 0:
                lane.skip_until_flat[label] = True          # a level that was already on when the bot started is not an entry event
            if ls.sig == 0:
                lane.skip_until_flat[label] = False
            elif not lane.skip_until_flat.get(label) and self._leg_may_enter(label):
                cands.append((self.leg_by_label[label].priority, label, ls))   # level-based, exactly like the backtest engine
            lane.prev_sig[label] = ls.sig
        if not cands:
            self._explain_idle()
            return
        if lane.pos is not None or lane.pending:
            self.rt.next_decision = "A signal fired while a position is open: one position at a time, the earlier signal keeps the slot."
            return
        if not self._entries_allowed(et):
            self.rt.next_decision = "Signal during the flat window / weekend: skipped."
            return
        if self.rt.day_trades >= self.cfg.max_trades_per_day:
            self.rt.next_decision = f"Daily trade cap reached ({self.cfg.max_trades_per_day})."
            return
        others = sum(1 for ln in self.lanes.values() if ln is not lane and (ln.pos is not None or (ln.pending and ln.pending.get("type") == "entry")))
        if others >= max(1, int(self.cfg.max_open_positions)):
            self.rt.next_decision = f"{others} positions already open on other instruments (limit {self.cfg.max_open_positions}): skipped."
            return
        cands.sort(key=lambda x: x[0])
        if self.cfg.hedge_guard and lane.symbol in _HEDGE_PAIR:
            other = [ln for ln in self.lanes.values() if ln is not lane and ln.symbol in _HEDGE_PAIR]
            held = {(ln.pos.direction if ln.pos is not None else int(ln.pending.get("direction", 0))) for ln in other
                    if ln.pos is not None or (ln.pending and ln.pending.get("type") == "entry")}
            kept = [c for c in cands if not any(h and h != int(c[2].sig) for h in held)]
            if not kept:
                self.rt.next_decision = "Hedge guard: an opposite NQ / ES position is open, signal skipped."
                self._event("skip", f"{cands[0][1]} signal skipped: hedge guard (opposite NQ / ES position open)", bar_end)
                return
            cands = kept
        if self.no_entries_before is not None and bar_end <= self.no_entries_before + _ONE_MIN:
            self.rt.next_decision = "Catching up on missed bars: no entry on an old signal."
            return
        if self.entry_filter is not None:
            kept = []
            for c in cands:
                why = self.entry_filter.check(self.leg_by_label[c[1]], int(c[2].sig), bar_end)
                if why is None:
                    kept.append(c)
                    continue
                lane.skip_until_flat[c[1]] = True      # the research removed this trade: the same signal level may not enter later
                self.rt.next_decision = f"{c[1]}: {why}."
                self._event("skip", f"{c[1]} signal skipped: {why}", bar_end)
                if self.ledger is not None:
                    self.ledger(self.leg_by_label[c[1]], c[2], bar_end, "filtered", why)
            cands = kept
            if not cands:
                return
        gate = {}
        if self.leg_gate is not None:
            gate = {c[1]: self.leg_gate(c[1]) for c in cands}
            held = [c for c in cands if gate[c[1]][0] <= 0]
            if self.ledger is not None:
                for c in held:
                    self.ledger(self.leg_by_label[c[1]], c[2], bar_end, "held", gate[c[1]][1])
            cands = [c for c in cands if gate[c[1]][0] > 0]
            if not cands:
                self.rt.next_decision = f"{held[0][1]}: {gate[held[0][1]][1]}."
                self._event("skip", f"{held[0][1]} signal skipped: {gate[held[0][1]][1]}", bar_end)
                return
        _prio, label, ls = cands[0]
        lg = self.leg_by_label[label]
        learned, learned_why = gate.get(label, (1.0, ""))
        if self.ledger is not None:
            self.ledger(lg, ls, bar_end, "passed_filters", "")     # the risk governor and sizing may still refuse it (see the bot's log)
        if not math.isfinite(ls.stop) or ls.stop <= 0:
            self.rt.next_decision = f"{lg.label}: strategy gave no stop distance, skipped."
            return
        if self.venue.supports_sync and not self.detached:
            self.venue.sync_state(self.acct)
        cs0 = self.costs[lg.symbol]
        slip_add = max(float(self.extra_slip(lg.symbol)), 0.0)
        micro_risk = (ls.stop + 2.0 * cs0.slip + slip_add) * cs0.pv_micro + cs0.comm_micro          # what ONE micro contract of this trade can lose at its stop
        dec = decide_risk(self.acct, self.gov, open_risk=self._open_risk(exclude=lane), weight=float(lg.weight) * min(float(learned), 1.0), micro_risk=micro_risk)
        if not dec.allow:
            self.rt.next_decision = f"Standing down: {dec.reason}."
            self._event("skip", f"{lg.label} signal skipped: {dec.reason}", bar_end)
            return
        cs = self.costs[lg.symbol]
        risk = dec.risk_dollars                      # already includes the leg's weight, and every cap was applied after it
        kind, n = contracts_for_risk(risk, ls.stop, cs.pv_mini, cs.pv_micro, self.max_minis, self.max_micros,
                                     cost_per_contract=cs.comm_mini, slip_points=2.0 * cs.slip + slip_add, cost_per_micro=cs.comm_micro,
                                     prefer_micros=bool(self.cfg.size_in_micros))
        if n < 1:
            self.rt.next_decision = f"{lg.label}: risk ${risk:,.0f} is below one micro contract at a {ls.stop:,.1f}-point stop, skipped."
            self._event("skip", self.rt.next_decision, bar_end)
            return
        sized = self._mini_eq(kind, n)
        kind, n, why_cap = self._fit_contract_cap(kind, n, lane)
        if n < 1:
            self.rt.next_decision = f"{lg.label}: {why_cap}, skipped."
            self._event("skip", self.rt.next_decision, bar_end)
            return
        if why_cap:
            risk = risk * self._mini_eq(kind, n) / max(sized, 1e-9)     # the smaller order risks proportionally less
            self._event("info", f"{lg.label}: {why_cap} ({n} {kind}).", bar_end)
        v = self.arbiter.request_entry(self.cfg.id, lg.label, lg.symbol, int(ls.sig), risk, self.rt.day_key, self._arbiter_limits())
        if not v.allow:
            self.rt.next_decision = f"Arbiter: {v.reason}."
            self._event("skip", f"{lg.label} signal skipped by the risk arbiter: {v.reason}", bar_end)
            return
        lane.pending = {"type": "entry", "leg": lg.label, "symbol": lg.symbol, "direction": int(ls.sig), "stop": float(ls.stop),
                        "tp": float(ls.tp) if math.isfinite(ls.tp) and ls.tp > 0 else None, "kind": kind, "qty": int(n),
                        "risk": float(risk), "mult": float(dec.multiplier), "why": dec.reason}
        if learned < 1.0:
            self._event("info", f"{lg.label}: {learned_why}.", bar_end)
        self.rt.next_decision = f"Entering {'long' if ls.sig > 0 else 'short'} {n} {kind} on {lg.label} at the next open (risk ${risk:,.0f})."
        self._execute_now(lane, bar_end)

    def _mini_eq(self, kind: str, qty: float) -> float:
        return float(qty) if kind == "mini" else float(qty) / 10.0

    def _open_mini_equiv(self, exclude: Optional[Lane] = None) -> float:
        """Contracts open or about to open across the bot's lanes (and on the whole broker account when it can be read), in mini equivalents."""
        own = 0.0
        for ln in self.lanes.values():
            if ln is exclude:
                continue
            if ln.pos is not None:
                own += self._mini_eq(ln.pos.kind, ln.pos.qty)
            if ln.pending and ln.pending.get("type") == "entry":
                own += self._mini_eq(ln.pending.get("kind", "micro"), ln.pending.get("qty", 0))
        own += sum(self._mini_eq(p.kind, p.qty) for p in self.swing_pos)
        fn = getattr(self.venue, "mini_equivalents", None)
        if self.live and fn is not None:
            held = fn()
            if held is None:
                return float("inf")                      # cannot see the account: never risk going over the firm's contract limit
            pend = sum(self._mini_eq(ln.pending.get("kind", "micro"), ln.pending.get("qty", 0)) for ln in self.lanes.values()
                       if ln is not exclude and ln.pending and ln.pending.get("type") == "entry")
            own = max(own, float(held) + pend)
        return own

    def _fit_contract_cap(self, kind: str, n: int, lane: "Lane") -> tuple:
        """Shrink an entry so the ACCOUNT never holds more than the prop firm's contract limit (``max_minis`` minis or ``max_minis`` x 10 micros, counted
        together: Lucid 50K = 4 minis or 40 micros across every instrument). Returns (kind, n, reason); reason is "" when nothing changed."""
        room = float(self.max_minis) - self._open_mini_equiv(exclude=lane)
        want = self._mini_eq(kind, n)
        if want <= room + 1e-9:
            return kind, n, ""
        if room <= 1e-9:
            return kind, 0, f"the account already holds its {self.max_minis}-mini contract limit"
        if kind == "mini" and int(math.floor(room + 1e-9)) >= 1:
            return "mini", int(math.floor(room + 1e-9)), f"cut to the account's {self.max_minis}-mini limit"
        micros = int(math.floor(room * 10 + 1e-9))
        micros = min(micros, n * 10 if kind == "mini" else n, int(self.max_micros))
        return "micro", micros, f"cut to the account's {self.max_minis}-mini / {self.max_micros}-micro limit"

    def _execute_now(self, lane: "Lane", bar_end: pd.Timestamp) -> None:
        """Live broker: the "next open" of the backtest is NOW. The bar that just closed reached the bot a few seconds after its close, so the order
        goes out immediately at the market instead of waiting a whole bar for the next one to complete (which would fill a minute late)."""
        if not self.immediate or not lane.pending or self.rt.status != "running":
            return
        et_exec = bar_end.tz_convert(ET)
        self._fill_pending(lane, lane.last_price, bar_end, et_exec)

    def _drop_pending(self, lane: "Lane") -> None:
        if lane.pending and lane.pending.get("type") == "entry":
            self.arbiter.release(self.cfg.id, lane.pending.get("leg", ""))
        lane.pending = None

    def _arbiter_limits(self) -> Limits:
        soft = float(getattr(self.rules, "soft_daily_limit", 0.0) or 0.0)
        cap = soft * float(self.cfg.daily_loss_cap_pct_of_soft) / 100.0 if 0 < soft < 1e11 else 0.0
        return Limits(max_open_positions=max(1, int(self.cfg.max_open_positions)), max_trades_per_day=int(self.cfg.max_trades_per_day),
                      daily_loss_cap_usd=cap)

    def _leg_may_enter(self, label: str) -> bool:
        cap = getattr(self.sources.get(label), "max_trades_per_day", None)
        if not cap:
            return True
        return self._lane.leg_day_trades.get((label, self.rt.day_key), 0) < int(cap)

    def _explain_idle(self) -> None:
        if self._lane.pos is not None:
            p = self._lane.pos
            self.rt.next_decision = f"In a {'long' if p.direction > 0 else 'short'} ({p.leg}); watching the stop and the strategy's exit."
            return
        dec = decide_risk(self.acct, self.gov, open_risk=self._open_risk(exclude=self._lane))
        self.rt.next_decision = (f"Watching for a signal. Next trade would risk ${dec.risk_dollars:,.0f} ({dec.reason})."
                                 if dec.allow else f"Standing down: {dec.reason}.")

    # --------------------------------------------------------------------------------------------------------------------- fills
    def _slip(self, symbol: str) -> float:
        return self.costs.get(symbol, next(iter(self.costs.values()))).slip

    def _open_position(self, pend: dict, open_px: float, t: pd.Timestamp) -> None:
        lane = self._lane
        d = int(pend["direction"])
        fill = open_px + d * self._slip(pend["symbol"])
        pos = OpenPos(leg=pend["leg"], symbol=pend["symbol"], direction=d, kind=pend["kind"], qty=int(pend["qty"]), entry_time=t.isoformat(),
                      entry_price=float(fill), stop_price=float(fill - d * pend["stop"]),
                      tp_price=(float(fill + d * pend["tp"]) if pend.get("tp") else None), risk_dollars=float(pend["risk"]),
                      stop_points=float(pend["stop"]), mult=float(pend["mult"]))
        be = float(getattr(self.sources.get(pend["leg"]), "breakeven_at", 0.0) or 0.0)
        ok, price, ticket, msg = self.venue.open(pos)
        if not ok:
            self.arbiter.release(self.cfg.id, pend["leg"])
            self._event("error", f"Order rejected: {msg}", t)
            self.rt.message = f"Order rejected: {msg}"
            lo = getattr(self.venue, "last_open", None) or {}
            if lo.get("flattened"):                  # it filled, could not be protected and was flattened: the round trip is a real (small) trade
                self._book_failed_entry(pend, pos, lo, t)
            return
        if price and not getattr(self.venue, "anchors_protection", False):
            pos.entry_price = float(price)
            pos.stop_price, pos.tp_price = float(price - d * pend["stop"]), (float(price + d * pend["tp"]) if pend.get("tp") else None)
        elif price:
            pos.entry_price = float(price)
        pos.ticket, pos.broker = ticket, not self.venue.simulated_fills
        if be > 0 and pos.tp_price:
            pos.be_price = float(pos.entry_price + be * (pos.tp_price - pos.entry_price))
        lane.pos = pos
        self.rt.day_trades += 1
        self.arbiter.on_open(self.cfg.id, pos.leg, pos.symbol, pos.direction, pos.qty, pos.risk_dollars, self.rt.day_key, pos.entry_time)
        k = (pos.leg, self.rt.day_key)
        lane.leg_day_trades[k] = lane.leg_day_trades.get(k, 0) + 1
        if self.copier is not None and self.live:
            self.copier.mirror_open(pos, risk_dollars=float(pend["risk"]))
        self._event("entry", f"{'Long' if d > 0 else 'Short'} {pos.qty} {pos.kind} {pos.symbol} @ {pos.entry_price:,.2f} "
                             f"(stop {pos.stop_price:,.2f}{', target %.2f' % pos.tp_price if pos.tp_price else ''}, risk ${pos.risk_dollars:,.0f}) · {pos.leg}", t)

    def _book_failed_entry(self, pend: dict, pos: OpenPos, lo: dict, t: pd.Timestamp) -> None:
        """An entry that filled but could not be protected was flattened by the venue: book that round trip so the ledger and the balance agree."""
        exit_px = float(lo.get("exit_price") or pos.entry_price)
        lane = self._lane
        lane.pos = pos
        self._book_close(pos, exit_px, t, "entry flattened: protective stop could not be confirmed", broker_closed=True)
        lane.pos = None
        self._after_trade(t)

    def _check_stops(self, h: float, l: float, t: pd.Timestamp) -> None:
        p = self._lane.pos
        assert p is not None
        slip = self._slip(p.symbol)
        why = "stop loss" if p.locked is None else ("profit lock" if p.locked > 0 else "break-even")
        if p.direction > 0:
            if l <= p.stop_price:
                return self._close_position(p.stop_price - slip, t, why)
            if p.tp_price is not None and h >= p.tp_price:
                return self._close_position(p.tp_price, t, "target")
        else:
            if h >= p.stop_price:
                return self._close_position(p.stop_price + slip, t, why)
            if p.tp_price is not None and l <= p.tp_price:
                return self._close_position(p.tp_price, t, "target")

    # ------------------------------------------------------------------------------------------- cut losers short, let winners run
    def _lock_cfg(self):
        from app.backtest import profit_lock as pl
        g = self.cfg.governor_cfg()
        tiers = pl.normalise_tiers(g.lock_tiers if g.lock_tiers else pl.DEFAULT_TIERS)
        return g, pl, tiers

    def _usd_per_point(self, p: OpenPos) -> float:
        cs = self.costs[p.symbol]
        return float(p.qty) * float(cs.pv_mini if p.kind == "mini" else cs.pv_micro)

    def _apply_pending_lock(self, p: OpenPos) -> None:
        """The rung earned on the previous bar moves the stop now (never within the bar that printed the high: no intrabar lookahead)."""
        if p.lock_next is None:
            return
        g, pl, tiers = self._lock_cfg()
        lock, p.lock_next = float(p.lock_next), None
        cs = self.costs[p.symbol]
        cost = (cs.comm_mini if p.kind == "mini" else cs.comm_micro) * p.qty
        new = pl.tightened(p.stop_price, pl.lock_stop_price(p.entry_price, p.direction, self._usd_per_point(p), lock, cost), p.direction)
        if new != p.stop_price:
            if self.live:
                if self.venue.update_stop(p, float(new)):               # the broker holds the moved stop: it fills at the exchange, not at the bot's next poll
                    p.locked, p.managed_at_broker = lock, True
                    if self.copier is not None:
                        self.copier.mirror_stop(p, p.stop_price)
                    return
                self._event("warn", f"{p.leg}: the broker refused the stop move; the bot manages the locked stop itself.", None)
            elif self.immediate:
                self.venue.update_stop(p, float(new))                    # the person is told to move their own stop
            p.stop_price, p.locked = float(new), lock

    def _move_to_breakeven(self, p: OpenPos, h: float, l: float) -> None:
        """A strategy's own BREAKEVEN_AT rule. Applied after the bar that reached the level, so the new stop only counts from the next bar."""
        if not (h >= p.be_price if p.direction > 0 else l <= p.be_price):
            return
        p.be_price = None
        new = max(p.stop_price, p.entry_price) if p.direction > 0 else min(p.stop_price, p.entry_price)
        if new == p.stop_price:
            return
        if self.live:
            if self.venue.update_stop(p, float(new)):
                p.stop_price, p.locked, p.managed_at_broker = float(new), 0.0, True
                if self.copier is not None:
                    self.copier.mirror_stop(p, p.stop_price)
                return
            self._event("warn", f"{p.leg}: the broker refused the stop move; the bot manages the break-even stop itself.", None)
        elif self.immediate:
            self.venue.update_stop(p, float(new))       # the signal desk tells the person to move their stop
        p.stop_price, p.locked = float(new), 0.0
        self._event("info", f"{p.leg}: price covered part of the way to target, stop moved to entry {p.entry_price:,.2f}.", None)

    def _soft_stop(self, h: float, l: float, t: pd.Timestamp) -> None:
        """Broker venues keep their own hard stop; a ratcheted (locked) stop is engine-managed and closes at market when a bar trades through it."""
        p = self._lane.pos
        if p is None or p.locked is None or p.managed_at_broker:
            return
        if (p.direction > 0 and l <= p.stop_price) or (p.direction < 0 and h >= p.stop_price):
            self._close_position(p.stop_price, t, "profit lock" if p.locked > 0 else "break-even")

    def _manage_open(self, p: OpenPos, h: float, l: float, c: float, t: pd.Timestamp) -> None:
        g, pl, tiers = self._lock_cfg()
        if not g.profit_lock and g.loss_cut_frac is None:
            return
        p.minutes += 1
        usd = self._usd_per_point(p)
        favourable = h if p.direction > 0 else l
        p.peak_usd = max(p.peak_usd, (favourable - p.entry_price) * p.direction * usd)
        if g.profit_lock and tiers:
            scale = float(g.lock_scale) * (max(p.risk_dollars, 1.0) / 500.0 if g.lock_scale_by_risk else 1.0)
            lock = pl.ladder_lock_dollars(p.peak_usd, pl.ProfitLockConfig(tiers=tiers, trail_frac=float(g.lock_trail_frac), scale=scale))
            if lock is not None and (p.locked is None or lock > p.locked):
                p.lock_next = lock
        if g.loss_cut_frac is not None and g.loss_cut_frac > 0:
            open_usd = (c - p.entry_price) * p.direction * usd
            cfg = pl.LoserCutConfig(cut_frac=float(g.loss_cut_frac), min_bars=int(g.loss_cut_min_minutes), max_mfe_frac=float(g.loss_cut_max_mfe_frac))
            if pl.should_cut_loser(p.minutes, open_usd, p.peak_usd, p.risk_dollars, cfg):
                self._close_position(c - p.direction * self._slip(p.symbol), t, "loss cut")

    def _broker_exit_price(self, h: float, l: float, c: float) -> float:
        p = self._lane.pos
        if p is None:
            return c
        if p.direction > 0:
            return p.stop_price if l <= p.stop_price else (p.tp_price if p.tp_price and h >= p.tp_price else c)
        return p.stop_price if h >= p.stop_price else (p.tp_price if p.tp_price and l <= p.tp_price else c)

    def _close_position(self, price: float, t: pd.Timestamp, reason: str, *, broker_closed: bool = False) -> None:
        p = self._lane.pos
        if p is None:
            return
        if self._book_close(p, price, t, reason, broker_closed=broker_closed):
            self._lane.pos = None
            self._after_trade(t)

    def _book_close(self, p: OpenPos, price: float, t: pd.Timestamp, reason: str, *, broker_closed: bool = False) -> bool:
        """Close ``p`` at the venue and book the trade row. True when it closed (the caller clears its own reference)."""
        if not broker_closed:
            ok, fill, msg = self.venue.close(p, price, reason)
            if not ok:
                self._event("error", f"Close failed: {msg}", t)
                self.rt.message = f"Close failed: {msg}. The position is still open at the broker."
                return False
            if fill:
                price = float(fill)
        cs = self.costs[p.symbol]
        pv, comm = (cs.pv_mini, cs.comm_mini) if p.kind == "mini" else (cs.pv_micro, cs.comm_micro)
        gross = p.direction * (price - p.entry_price) * p.qty * pv
        pnl = gross - comm * p.qty
        n = len(self.trades) + 1
        row = {"n": n, "bot": self.cfg.name, "leg": p.leg, "symbol": p.symbol, "side": "long" if p.direction > 0 else "short",
               "qty": p.qty, "kind": p.kind, "entry_time": p.entry_time, "exit_time": t.isoformat(), "entry": round(p.entry_price, 2),
               "exit": round(price, 2), "pnl": round(pnl, 2), "r_multiple": round(pnl / p.risk_dollars, 2) if p.risk_dollars else None,
               "risk": round(p.risk_dollars, 2), "reason": reason, "mult": round(p.mult, 2)}
        if self.venue.kind == "signal":
            row["ticket"] = p.ticket
        self.rt.day_realised += pnl
        self.arbiter.on_close(self.cfg.id, p.leg, pnl, self.rt.day_key)
        row["day"] = session_day(t.tz_convert(ET))
        self.acct.update(pnl, row["day"], risk=p.risk_dollars if p.risk_dollars > 0 else None)
        row["balance"] = round(self.acct.balance, 2)
        self.trades.append(row)
        del self.trades[:-5000]
        self.rt.trades_total += 1
        self.venue.book(row)
        if self.copier is not None and self.live:
            self.copier.mirror_close(p, reason)
        self._event("exit", f"{'Win' if pnl > 0 else 'Loss' if pnl < 0 else 'Flat'} ${pnl:+,.2f} · {p.leg} · {reason} · balance ${self.acct.balance:,.2f}", t)
        if self.on_trade:
            self.on_trade(row)
        return True

    def close_all(self, reason: str = "bot stopped: flattened") -> None:
        """Flatten every open position (intraday lanes and swing tranches) at each instrument's last price."""
        for ln in self.lanes.values():
            if ln.pos is not None and ln.last_price:
                self._lane = ln
                self._close_position(ln.last_price, pd.Timestamp(ln.last_time or self.rt.last_bar_time or pd.Timestamp.now(tz="UTC")), reason)
        for p in list(self.swing_pos):
            ln = self.lanes.get(p.symbol)
            if ln is not None and ln.last_price:
                t = pd.Timestamp(ln.last_time or self.rt.last_bar_time)
                if self._book_close(p, ln.last_price, t, reason):
                    self.swing_pos.remove(p)
        self._persist_state()

    def _after_trade(self, t: pd.Timestamp) -> None:
        a = self.acct
        if self.venue.supports_sync and not self.detached:
            self.venue.sync_state(a)
        if a.phase == "breached":
            self.rt.status, self.rt.halted_reason = "halted", "The account breached its loss floor."
            self.rt.breaches += 1
            for ln in self.lanes.values():
                self._drop_pending(ln)
            if self.copier is not None:
                self.copier.flatten_all("leader account breached")
            self._event("halt", "Account breached: bot halted. Reset the bot to start a new attempt.", t)
        elif a.phase == "passed":
            self.rt.passes += 1
            if self.venue.kind == "demo":
                # The T58 demo account is waiting on its owner: move on to the funded demo account or start the evaluation again. The bot
                # stops here so it never trades on while that choice is open; start it again after choosing.
                self.rt.status = "complete"
                self.rt.message = "Evaluation passed. Choose your next step on the Deploy page: move to the funded demo account or start the evaluation again."
                for ln in self.lanes.values():
                    self._drop_pending(ln)
                self._event("pass", f"Evaluation PASSED at ${a.balance:,.2f}. Pick what happens next on the Deploy page (funded demo account, or a fresh evaluation).", t)
            elif self._objective == "A" or self.venue.kind == "signal":     # a real funded account is a new account: set it up again
                self.rt.status, self.rt.message = "complete", "Evaluation passed. Objective complete."
                if self.venue.kind == "signal":
                    self.rt.message = "Evaluation passed (check it on your firm's dashboard). Set the desk up again for the funded account."
                for ln in self.lanes.values():
                    self._drop_pending(ln)
                self._event("pass", f"Evaluation PASSED at ${a.balance:,.2f}: objective A complete.", t)
            else:
                self._event("pass", f"Evaluation PASSED at ${a.balance:,.2f}: continuing on the funded stage.", t)
                a.to_funded()
                self.detached = True
        elif a.phase == "funded":
            if getattr(self.venue, "owns_payouts", False):
                res = self.venue.request_payout()                 # the T58 demo account applies its own payout rule and moves its own balance
                amt = float((res.get("payout") or {}).get("amount", 0.0)) if res.get("ok") else 0.0
            else:
                amt = a.take_payout()
            if amt > 0:
                self.rt.payouts += amt
                self._event("payout", f"Payout available: ${amt:,.0f} withdrawn (floor does not move down).", t)
        self.rt.message = {"running": "Running.", "complete": self.rt.message, "halted": self.rt.halted_reason}.get(self.rt.status, self.rt.message)

    # ------------------------------------------------------------------------------------------------------------ swing: Gate 27
    def _swing_session(self, et: pd.Timestamp) -> str:
        """CME session day: the New York calendar day shifted by the 18:00 ET Globex open (Sunday 18:00 belongs to Monday)."""
        return session_day(et)

    def _swing_qty(self, leg_label: str) -> int:
        return sum(p.qty for p in self.swing_pos if p.leg == leg_label)

    def _swing_step(self, t: pd.Timestamp, et: pd.Timestamp, bars: dict) -> None:
        sess = self._swing_session(et)
        g = self.g27
        if g.get("session") != sess:
            sd = pd.Timestamp(sess)
            if sd.weekday() >= 5:
                return
            g["session"], g["done"] = sess, False
        if g.get("done"):
            return
        legs = self.swing_legs
        if any(lg.symbol not in bars for lg in legs):
            return                                   # wait for the next minute that has a bar for every leg
        sd = pd.Timestamp(sess)
        src = self.sources[legs[0].label]
        month = sd.year * 12 + sd.month
        thr = self.acct.drawdown_from_peak / max(self.acct.peak_equity, 1.0) * 100.0
        guard = float(getattr(src, "dd_guard_pct", 25.0))
        if thr >= guard and self.swing_pos:
            for p in list(self.swing_pos):
                if self._book_close(p, bars[p.symbol][0], t, f"Gate 27 drawdown guard ({thr:.0f}% below the equity peak)"):
                    self.swing_pos.remove(p)
            g.update(month=month, step=g27.PHASE_IN_DAYS, start={}, target={lg.label: 0.0 for lg in legs}, done=True)
            self._event("halt", f"Gate 27 flattened: account is {thr:.0f}% below its peak. It rebuilds at the next monthly cycle.", t)
            return
        mult = 1.0
        dec = decide_risk(self.acct, self.gov)
        if self._objective == "NET":
            mult = float(dec.multiplier) if dec.multiplier else 1.0
        if g.get("month") != month:                                   # first session of a new month: a new cycle
            sigs = src.signals(sd)
            if sigs is not None:
                keyed = {lg.symbol: sigs.get(lg.symbol) for lg in legs}
                tgt = g27.target_notionals(keyed, self.acct.balance * mult, getattr(src, "cfg", g27.Gate27Config()))
                start = {}
                for lg in legs:
                    px = float(bars[lg.symbol][0])
                    cs = self.costs[lg.symbol]
                    unit = cs.pv_mini if any(p.kind == "mini" and p.leg == lg.label for p in self.swing_pos) else cs.pv_micro
                    start[lg.label] = self._swing_qty(lg.label) * px * unit
                g.update(month=month, step=0, start=start,
                         target={lg.label: float(tgt.get(lg.symbol, g.get("target", {}).get(lg.label, 0.0))) * float(lg.weight) for lg in legs})
                self._event("info", "Gate 27 cycle: " + ", ".join(f"{lg.label} {'LONG' if g['target'][lg.label] > 0 else 'FLAT'}" for lg in legs), t)
        cfg27 = getattr(src, "cfg", g27.Gate27Config())
        if g.get("step", cfg27.phase_in_days) < cfg27.phase_in_days:
            g["step"] = int(g["step"]) + 1
            for lg in legs:
                self._swing_adjust(lg, g27.phase_notional(float(g["start"].get(lg.label, 0.0)), float(g["target"].get(lg.label, 0.0)), int(g["step"]), cfg27),
                                   float(bars[lg.symbol][0]), t)
        g["done"] = True

    def _swing_adjust(self, lg, want_notional: float, price: float, t: pd.Timestamp) -> None:
        cs = self.costs[lg.symbol]
        n_mini = g27.contracts_for_notional(want_notional, price, cs.pv_mini)
        kind, unit_pv = ("mini", cs.pv_mini) if n_mini >= 2 else ("micro", cs.pv_micro)
        want = n_mini if kind == "mini" else g27.contracts_for_notional(want_notional, price, cs.pv_micro, max_contracts=self.max_micros * 10)
        have_kinds = {p.kind for p in self.swing_pos if p.leg == lg.label}
        if have_kinds and kind not in have_kinds:                       # the leg changed contract size: close the old tranches first
            for p in [p for p in self.swing_pos if p.leg == lg.label]:
                if self._book_close(p, price - self._slip(lg.symbol), t, "Gate 27 resize"):
                    self.swing_pos.remove(p)
            cur = 0
        else:
            cur = self._swing_qty(lg.label)
        diff = int(want) - cur
        if diff > 0:
            fill = price + self._slip(lg.symbol)
            pos = OpenPos(leg=lg.label, symbol=lg.symbol, direction=1, kind=kind, qty=diff, entry_time=t.isoformat(), entry_price=float(fill),
                          stop_price=0.0, tp_price=None, risk_dollars=0.0, stop_points=0.0, mult=1.0)
            ok, px, ticket, msg = self.venue.open(pos)
            if not ok:
                self._event("error", f"Gate 27 order rejected: {msg}", t)
                return
            if px:
                pos.entry_price = float(px)
            pos.ticket, pos.broker = ticket, not self.venue.simulated_fills
            self.swing_pos.append(pos)
            self._event("entry", f"Gate 27 BUY {diff} {kind} {lg.symbol} @ {pos.entry_price:,.2f} (target {int(want)})", t)
        elif diff < 0:
            remaining = -diff
            for p in [p for p in self.swing_pos if p.leg == lg.label]:           # oldest first
                if remaining <= 0:
                    break
                px = price - self._slip(lg.symbol)
                if p.qty <= remaining:
                    if self._book_close(p, px, t, "Gate 27 reduce"):
                        self.swing_pos.remove(p)
                        remaining -= p.qty
                else:
                    keep = p.qty - remaining
                    old = p.qty
                    p.qty = remaining
                    if self._book_close(p, px, t, "Gate 27 reduce"):
                        self.swing_pos.remove(p)
                        rest = OpenPos(leg=p.leg, symbol=p.symbol, direction=1, kind=p.kind, qty=keep, entry_time=p.entry_time, entry_price=p.entry_price,
                                       stop_price=0.0, tp_price=None, risk_dollars=0.0, stop_points=0.0, mult=1.0)
                        self.swing_pos.append(rest)
                        remaining = 0
                    else:
                        p.qty = old
