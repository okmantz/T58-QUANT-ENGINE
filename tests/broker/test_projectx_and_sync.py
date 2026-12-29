"""TopstepX/ProjectX read-only connector, the all-accounts sync and the one-login account import, against a fake server."""
from __future__ import annotations

import pandas as pd
import pytest

from app.live_deploy import account_sync, broker_projectx, connect_flow, live_settings, prop_firms
from app.live_deploy.broker_base import ConnectionResult, OpenPosition
from app.live_deploy.broker_registry import SUPPORTED_PLATFORMS, adapter_class_for, build_adapter
from app.live_deploy.live_settings import LiveAccount


class _Resp:
    def __init__(self, data, status=200):
        self._data, self.status_code = data, status

    def json(self):
        return self._data


class FakeProjectX:
    def __init__(self, key="good"):
        self.headers: dict = {}
        self.key = key
        self.calls: list = []
        self.expire_once = False
        self.down = False

    def post(self, url, json=None, timeout=None):
        path = url.split("topstepx.com")[1]
        self.calls.append((path, json))
        if path == "/api/Auth/loginKey":
            ok = json["apiKey"] == self.key
            return _Resp({"token": "T" if ok else None, "success": ok, "errorCode": 0 if ok else 3, "errorMessage": None})
        if self.down:
            return _Resp({}, 500)
        if self.expire_once:
            self.expire_once = False
            return _Resp({}, 401)
        ok = {"success": True, "errorCode": 0, "errorMessage": None}
        if path == "/api/Account/search":
            return _Resp({**ok, "accounts": [{"id": 1, "name": "50KTC-1", "balance": 50000, "canTrade": True},
                                             {"id": 2, "name": "50KTC-2", "balance": 49000, "canTrade": True}]})
        if path == "/api/Contract/search":
            return _Resp({**ok, "contracts": [{"id": "CON.F.US.MNQ.H27", "name": "MNQH7", "tickSize": 0.25, "activeContract": True}]})
        if path == "/api/Position/searchOpen":
            return _Resp({**ok, "positions": [{"id": 9, "contractId": "CON.F.US.MNQ.H27", "type": 2, "size": 3, "averagePrice": 21000.5,
                                               "creationTimestamp": "2026-12-29T14:30:00+00:00"}]})
        if path == "/api/Order/searchOpen":
            return _Resp({**ok, "orders": [{"id": 5, "contractId": "CON.F.US.MNQ.H27", "type": 4, "side": 0, "size": 3, "stopPrice": 21050}]})
        if path == "/api/History/retrieveBars":
            bars = [{"t": f"2026-12-29T14:{m:02d}:00+00:00", "o": 1, "h": 2, "l": 0.5, "c": 1.5, "v": 10} for m in (31, 30, 29)]
            return _Resp({**ok, "bars": bars})
        raise AssertionError(path)


def _adapter(monkeypatch, fake, **kw):
    monkeypatch.setattr(broker_projectx.requests, "Session", lambda: fake)
    return broker_projectx.ProjectXBrokerAdapter("me", "good", **kw)


def test_login_accounts_positions_orders_and_bars(monkeypatch):
    fake = FakeProjectX()
    a = _adapter(monkeypatch, fake, account_id="50KTC-2")
    res = a.connect()
    assert res.ok and res.balance == 49000 and res.account_login == "2"
    (pos,) = a.get_open_positions_strict("MNQ")
    assert (pos.symbol, pos.direction, pos.volume) == ("MNQH7", -1, 3)
    assert a.get_open_positions("NQ") == []                       # MNQ is not a month of NQ
    (order,) = a.get_pending_orders()
    assert order.order_type == "stop" and order.direction == 1 and order.stop_price == 21050
    bars = a.fetch_completed_bars("MNQ", 1, 3)
    assert list(bars["timestamp"]) == sorted(bars["timestamp"]) and len(bars) == 3


def test_wrong_key_unknown_account_and_expired_token(monkeypatch):
    fake = FakeProjectX(key="other")
    res = _adapter(monkeypatch, fake).connect()
    assert not res.ok and "API key is wrong" in res.message
    fake = FakeProjectX()
    assert "50KTC-1" in _adapter(monkeypatch, fake, account_id="nope").connect().message
    a = _adapter(monkeypatch, fake)
    assert a.connect().ok
    fake.expire_once = True
    assert a.account_summary()["balance"] == 50000


def test_failed_read_raises_and_never_looks_flat(monkeypatch):
    fake = FakeProjectX()
    a = _adapter(monkeypatch, fake)
    a.connect()
    fake.down = True
    with pytest.raises(RuntimeError):
        a.get_open_positions_strict()
    assert a.account_summary() is None


