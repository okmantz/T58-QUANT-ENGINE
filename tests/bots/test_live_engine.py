"""BotEngine on a live broker venue: wall-clock flatten, stop fills noticed between bars, equity guard, ledger agrees with the broker."""
from __future__ import annotations

import dataclasses

import pandas as pd
import pytest

from app.bots import presets
from app.bots.arbiter import Arbiter
from app.bots.engine import BotEngine, rules_for_account
from app.bots.models import BotRuntime, OpenPos
from app.bots.venues import BrokerVenue
from tests.bots.fakebroker import FakeBroker


def _engine(broker=None, **cfg_kw):
    b = broker or FakeBroker()
    cfg = presets.preset_configs()[0]
    cfg.account.venue, cfg.account.broker_symbol, cfg.account.account_id = "broker", "MNQ", "acct-1"
    for k, v in cfg_kw.items():
        setattr(cfg, k, v)
    v = BrokerVenue(b, "MNQ", contract_size=2.0, sleep=lambda s: None, confirm_delay=0)
    v.symbol_map = {lg.symbol: "MNQ" for lg in cfg.legs}
    rules, mx, mm = rules_for_account(cfg.account, objective=cfg.objective)
    rt = BotRuntime(status="running", mode="feed")
    eng = BotEngine(cfg, rt, [], [], v, {}, rules=rules, max_minis=mx, max_micros=mm, arbiter=Arbiter.memory())
    return eng, b, v


def _open(eng, v, qty=5):
    lane = eng.lanes[eng.primary]
    p = OpenPos(leg="L", symbol=eng.primary, direction=1, kind="micro", qty=qty, entry_time="2026-12-02T15:00:00+00:00", entry_price=20_000.0,
                stop_price=19_980.0, tp_price=20_040.0, risk_dollars=qty * 40.0, stop_points=20.0, mult=1.0)
    ok, *_ = v.open(p)
    assert ok
    lane.pos = p
    lane.last_price = 20_000.0
    eng._lane = lane
    return lane, p


def test_the_engine_knows_it_is_live():
    eng, *_ = _engine()
    assert eng.live


def test_session_flatten_happens_before_the_deadline_not_a_bar_after():
    eng, b, v = _engine()
    lane, _ = _open(eng, v)
    eng.on_clock(pd.Timestamp("2026-12-02 21:30:00", tz="UTC"))          # 16:30 ET: far from the deadline
    assert b.positions and lane.pos is not None
    eng.on_clock(pd.Timestamp("2026-12-02 21:44:45", tz="UTC"))          # 16:44:45 ET: inside the 20 s lead of 16:45
    assert not b.positions and lane.pos is None and len(eng.trades) == 1
    assert eng.trades[0]["reason"].startswith("session flatten") or "flatten" in str(eng.trades[0])


def test_a_stop_that_filled_at_the_broker_is_booked_at_the_brokers_price():
    eng, b, v = _engine()
    lane, p = _open(eng, v)
    b.hit_stop()
    eng._last_clock_poll = 0.0
    eng.on_clock(pd.Timestamp("2026-12-02 15:10:00", tz="UTC"))
    assert lane.pos is None and len(eng.trades) == 1
    assert eng.trades[0]["exit"] == pytest.approx(19_980.0)
    assert eng.trades[0]["pnl"] < 0


def test_equity_through_the_loss_floor_flattens_and_halts():
    eng, b, v = _engine()
    lane, _ = _open(eng, v)
    b.equity_override = eng.acct.floor + 1.0                              # a gap took open P&L to the floor before any trade closed
    eng._last_clock_poll = 0.0
    eng.on_clock(pd.Timestamp("2026-12-02 15:10:00", tz="UTC"))
    assert eng.rt.status == "halted" and not b.positions
    assert "floor" in eng.rt.halted_reason.lower()


def test_nothing_happens_on_the_clock_when_the_bot_is_not_running():
    eng, b, v = _engine()
    _open(eng, v)
    eng.rt.status = "stopped"
    eng.on_clock(pd.Timestamp("2026-12-02 21:44:55", tz="UTC"))
    assert b.positions


def test_simulated_venues_do_not_use_the_clock():
    from app.bots.venues import PaperVenue
    cfg = presets.preset_configs()[0]
    eng = BotEngine(cfg, BotRuntime(status="running"), [], [], PaperVenue(), {})
    assert not eng.live
    eng.on_clock(pd.Timestamp("2026-12-02 21:44:55", tz="UTC"))           # a no-op
