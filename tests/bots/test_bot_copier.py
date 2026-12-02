"""BotCopier: follower accounts mirror the bot's broker trades, each with its own stop, sizing and failure isolation."""
from __future__ import annotations

import pytest

from app.bots.copier import BotCopier, Follower
from app.bots.models import OpenPos
from app.bots.venues import BrokerVenue
from tests.bots.fakebroker import FakeBroker


def _leader_pos(qty=6):
    return OpenPos(leg="L", symbol="NQ", direction=1, kind="micro", qty=qty, entry_time="2026-12-02T15:00:00+00:00", entry_price=20_000.0,
                   stop_price=19_980.0, tp_price=20_040.0, risk_dollars=qty * 40.0, stop_points=20.0, mult=1.0)


def _follower(mode="multiplier", value=0.5, broker=None, aid="f1", size=0.0):
    b = broker or FakeBroker()
    v = BrokerVenue(b, "MNQ", contract_size=2.0, sleep=lambda s: None, confirm_delay=0)
    v.symbol_map = {"NQ": "MNQ"}
    return Follower(account_id=aid, venue=v, size_mode=mode, size_value=value, account_size=size, label=aid), b


def test_multiplier_sizing_and_a_stop_on_the_follower():
    f, fb = _follower("multiplier", 0.5)
    c = BotCopier([f])
    c.mirror_open(_leader_pos(6), risk_dollars=240.0)
    assert f.pos is not None and f.pos.qty == 3 and fb.positions[0].volume == 3.0
    assert fb.positions[0].sl == 19_980.0


def test_fixed_and_risk_sizing():
    f1, b1 = _follower("fixed", 2, aid="a")
    f2, b2 = _follower("risk", 100.0, aid="b")          # $100 risk at $40 per micro (leader: 240 / 6) = 2 micros
    BotCopier([f1, f2]).mirror_open(_leader_pos(6), risk_dollars=240.0)
    assert b1.positions[0].volume == 2.0 and b2.positions[0].volume == 2.0


def test_a_size_that_rounds_to_zero_is_skipped_not_rounded_up():
    f, fb = _follower("multiplier", 0.1)
    BotCopier([f]).mirror_open(_leader_pos(3), risk_dollars=120.0)
    assert f.pos is None and not fb.positions


def test_close_flattens_every_follower():
    f1, b1 = _follower(aid="a")
    f2, b2 = _follower(aid="b")
    c = BotCopier([f1, f2])
    lp = _leader_pos(4)
    c.mirror_open(lp, risk_dollars=160.0)
    c.mirror_close(lp, "signal off")
    assert not b1.positions and not b2.positions and f1.pos is None and f1.trades == 1


def test_stop_moves_shift_by_the_same_distance():
    f, fb = _follower()
    c = BotCopier([f])
    lp = _leader_pos(4)
    c.mirror_open(lp, risk_dollars=160.0)
    c.mirror_stop(lp, 20_005.0)                                # leader locked +5 points
    assert fb.positions[0].sl == pytest.approx(20_005.0)


def test_one_failing_follower_does_not_stop_the_others():
    bad = FakeBroker()
    bad.place_market_order = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    f1, _ = _follower(broker=bad, aid="bad")
    f2, b2 = _follower(aid="good")
    c = BotCopier([f1, f2])
    c.mirror_open(_leader_pos(4), risk_dollars=160.0)
    assert f1.pos is None and f1.failures == 1 and f2.pos is not None and b2.positions


def test_a_follower_is_switched_off_after_repeated_failures():
    bad = FakeBroker()
    bad.place_market_order = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    f, _ = _follower(broker=bad)
    c = BotCopier([f])
    for _ in range(3):
        c.mirror_open(_leader_pos(4), risk_dollars=160.0)
    assert not f.enabled


def test_a_follower_stopped_out_at_its_broker_is_noticed():
    f, fb = _follower()
    c = BotCopier([f])
    c.mirror_open(_leader_pos(4), risk_dollars=160.0)
    fb.hit_stop()
    c.poll()
    assert f.pos is None and f.trades == 1 and f.pnl_total < 0


def test_snapshot_survives_a_restart_and_reconcile_checks_the_broker():
    f, fb = _follower()
    c = BotCopier([f])
    c.mirror_open(_leader_pos(4), risk_dollars=160.0)
    snap = c.snapshot()
    f2 = Follower(account_id="f1", venue=f.venue, size_mode="multiplier", size_value=0.5, label="f1",
                  pos=OpenPos.from_dict(snap[0]["pos"]))
    c2 = BotCopier([f2])
    assert c2.reconcile() == [] and f2.pos is not None
    fb.positions.clear()                                       # it was closed while the app was down
    assert "gone at the broker" in c2.reconcile()[0] and f2.pos is None


def test_flatten_all_closes_followers_and_ignores_unprotected_swing_tranches():
    f, fb = _follower()
    c = BotCopier([f])
    c.mirror_open(_leader_pos(4), risk_dollars=160.0)
    swing = _leader_pos(4)
    swing.stop_points, swing.stop_price = 0.0, 0.0
    c.mirror_open(swing)                                       # not copied
    c.flatten_all("session flatten")
    assert not fb.positions and f.pos is None


def test_from_config_never_copies_a_bot_onto_its_own_account_and_isolates_connection_errors():
    from app.bots.models import BotConfig
    cfg = BotConfig(name="t")
    cfg.account.account_id, cfg.account.broker_symbol = "lead", "MNQ"
    cfg.copier = [{"account_id": "lead"}, {"account_id": "ok", "size_mode": "fixed", "size_value": 1}, {"account_id": "down"}]
    class A:
        def __init__(self, i): self.id, self.label = i, i
    def factory(acct):
        if acct.id == "down":
            raise RuntimeError("refused")
        return FakeBroker()
    c = BotCopier.from_config(cfg, adapter_factory=factory, accounts=[A("lead"), A("ok"), A("down")], symbol_map={"NQ": "MNQ"})
    assert [f.account_id for f in c.followers] == ["ok", "down"]
    assert c.followers[0].enabled and not c.followers[1].enabled and "refused" in c.followers[1].note
