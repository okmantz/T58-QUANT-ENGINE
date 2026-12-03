"""Tradovate price bars (md/getChart over the market-data WebSocket) and contract-month handling, against a scripted socket."""
from __future__ import annotations

import json

import pandas as pd
import pytest

from app.live_deploy.broker_tradovate import contract_root, is_contract_of, parse_contract, pick_front_month, roll_date
from app.live_deploy.tradovate_md import (TradovateMarketData, TradovateMDError, bars_to_frame, build_request, chart_params, drop_incomplete,
                                           parse_frame)


class FakeSocket:
    def __init__(self, script):
        self.script, self.sent, self.closed = list(script), [], False
    def send(self, text): self.sent.append(text)
    def recv(self, timeout): return self.script.pop(0) if self.script else None
    def close(self): self.closed = True


def _bar(ts, o, h, l, c, up=5, down=5):
    return {"timestamp": ts, "open": o, "high": h, "low": l, "close": c, "upVolume": up, "downVolume": down}


def _a(*msgs): return "a" + json.dumps(list(msgs))


def _script(bars, *, status=200, with_eoh=True):
    out = ["o", _a({"i": 0, "s": 200})]
    out.append(_a({"i": 1, "s": status, "d": {"historicalId": 11, "realtimeId": 12} if status == 200 else "denied"}))
    if status == 200:
        out.append(_a({"e": "chart", "d": {"charts": [{"id": 11, "bars": bars, "eoh": with_eoh}]}}))
    return out


def test_frames_and_requests():
    assert parse_frame("o") == ("open", [])
    assert parse_frame("h") == ("heartbeat", [])
    kind, msgs = parse_frame('a[{"i":1,"s":200}]')
    assert kind == "messages" and msgs[0]["i"] == 1
    assert build_request("md/getChart", 1, {"a": 1}) == 'md/getChart\n1\n\n{"a":1}'
    assert build_request("authorize", 0, "TOKEN") == "authorize\n0\n\nTOKEN"
    assert chart_params(1)["elementSize"] == 1


def test_get_bars_authorizes_requests_history_and_returns_a_clean_frame():
    bars = [_bar("2026-12-02T15:01:00.000Z", 2, 3, 1, 2.5), _bar("2026-12-02T15:00:00.000Z", 1, 2, 0.5, 1.5), _bar("2026-12-02T15:00:00.000Z", 1, 2, 0.5, 1.6)]
    sock = FakeSocket(_script(bars))
    md = TradovateMarketData(lambda: "TOK", transport_factory=lambda url: sock)
    df = md.get_bars("MNQZ6", 1, 100)
    assert sock.sent[0].startswith("authorize\n0\n\nTOK") and sock.sent[1].startswith("md/getChart\n1\n\n")
    assert json.loads(sock.sent[1].split("\n\n", 1)[1])["symbol"] == "MNQZ6"
    assert list(df["close"]) == [1.6, 2.5] and df["timestamp"].is_monotonic_increasing    # sorted, de-duplicated (last wins)
    assert df["volume"].iloc[0] == 10 and sock.closed


def test_a_refused_request_and_a_missing_token_raise_clear_errors():
    with pytest.raises(TradovateMDError):
        TradovateMarketData(lambda: "TOK", transport_factory=lambda u: FakeSocket(_script([], status=403))).get_bars("MNQZ6", 1, 10)
    with pytest.raises(TradovateMDError, match="not logged in"):
        TradovateMarketData(lambda: None, transport_factory=lambda u: FakeSocket([])).get_bars("MNQZ6", 1, 10)


def test_a_timeout_without_any_bars_says_to_check_the_subscription():
    now = [0.0]

    class Quiet(FakeSocket):
        def recv(self, timeout):
            if self.script:
                return self.script.pop(0)
            now[0] += 10.0                                   # silence: time passes
            return None
    sock = Quiet(["o", _a({"i": 0, "s": 200}), _a({"i": 1, "s": 200, "d": {"historicalId": 11}})])
    md = TradovateMarketData(lambda: "TOK", transport_factory=lambda u: sock, clock=lambda: now[0], request_timeout=20)
    with pytest.raises(TradovateMDError, match="subscription"):
        md.get_bars("MNQZ6", 1, 10)
    assert sock.closed