def test_read_only_adapter_sends_no_orders_and_blocks_deploy(monkeypatch):
    fake = FakeProjectX()
    a = _adapter(monkeypatch, fake)
    a.connect()
    before = len(fake.calls)
    assert not a.place_market_order("MNQ", 1, 1).ok
    assert not a.place_limit_order("MNQ", 1, 1, 10).ok
    assert not a.close_position("9").ok
    assert a.to_broker_qty(5, 2, None) == 0.0
    assert len(fake.calls) == before                              # nothing left the machine
    acct = LiveAccount(id="x", nickname="t", firm_name="Topstep", platform="ProjectX", login="me", server="",
                       extra_credentials={"api_key": "good"})
    check = connect_flow.preflight_checklist(acct)
    assert not check["can_deploy"]


def test_registry_settings_and_firm_catalog_agree():
    assert "ProjectX" in SUPPORTED_PLATFORMS and adapter_class_for("TopStepX / ProjectX").__name__ == "ProjectXBrokerAdapter"
    assert live_settings.normalize_platform("TopStepX / ProjectX") == "ProjectX"
    assert "api_key" in live_settings._SECRET_EXTRA_KEYS
    topstep = next(f for f in connect_flow.firms_catalog() if f["name"] == "Topstep")
    assert "ProjectX" in topstep["connectable_platforms"]
    assert prop_firms.find("Alpha Futures").connectable_today is False
    acct = connect_flow.account_from_values(platform="ProjectX", firm_name="Topstep", nickname="", values={"login": "me", "api_key": "k"})
    assert isinstance(build_adapter(acct), broker_projectx.ProjectXBrokerAdapter)
    assert "api_key" not in connect_flow.public_values(acct)


class FakeAdapter:
    built = 0

    def __init__(self, account):
        FakeAdapter.built += 1
        self.account, self.fail = account, False

    def connect(self):
        return ConnectionResult(ok=self.account.password != "bad", message="Connected." if self.account.password != "bad" else "rejected")

    def disconnect(self):
        pass

    def account_summary(self):
        return {"balance": 100.0, "equity": 110.0, "currency": "USD"}

    def get_open_positions_strict(self, symbol=None):
        return [OpenPosition("1", "MNQH7", 1, 2, 10.0, 9.0, 0.0, pd.Timestamp("2026-12-29", tz="UTC"), 10.0)]

    def get_pending_orders(self, symbol=None):
        return []


def _acct(i, platform="Tradovate", password="ok"):
    return LiveAccount(id=str(i), nickname=f"a{i}", firm_name="", platform=platform, login="u", server="s", password=password)


def test_sync_reads_every_account_reuses_logins_and_reports_failures():
    FakeAdapter.built = 0
    sync = account_sync.AccountSync(FakeAdapter)
    accounts = [_acct(1), _acct(2, password="bad")]
    rows = sync.sync_all(accounts, force=True)
    assert [r["ok"] for r in rows] == [True, False] and rows[0]["open_pnl"] == 10.0 and rows[0]["positions"][0]["side"] == "long"
    sync.sync_all(accounts[:1], force=True)
    assert FakeAdapter.built == 2                                  # account 1 did not sign in a second time


def test_sync_leaves_a_busy_mt5_terminal_alone():
    FakeAdapter.built = 0
    (row,) = account_sync.AccountSync(FakeAdapter).sync_all([_acct(3, "MT4/MT5")], terminal_busy=True)
    assert not row["ok"] and FakeAdapter.built == 0


class FakeMulti(FakeAdapter):
    def list_accounts(self):
        return [{"id": "11", "name": "PA-1"}, {"id": "12", "name": "PA-2"}, {"id": "13", "name": "PA-3"}]


def test_import_saves_each_account_of_a_login_once(monkeypatch):
    monkeypatch.setattr(connect_flow, "build_adapter", FakeMulti)
    store = [_acct(1)]
    saved: list = []

    def save(a):
        saved.append(a)
        if a.id is None:
            a.id = f"n{len(saved)}"
            store.append(a)
        else:
            store[0] = a

    res = connect_flow.import_discovered(store[0], store, save)
    assert res["ok"] and res["added"] == 2
    assert sorted(a.extra_credentials["account_id"] for a in store) == ["11", "12", "13"]
    assert connect_flow.import_discovered(store[0], store, save)["added"] == 0


def test_live_session_refuses_a_view_only_connection():
    from app.live_deploy.execution_engine import LiveExecutionSession

    class _S:
        running = False

    class _Fake:
        status = _S()
        broker = broker_projectx.ProjectXBrokerAdapter("me", "k")
        logged: list = []

        def _log(self, level, msg):
            self.logged.append(msg)

    ok, why = LiveExecutionSession.start(_Fake())
    assert not ok and "viewing only" in why
