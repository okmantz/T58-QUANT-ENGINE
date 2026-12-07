"""2026-12-07: firms that ban bots get no automated orders; the signal desk gives a person the trade and tracks their fills."""
from __future__ import annotations

import json

import pandas as pd
import pytest

from app.bots import learning, price_push, runner, signal_desk, store
from app.bots.models import AccountLink, BotConfig
from app.bots.venues import OpenPos
from app.live_deploy.broker_registry import apply_automation_ban
from app.prop import automation_policy
from app.prop.presets import get_preset


@pytest.fixture(autouse=True)
def _isolated_bars(monkeypatch, tmp_path):
    monkeypatch.setattr(price_push, "get_app_base_dir", lambda: tmp_path)


# ---------------------------------------------------------------------------------------------------------------- the ban
@pytest.mark.parametrize("name", ["Alpha Futures", "alpha 50k #2", "Apex", "Take Profit Trader", "Leeloo Trading"])
def test_banned_firms_are_recognised(name):
    assert automation_policy.banned_firm(name)


@pytest.mark.parametrize("name", ["Lucid Trading", "TopOne Trader", "Alphabet broker", ""])
def test_other_names_are_not_banned(name):
    assert automation_policy.banned_firm(name) is None


def test_a_banned_adapter_refuses_every_order():
    class Adapter:
        sent = 0

        def place_market_order(self, *a, **k):
            Adapter.sent += 1

        def close_all(self, *a, **k):
            Adapter.sent += 1

    a = apply_automation_ban(Adapter(), "bots are banned")
    assert a.automation_ban == "bots are banned"
    for name in ("place_market_order", "close_all"):
        try:
            getattr(a, name)("MNQ")
        except Exception:  # noqa: BLE001 -- refusing may raise or return a refusal
            pass
    assert Adapter.sent == 0


def test_alpha_rules_match_the_firm_pages():
    p = get_preset("alpha_zero_50k")
    assert p.trailing_lock and p.flatten_time_ct == "15:20" and not p.algo_trading_allowed
    assert runner._desk_flatten_time(BotConfig(account=AccountLink(venue="signal", preset_key="alpha_zero_50k"))) == "16:10"


# ------------------------------------------------------------------------------------------------------------- price push
def _alert(**kw):
    base = {"symbol": "CME_MINI:MNQ1!", "interval": "1", "time": "2026-12-07T15:00:00Z", "open": 100, "high": 101, "low": 99, "close": 100.5, "volume": 3}
    base.update(kw)
    return base


def test_alert_is_stored_and_micro_maps_to_its_root():
    assert price_push.add_alert(_alert())["symbol"] == "NQ"
    price_push.add_alert(_alert())                                  # a re-sent alert does not duplicate the bar
    assert price_push.status()["NQ"]["bars"] == 1


@pytest.mark.parametrize("bad", [{"symbol": "AAPL"}, {"close": -1}, {"high": 1}, {"time": "nonsense"}, {"interval": "5"}])
def test_bad_alerts_are_rejected(bad):
    with pytest.raises(ValueError):
        price_push.add_alert(_alert(**bad))


def test_push_feed_has_no_order_methods():
    feed = price_push.PushFeed()
    assert not any(hasattr(feed, n) for n in ("place_market_order", "close_all", "close_position", "modify_stop"))


# ------------------------------------------------------------------------------------------------------------ the tickets
def _venue(bot="bot-a"):
    return signal_desk.SignalVenue(bot, "Bot A", "Alpha 1", notify=False)


def _pos(symbol="NQ", direction=1, price=20000.0):
    return OpenPos(leg="Open Drive", symbol=symbol, direction=direction, kind="micro", qty=2, entry_price=price, entry_time="2026-12-07T15:00:00+00:00",
                   stop_points=20.0, stop_price=price - direction * 20.0, tp_price=price + direction * 40.0, risk_dollars=80.0, ticket="", mult=2.0)


def _open(venue, pos):
    ok, _price, ticket, why = venue.open(pos)
    assert ok, why
    pos.ticket = ticket
    return ticket