def test_the_bar_still_forming_is_dropped():
    df = bars_to_frame([_bar("2026-12-02T15:00:00.000Z", 1, 2, 0, 1), _bar("2026-12-02T15:01:00.000Z", 1, 2, 0, 1)])
    done = drop_incomplete(df, 1, now=pd.Timestamp("2026-12-02 15:01:30", tz="UTC"))
    assert len(done) == 1 and done["timestamp"].iloc[0] == pd.Timestamp("2026-12-02 15:00:00", tz="UTC")


def test_malformed_bars_are_dropped_not_guessed():
    df = bars_to_frame([{"timestamp": "2026-12-02T15:00:00Z", "open": 1}, _bar("2026-12-02T15:01:00Z", 1, 2, 0, 1)])
    assert len(df) == 1


def test_contract_names():
    assert parse_contract("MNQZ6") == ("MNQ", "Z", 6) and parse_contract("MNQ") is None
    assert is_contract_of("MNQZ6", "MNQ") and not is_contract_of("NQZ6", "MNQ") and is_contract_of("MNQ", "MNQ")
    assert contract_root("ESH7") == "ES"


def test_front_month_rolls_before_expiry():
    names = ["MNQH6", "MNQM6", "MNQU6", "MNQZ6", "MNQH7", "NQZ6"]
    assert pick_front_month("MNQ", names, now=pd.Timestamp("2026-12-02")) == "MNQZ6"
    assert pick_front_month("MNQ", names, now=pd.Timestamp("2026-12-12")) == "MNQH7"           # past the Dec roll date, before expiry
    assert roll_date("MNQ", "Z", 2026) == pd.Timestamp("2026-12-10")
    assert pick_front_month("NQ", names, now=pd.Timestamp("2026-12-02")) == "NQZ6"
    assert pick_front_month("XYZ", names) is None


# ------------------------------------------------------------------------------------------------------------------------ orders (OSO bracket)
def _adapter(extra_routes=None):
    from app.live_deploy.broker_tradovate import TradovateBrokerAdapter
    from tests.backtest.test_broker_rest_adapters import _Session
    a = TradovateBrokerAdapter("user", "pw", "app", "sec", "1", "s", symbol_overrides={"MNQ": "MNQZ6"})
    a.access_token, a.account_id = "T", 5
    routes = {
        ("POST", "/order/placeoso"): {"orderId": 900, "oso1Id": 901, "oso2Id": 902},
        ("POST", "/order/placeorder"): {"orderId": 900},
        ("GET", "/fill/ldeps"): [{"qty": 3, "price": 20_000.25}],
        ("GET", "/position/list"): [{"id": 33, "accountId": 5, "contractId": 8, "netPos": 3, "netPrice": 20_000.25}],
        ("GET", "/contract/item"): {"name": "MNQZ6"},
        ("GET", "/contract/find"): {"id": 8, "name": "MNQZ6", "contractMaturityId": 1},
    }
    routes.update(extra_routes or {})
    a._session = _Session(routes)
    return a


def test_an_entry_goes_out_as_an_oso_bracket_with_the_stop_on_the_exit_side():
    a = _adapter()
    a._tick_cache = {"MNQZ6": 0.25} if hasattr(a, "_tick_cache") else None
    res = a.place_market_order("MNQ", 1, 3, sl_price=19_980.1, tp_price=20_040.0)
    assert res.ok, res.message
    method, path, body, *_ = next(c for c in a._session.calls if c[1] == "/order/placeoso")
    assert body["symbol"] == "MNQZ6" and body["action"] == "Buy" and body["orderQty"] == 3 and body["orderType"] == "Market"
    assert body["bracket1"]["action"] == "Sell" and body["bracket1"]["orderType"] == "Stop"
    assert body["bracket2"]["action"] == "Sell" and body["bracket2"]["orderType"] == "Limit" and body["bracket2"]["price"] == 20_040.0
    assert (body["bracket1"]["stopPrice"] / 0.25) == pytest.approx(round(body["bracket1"]["stopPrice"] / 0.25))      # on a tick
    assert res.ticket == "33" and res.stop_order_id == "901" and res.target_order_id == "902" and res.filled == 3


