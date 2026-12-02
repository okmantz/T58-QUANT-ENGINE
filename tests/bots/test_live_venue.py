"""BrokerVenue against a scripted broker: size guard, stop anchoring on the real fill, stop confirmation, tracking, outages."""
from __future__ import annotations

import pytest

from app.bots.models import OpenPos
from app.bots.venues import BrokerVenue
from tests.bots.fakebroker import FakeBroker


def _pos(qty=5, direction=1, kind="micro", stop_pts=20.0, entry=20_000.0, tp_pts=40.0):
    return OpenPos(leg="L", symbol="NQ", direction=direction, kind=kind, qty=qty, entry_time="2026-12-02T15:00:00+00:00", entry_price=entry,
                   stop_price=entry - direction * stop_pts, tp_price=entry + direction * tp_pts, risk_dollars=qty * stop_pts * 2.0,
                   stop_points=stop_pts, mult=1.0)


def _venue(broker=None, **kw):
    b = broker or FakeBroker()
    v = BrokerVenue(b, "MNQ", contract_size=2.0, sleep=lambda s: None, confirm_delay=0, **kw)
    v.symbol_map = {"NQ": "MNQ"}
    return v, b


def test_entry_sends_whole_contracts_and_a_stop_with_the_order():
    v, b = _venue()
    ok, px, ticket, msg = v.open(_pos(qty=5))
    assert ok, msg
    assert b.orders_sent[0]["volume"] == 5.0                      # 5 micros = 5 contracts, never 10x
    assert b.orders_sent[0]["sl"] == 19_980.0 and b.orders_sent[0]["tp"] == 20_040.0
    assert b.positions[0].sl == 19_980.0


def test_stop_and_target_are_reanchored_on_the_real_fill():
    v, b = _venue(FakeBroker(fill_slip=1.5))
    p = _pos()
    ok, px, ticket, msg = v.open(p)
    assert ok and px == 20_001.5
    assert p.entry_price == 20_001.5 and p.stop_price == 19_981.5 and p.tp_price == 20_041.5   # stop is stop_points from the FILL
    assert b.positions[0].sl == 19_981.5


def test_stop_is_snapped_to_the_tick_toward_the_entry():
    v, b = _venue(FakeBroker(fill_slip=0.1))
    p = _pos(stop_pts=20.1)
    assert v.open(p)[0]
    assert (p.stop_price / 0.25) == pytest.approx(round(p.stop_price / 0.25))
    assert p.stop_price >= p.entry_price - 20.1 - 1e-9              # never farther from the entry than sized


def test_a_size_that_would_be_ten_times_too_big_is_refused():
    b = FakeBroker()
    b.to_broker_qty = lambda units, cs, upl: 50.0                  # a broken conversion: 10x the 5 sized
    v, _ = _venue(b)
    ok, px, ticket, msg = v.open(_pos(qty=5))
    assert not ok and "size mismatch" in msg and not b.orders_sent


def test_a_position_that_cannot_be_protected_is_flattened():
    b = FakeBroker()
    b.drop_stop_on_fill = True
    b.refuse_stop_modify = True
    v, _ = _venue(b)
    ok, px, ticket, msg = v.open(_pos())
    assert not ok and "flattened" in msg
    assert not b.positions and v.last_open.get("flattened")


def test_poll_treats_an_unreadable_broker_as_unknown_not_flat():
    v, b = _venue()
    p = _pos()
    assert v.open(p)[0]
    b.unreadable = True
    assert v.poll(p) is None                                        # keep the position, keep trying
    b.unreadable = False
    assert v.poll(p) is None


def test_poll_reports_a_stop_fill_with_the_brokers_exit_price():
    v, b = _venue()
    p = _pos()
    assert v.open(p)[0]
    b.hit_stop()
    got = v.poll(p)
    assert got and got["closed"] and got["exit_price"] == pytest.approx(19_980.0)


def test_poll_follows_the_position_id_the_broker_reports():
    v, b = _venue()
    p = _pos()
    assert v.open(p)[0]
    b.positions[0].ticket = "999"
    assert v.poll(p) is None and p.ticket == "999"


def test_update_stop_moves_the_stop_at_the_broker_and_refusal_is_reported():
    v, b = _venue()
    p = _pos()
    assert v.open(p)[0]
    assert v.update_stop(p, 20_005.1) and b.positions[0].sl == 20_005.25 and p.stop_price == 20_005.25
    b.refuse_stop_modify = True
    assert not v.update_stop(p, 20_010.0) and b.positions[0].sl == 20_005.25


def test_close_when_already_flat_never_opens_a_reverse_position():
    v, b = _venue()
    p = _pos()
    assert v.open(p)[0]
    b.hit_stop()
    ok, px, msg = v.close(p, 19_990.0, "signal off")
    assert ok and not b.positions and len(b.orders_sent) == 1


def test_close_returns_the_fill_and_leaves_the_account_flat():
    v, b = _venue(FakeBroker(fill_slip=0.5))
    p = _pos()
    assert v.open(p)[0]
    b.last_price = 20_010.0
    ok, px, msg = v.close(p, 20_010.0, "signal off")
    assert ok and px == 20_009.5 and not b.positions


def test_equity_is_read_from_the_broker_including_open_pnl():
    from app.bots.engine import rules_for_account
    from app.bots.models import AccountLink
    v, b = _venue()
    p = _pos(qty=5)
    assert v.open(p)[0]
    b.last_price = 19_990.0
    class _S: balance = peak_equity = floor = day_start = 0.0
    st = _S()
    v.sync_state(st)
    assert st.balance == 50_000.0 and v.equity < 50_000.0 and v.open_pnl < 0