def test_ticket_lifecycle_books_your_fill_not_the_model():
    v, pos = _venue(), _pos()
    tid = _open(v, pos)
    assert signal_desk.record(tid, "entry", price=20001.0)["ok"]
    v.book({"ticket": tid, "exit": 20040.0, "pnl": 160.0, "reason": "target", "day": "2026-12-07"})
    assert signal_desk.get_ticket(tid)["status"] == "closing"
    assert signal_desk.record(tid, "exit", price=20031.0)["ok"]
    t = signal_desk.get_ticket(tid)
    assert t["status"] == "done"
    assert 110 < t["your_pnl"] <= 120                              # 30 points x 2 MNQ x $2, less commission
    assert signal_desk.adjustment_of(t) == round(t["your_pnl"] - 160.0, 2)
    rows = signal_desk.overlay_trades([{"ticket": tid, "pnl": 160.0}], [t])
    assert rows[0]["pnl"] == t["your_pnl"] and rows[0]["filled"] == "yours"


def test_skipping_closes_the_model_and_drops_the_trade():
    v, pos = _venue(), _pos()
    tid = _open(v, pos)
    signal_desk.record(tid, "skip")
    assert v.poll(pos)["why"] == "you skipped this trade"
    v.book({"ticket": tid, "exit": 20000.0, "pnl": -3.0, "reason": "skipped"})
    assert signal_desk.overlay_trades([{"ticket": tid, "pnl": -3.0}], signal_desk.list_tickets()) == []


def test_opposite_side_on_a_correlated_contract_is_refused_across_accounts():
    _open(_venue(), _pos("NQ", 1))
    ok, _p, _t, why = _venue("bot-b").open(_pos("ES", -1, 6000.0))
    assert not ok and "hedge" in why


def test_implausible_fill_is_rejected():
    tid = _open(_venue(), _pos())
    assert not signal_desk.record(tid, "entry", price=2000.0)["ok"]
    assert not signal_desk.record(tid, "exit", price=20010.0)["ok"]      # no entry yet and no P&L


def test_signal_venue_never_assumes_a_payout():
    assert _venue().request_payout() == {"ok": False}


def test_account_correction_moves_balance_and_floor():
    state = {"balance": 50_000.0, "day_start": 50_000.0, "eod_high": 50_000.0, "peak_equity": 50_000.0, "floor": 48_000.0, "day": "2026-12-07", "phase": "evaluation"}
    signal_desk.apply_delta(state, -2_100.0, "2026-12-07")
    assert state["balance"] == 47_900.0 and state["phase"] == "breached"


# --------------------------------------------------------------------------------------------------------------- learning
def _result(i, r, slip=1.0):
    return {"id": f"t{i}", "leg": "Open Drive", "symbol": "NQ", "risk": 100.0, "your_pnl": r * 100.0, "your_entry": 20000.0 + slip,
            "model_entry": 20000.0, "direction": 1, "created": f"2026-12-07T00:{i:02d}:00Z", "skipped": False}


def test_learning_only_ever_shrinks_size():
    for i in range(20):
        learning.record_ticket(_result(i, +2.0))
    assert learning.leg_multiplier("Open Drive")[0] == 1.0          # winning never raises size above the tested size
    for i in range(20, 50):
        learning.record_ticket(_result(i, -1.0))
    assert learning.leg_multiplier("Open Drive")[0] < 1.0
    assert learning.extra_slip("NQ") == 1.0


def test_learning_forgets_an_undone_ticket():
    learning.record_ticket(_result(1, -1.0))
    learning.record_ticket({**_result(1, -1.0), "your_pnl": None})
    assert learning.summary()["legs"] == []


def test_learning_can_be_switched_off(monkeypatch):
    for i in range(30):
        learning.record_ticket(_result(i, -1.0))
    monkeypatch.setenv("T58_DISABLE_BOT_LEARNING", "1")
    assert learning.leg_multiplier("Open Drive") == (1.0, "")


# ------------------------------------------------------------------------------------------------------------------ web
@pytest.fixture
def client():
    from app.web.server import app
    app.config["TESTING"] = True
    return app.test_client()


