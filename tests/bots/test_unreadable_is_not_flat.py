"""A broker that cannot be read (outage, expired login) must never look like a flat account (2026-12-07)."""
from __future__ import annotations

import pytest

from app.live_deploy.broker_base import open_positions_strict
from app.live_deploy.broker_ctrader import CTraderBrokerAdapter
from app.live_deploy.broker_dxtrade import DXtradeBrokerAdapter
from app.live_deploy.broker_tradelocker import TradeLockerBrokerAdapter


class _Resp:
    def __init__(self, status, body, headers=None):
        self.status_code, self._body, self.headers, self.text = status, body, headers or {}, "x"

    def json(self):
        return self._body


class _DXSession:
    """Answers 401 until a login happens, like an expired session token."""

    def __init__(self, login_ok=True):
        self.headers, self.logins, self.login_ok = {}, 0, login_ok

    def post(self, url, **kw):
        if url.endswith("/login"):
            self.logins += 1
            return _Resp(200, {"sessionToken": "t2"} if self.login_ok else {})
        return _Resp(200, {"orderId": 1})

    def get(self, url, **kw):
        if self.headers.get("Authorization") != "DXAPI t2":
            return _Resp(401, {"error": "expired"})
        return _Resp(200, {"positions": []})


def _dx(login_ok=True):
    a = DXtradeBrokerAdapter("https://x", "u", "p", account_id="1")
    a.token, a._session = "old", _DXSession(login_ok)
    return a


def test_dxtrade_logs_in_again_when_the_session_expired():
    a = _dx()
    assert a.get_open_positions_strict() == [] and a._session.logins == 1


def test_dxtrade_unreadable_raises_in_the_strict_read_only():
    a = _dx(login_ok=False)
    with pytest.raises(RuntimeError):
        a.get_open_positions_strict()
    assert a.get_open_positions() == []                       # the display read keeps its old behaviour


def test_tradelocker_unreadable_raises(monkeypatch):
    a = TradeLockerBrokerAdapter.__new__(TradeLockerBrokerAdapter)
    a.account_id = "1"

    def boom(*_a, **_k):
        raise RuntimeError("HTTP 503")

    monkeypatch.setattr(a, "_req", boom, raising=False)
    with pytest.raises(RuntimeError):
        open_positions_strict(a, "MNQ")


def test_ctrader_unreadable_raises(monkeypatch):
    a = CTraderBrokerAdapter.__new__(CTraderBrokerAdapter)

    def boom():
        raise RuntimeError("timeout")

    monkeypatch.setattr(a, "_reconcile", boom, raising=False)
    with pytest.raises(RuntimeError):
        a.get_open_positions_strict()


def test_close_all_does_not_report_success_when_positions_cannot_be_read():
    with pytest.raises(RuntimeError):
        _dx(login_ok=False).close_all("MNQ")
