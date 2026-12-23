"""TradersPost venue and its gates."""
import pandas as pd
import pytest

from app.bots import traderspost as tp
from app.bots.models import BotConfig, BotLeg, OpenPos

URL = "https://webhooks.traderspost.io/trading/webhook/abc-123/secret"


def settings(firm="Lucid Trading"):
    return tp.TradersPostSettings(url=URL, firm=firm, override_on=True)


def venue(replies, sent):
    def post(url, payload):
        sent.append(payload)
        r = replies.pop(0) if replies else (200, {"success": True, "id": "x"})
        if isinstance(r, Exception):
            raise r
        return r
    return tp.TradersPostVenue(settings(), post=post, sleep=lambda s: None, symbols=["NQ"])


def pos(direction=1):
    return OpenPos(leg="L", symbol="NQ", direction=direction, kind="micro", qty=3, entry_price=20000.1, stop_points=20.0, risk_dollars=120.0, mult=1.0,
                   stop_price=20000.1 - direction * 20, tp_price=20000.1 + direction * 40, entry_time="2026-12-22T15:00:00+00:00")


@pytest.mark.parametrize("url,ok", [(URL, True), ("http://webhooks.traderspost.io/trading/webhook/a/b", False),
                                    ("https://evil.example/trading/webhook/a/b", False), (URL + "?x=1", False)])
def test_only_traderspost_urls(url, ok):
    assert tp.valid_url(url) is ok


def test_front_month_rolls_with_the_market():
    assert tp.contract_symbol("MNQ", pd.Timestamp("2026-12-23", tz="UTC")) == "MNQH2027"
    assert tp.contract_symbol("NQ", pd.Timestamp("2026-11-02", tz="UTC")) == "NQZ2026"
    assert tp.contract_symbol("MGC", pd.Timestamp("2026-12-23", tz="UTC")) == "MGCG2027"


def test_entry_carries_stop_and_target_snapped_toward_entry():
    sent = []
    p = pos()
    ok, price, _t, msg = venue([], sent).open(p)
    assert ok and not msg and price == p.entry_price
    o = sent[0]
    assert (o["action"], o["quantity"], o["orderType"]) == ("buy", 3, "market")
    assert o["stopLoss"] == {"type": "stop", "stopPrice": 19980.25} and o["takeProfit"] == {"limitPrice": 20040.0}
    assert p.contract.startswith("MNQ") and p.stop_price == 19980.25


def test_unconfirmed_entry_is_exited_and_not_tracked():
    sent = []
    ok, *_ = venue([TimeoutError()], sent).open(pos(-1))
    assert not ok and [s["action"] for s in sent] == ["sell", "exit"] and sent[1]["cancel"] is True


def test_refused_entry_sends_nothing_else():
    sent = []
    ok, *_ = venue([(400, {"success": False, "message": "bad"})], sent).open(pos())
    assert not ok and len(sent) == 1


def test_exit_retries_and_already_flat_counts_as_closed():
    sent = []
    v = venue([(500, {}), (400, {"success": False, "message": "No open position to exit"})], sent)
    ok, *_ = v.close(pos(), 20010.0, "target")
    assert ok and len(sent) == 2
    ok, *_ = venue([TimeoutError(), TimeoutError(), TimeoutError()], []).close(pos(), 20010.0, "stop")
    assert not ok


def test_gates():
    cfg = BotConfig(name="b", legs=[BotLeg(label="L", strategy="x.py", symbol="NQ")])
    cfg.account.venue, cfg.account.preset_key = "traderspost", "lucid_50k"
    assert tp.start_problem(cfg, settings=settings()) is None
    assert "bans" in tp.start_problem(cfg, settings=settings("Alpha Futures"))
    assert "Set up" in tp.start_problem(cfg, settings=tp.TradersPostSettings())
    cfg.legs[0].kind = "gate27"
    assert "swing" in tp.start_problem(cfg, settings=settings())


def test_open_loss_near_the_floor_flattens_without_an_account_feed():
    from tests.bots.test_live_engine import _engine, _open
    eng, broker, v = _engine()
    lane, p = _open(eng, v)
    v.equity, v.modelled_equity = None, True
    lane.last_price = p.entry_price - 5_000.0
    eng._account_guard(pd.Timestamp("2026-12-02 16:00", tz="UTC"))
    assert eng.rt.status == "halted" and lane.pos is None