def test_desk_page_and_setup(client):
    assert client.get("/trading-bots/signal-desk").status_code == 200
    r = client.post("/trading-bots/api/desk/setup", json={"bot_id": "bot-pass", "preset_key": "alpha_zero_50k", "balance": "50,000", "floor": "48000"})
    assert r.get_json()["ok"]
    cfg = store.get_bot("bot-pass")["config"]
    assert cfg["account"]["venue"] == "signal" and cfg["hedge_guard"]
    # the ordinary Start button never starts a desk bot
    assert client.post("/trading-bots/api/bot/bot-pass/start", json={}).status_code == 409
    # and saving other settings keeps it on the desk
    assert client.post("/trading-bots/api/bot/bot-pass/settings", json={"name": "A", "account": {"venue": "signal"}}).get_json()["ok"]
    assert store.get_bot("bot-pass")["config"]["account"]["preset_key"] == "alpha_zero_50k"


def test_desk_will_not_start_without_prices(client):
    client.post("/trading-bots/api/desk/setup", json={"bot_id": "bot-pass", "preset_key": "alpha_zero_50k"})
    r = client.post("/trading-bots/api/desk/start", json={"bot_id": "bot-pass"})
    assert r.status_code == 409 and "prices" in r.get_json()["error"]


def test_bar_webhook_needs_the_secret_url(client):
    assert client.post("/webhook/tradingview/wrong/bars", data="{}").status_code == 404
    r = client.post(f"/webhook/tradingview/{price_push.token()}/bars", data=json.dumps(_alert()), content_type="text/plain")
    assert r.status_code == 200 and r.get_json()["symbol"] == "NQ"


# ------------------------------------------------------------------------------------------------------- restart safety
def test_restart_keeps_payout_totals_and_per_strategy_trade_counts():
    from app.bots.arbiter import Arbiter
    from app.bots.engine import BotEngine, rules_for_account
    from app.bots.models import BotRuntime

    cfg = BotConfig.from_dict(store.get_bot("bot-pass")["config"])
    rules, mx, mm = rules_for_account(cfg.account, objective=cfg.objective)

    def engine(rt):
        return BotEngine(cfg, rt, [], [], _venue(), {}, rules=rules, max_minis=mx, max_micros=mm, arbiter=Arbiter("restart-test"))

    first = engine(BotRuntime())
    first.rt.day_key = "2026-12-07"
    first.acct.payouts_total, first.acct.eq_eod_peak = 1234.0, 51_000.0
    lane = next(iter(first.lanes.values()))
    lane.leg_day_trades = {("Open Drive", "2026-12-07"): 1}
    first._persist_state()
    again = engine(first.rt)
    assert again.acct.payouts_total == 1234.0 and again.acct.eq_eod_peak == 51_000.0
    assert next(iter(again.lanes.values())).leg_day_trades == {("Open Drive", "2026-12-07"): 1}


def test_a_restart_never_enters_on_old_bars():
    from app.bots.arbiter import Arbiter
    from app.bots.engine import BotEngine, rules_for_account
    from app.bots.signals import LegSignal
    from app.bots.models import BotRuntime

    cfg = BotConfig.from_dict(store.get_bot("bot-pass")["config"])
    rules, mx, mm = rules_for_account(cfg.account, objective=cfg.objective)
    eng = BotEngine(cfg, BotRuntime(), [], [], _venue(), {}, rules=rules, max_minis=mx, max_micros=mm, arbiter=Arbiter("old-bars"))
    label, leg = next(iter(eng.leg_by_label.items()))
    lane = eng.lanes[leg.symbol]
    eng._lane = lane
    lane.prev_sig[label] = 0                                        # flat before: a fresh signal now
    bar_end = pd.Timestamp("2026-12-07T15:00:00Z")
    eng.no_entries_before = bar_end                                 # this bar is history being caught up
    eng._decide({label: LegSignal(sig=1, stop=20.0, tp=40.0, bar_close=bar_end)}, bar_end.tz_convert("America/New_York"), bar_end)
    assert lane.pending is None and lane.pos is None
    assert "Catching up" in eng.rt.next_decision


def test_a_public_tunnel_only_reaches_the_webhooks(client):
    tunnel = {"Host": "some-words.trycloudflare.com"}
    assert client.get("/trading-bots/signal-desk", headers=tunnel).status_code == 403
    assert client.get("/trading-bots/api/desk", headers=tunnel).status_code == 403
    assert client.post("/trading-bots/api/desk/new-url", json={}, headers=tunnel).status_code == 403
    r = client.post(f"/webhook/tradingview/{price_push.token()}/bars", data=json.dumps(_alert()), content_type="text/plain", headers=tunnel)
    assert r.status_code == 200