def test_a_short_entry_brackets_with_buys():
    a = _adapter({("GET", "/position/list"): [{"id": 34, "accountId": 5, "contractId": 8, "netPos": -3, "netPrice": 20_000.0}]})
    res = a.place_market_order("MNQ", -1, 3, sl_price=20_020.0, tp_price=19_960.0)
    assert res.ok, res.message
    body = next(c for c in a._session.calls if c[1] == "/order/placeoso")[2]
    assert body["action"] == "Sell" and body["bracket1"]["action"] == "Buy"


def test_an_order_below_one_contract_is_refused_before_anything_is_sent():
    a = _adapter()
    res = a.place_market_order("MNQ", 1, 0.5, sl_price=1.0, tp_price=2.0)
    assert not res.ok and not [c for c in a._session.calls if c[1].startswith("/order/place")]


# ------------------------------------------------------------------------------------- market-data login (re-audit 2026-12-03, item 2)
def test_the_market_data_socket_is_authorized_with_the_md_token_first():
    sock = FakeSocket(_script([_bar("2026-12-02T15:00:00.000Z", 1, 2, 0.5, 1.5)]))
    md = TradovateMarketData(lambda: ["MDTOK", "TRADETOK"], transport_factory=lambda url: sock)
    md.get_bars("MNQZ6", 1, 10)
    assert sock.sent[0] == "authorize\n0\n\nMDTOK" and md.authorized_with == 0


def test_a_refused_md_token_falls_back_to_the_trading_token_and_remembers_it():
    socks = [FakeSocket(["o", _a({"i": 0, "s": 401, "d": "Access is denied"})]),
             FakeSocket(_script([_bar("2026-12-02T15:00:00.000Z", 1, 2, 0.5, 1.5)])),
             FakeSocket(_script([_bar("2026-12-02T15:01:00.000Z", 1, 2, 0.5, 1.5)]))]
    made = []
    def factory(url):
        made.append(socks[len(made)])
        return made[-1]
    md = TradovateMarketData(lambda: ["MDTOK", "TRADETOK"], transport_factory=factory)
    df = md.get_bars("MNQZ6", 1, 10)
    assert len(df) == 1 and made[0].closed and made[1].sent[0] == "authorize\n0\n\nTRADETOK"
    md.get_bars("MNQZ6", 1, 10)                                 # the accepted token goes first next time: no wasted socket
    assert made[2].sent[0] == "authorize\n0\n\nTRADETOK" and len(made) == 3


def test_every_token_refused_raises_one_clear_error():
    md = TradovateMarketData(lambda: ["A", "B"], transport_factory=lambda u: FakeSocket(["o", _a({"i": 0, "s": 401, "d": "denied"})]))
    with pytest.raises(TradovateMDError, match="every token"):
        md.get_bars("MNQZ6", 1, 10)


def test_login_and_renewal_keep_the_md_token_and_the_feed_uses_it():
    from app.live_deploy.broker_tradovate import TradovateBrokerAdapter
    from tests.backtest.test_broker_rest_adapters import _Session
    a = TradovateBrokerAdapter("user", "pw", "app", "sec", "1", "s", account_id=5)
    a.account_name = "LT-1"
    a._session = _Session({("POST", "/auth/accesstokenrequest"): {"accessToken": "T1", "mdAccessToken": "MD1"},
                           ("POST", "/cashBalance/getcashbalancesnapshot"): {"totalCashValue": 50_000.0, "netLiq": 50_000.0},
                           ("GET", "/auth/renewaccesstoken"): {"accessToken": "T2", "mdAccessToken": "MD2"}})
    assert a.connect().ok and a.access_token == "T1" and a.md_access_token == "MD1"
    assert a._md_tokens() == ["MD1", "T1"]
    assert a._renew_token() and a.md_access_token == "MD2" and a._md_tokens() == ["MD2", "T2"]


def test_gold_trades_the_next_active_month_not_the_thin_serial_month():
    names = ["MGCZ6", "MGCF7", "MGCG7", "MGCH7", "MGCJ7"]
    assert pick_front_month("MGC", names, now=pd.Timestamp("2026-12-03")) == "MGCG7"     # Z6 has rolled; F7 is listed but thin
    assert pick_front_month("MGC", names, now=pd.Timestamp("2026-11-10")) == "MGCZ6"
    assert pick_front_month("MNQ", ["MNQZ6", "MNQH7"], now=pd.Timestamp("2026-12-03")) == "MNQZ6"
