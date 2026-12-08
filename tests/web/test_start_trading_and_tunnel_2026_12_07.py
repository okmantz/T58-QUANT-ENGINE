"""Start Trading / Live pages, the tunnel address parser, Tailscale Funnel, the webhook-only listener and restart behaviour."""
from __future__ import annotations

import json
import stat
import sys
import time
import urllib.error
import urllib.request

import pytest

from app.bots import store
from app.data import health
from app.web import server as server_module
from app.web.server import app
from app.webhook_relay import config as relay_config
from app.webhook_relay import gate, resume, tunnel


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(relay_config, "_dir", lambda: tmp_path)
    monkeypatch.setattr(tunnel, "find_tailscale", lambda: None)
    monkeypatch.delenv("T58_PUBLIC_URL", raising=False)
    server_module._license_ok_cached = True
    yield
    tunnel.stop()
    gate.stop_gate()
    server_module._license_ok_cached = None


@pytest.fixture
def client():
    app.config["TESTING"] = True
    return app.test_client()


def _wait(want, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end and tunnel.status()["state"] != want:
        time.sleep(0.05)
    return tunnel.status()


# ------------------------------------------------------------------ the address in the tunnel's output
@pytest.mark.parametrize("provider,line", [
    ("ssh", "To set up and manage custom domains go to https://admin.localhost.run/"),
    ("ssh", "More details at https://localhost.run/docs/ and https://docs.localhost.run"),
    ("cloudflared", 'ERR failed to request quick Tunnel: Post "https://api.trycloudflare.com/tunnel": timeout'),
    ("cloudflared", "see https://abc.lhr.life"),
])
def test_service_web_pages_are_not_taken_for_the_tunnel_address(provider, line):
    assert tunnel.parse_public_url(line, provider) == ""


def test_real_tunnel_addresses_are_read():
    assert tunnel.parse_public_url("ab12.lhr.life tunneled with tls termination, https://ab12.lhr.life", "ssh") == "https://ab12.lhr.life"
    assert tunnel.parse_public_url("INF |  https://quiet-river.trycloudflare.com  |", "cloudflared") == "https://quiet-river.trycloudflare.com"


# ------------------------------------------------------------------ Tailscale Funnel (a fake `tailscale` command)
def _fake_tailscale(tmp_path, backend="Running", funnel_exit=0):
    calls = tmp_path / "calls.txt"
    script = tmp_path / "fake.py"
    script.write_text(
        "import sys, json\n"
        f"open({str(calls)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
        "if sys.argv[1] == 'status':\n"
        f"    print(json.dumps({{'BackendState': {backend!r}, 'Self': {{'DNSName': 'desk.tail1234.ts.net.'}}}}))\n"
        "elif 'off' not in sys.argv:\n"
        "    print('Funnel is not enabled. Visit https://login.tailscale.com/f/funnel?node=abc', flush=True)\n"
        f"    sys.exit({funnel_exit})\n", encoding="utf-8")
    launcher = tmp_path / "tailscale"
    launcher.write_text(f'#!/bin/sh\nexec {sys.executable} {script} "$@"\n', encoding="utf-8")
    launcher.chmod(launcher.stat().st_mode | stat.S_IEXEC)
    return str(launcher), calls


@pytest.mark.skipif(sys.platform == "win32", reason="uses a shell script as the fake command")
def test_tailscale_funnel_gives_a_permanent_address_and_stop_turns_it_off(monkeypatch, tmp_path):
    fake, calls = _fake_tailscale(tmp_path)
    monkeypatch.setattr(tunnel, "find_tailscale", lambda: fake)
    assert tunnel.pick_provider() == "tailscale"
    tunnel.start(5058, relay_config.set_public_url, provider="tailscale")
    st = _wait("running")
    assert st["state"] == "running" and st["url"] == "https://desk.tail1234.ts.net" and st["permanent"]
    assert relay_config.get_public_url() == "https://desk.tail1234.ts.net"
    assert "funnel --bg --https=443 http://127.0.0.1:5058" in calls.read_text()
    assert tunnel.stop()["state"] == "stopped"
    assert "funnel --https=443 off" in calls.read_text()


@pytest.mark.skipif(sys.platform == "win32", reason="uses a shell script as the fake command")
def test_tailscale_signed_out_says_what_to_do(monkeypatch, tmp_path):
    fake, _ = _fake_tailscale(tmp_path, backend="NeedsLogin")
    monkeypatch.setattr(tunnel, "find_tailscale", lambda: fake)
    with pytest.raises(tunnel.TunnelError, match="sign in"):
        tunnel.start(5058, relay_config.set_public_url, provider="tailscale")


def test_tailscale_button_without_tailscale_explains_the_download(client):
    body = client.post("/webhook-relay/tunnel/start", data={"provider": "tailscale"}).get_json()
    assert body["ok"] is False and "tailscale.com/download" in body["error"] and body["tailscale_available"] is False


def test_all_three_tunnel_choices_are_buttons(client):
    page = client.get("/webhook-relay").get_data(as_text=True)
    for provider in ("tailscale", "cloudflared", "ssh"):
        assert f'<button type="button" class="tn-pick" data-provider="{provider}">' in page


# ------------------------------------------------------------------ what the internet can reach
def test_public_listener_serves_webhooks_only():
    port = gate.ensure_gate(app, preferred=5391)
    base = f"http://127.0.0.1:{port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    from app.bots import price_push

    with opener.open(f"{base}/webhook/tradingview/{price_push.token()}/ping", timeout=10) as r:
        assert json.loads(r.read())["ok"]
    for path in ("/", "/dashboard", "/trade/api/setup", "/live/api"):
        with pytest.raises(urllib.error.HTTPError) as err:
            opener.open(base + path, timeout=10)
        assert err.value.code == 403, path


def test_a_localhost_environment_value_does_not_hide_the_saved_address(monkeypatch):
    relay_config.set_public_url("https://abc.lhr.life")
    monkeypatch.setenv("T58_PUBLIC_URL", "http://localhost:5000")
    assert relay_config.get_public_url() == "https://abc.lhr.life"


def test_restart_forgets_a_dead_quick_tunnel_address(monkeypatch):
    relay_config.set_public_url("https://old.trycloudflare.com")
    relay_config.set_tunnel_provider("cloudflared")
    monkeypatch.setattr(tunnel, "start", lambda *a, **k: {})
    monkeypatch.setattr(gate, "ensure_gate", lambda app_, preferred=5058: 5058)
    assert "restarted" in resume.resume(app, 5000)
    assert relay_config.get_public_url() == ""


# ------------------------------------------------------------------ one page to start, one to watch
def test_start_trading_page_and_its_data(client):
    page = client.get("/trade").get_data(as_text=True)
    for text in ("Where will you trade?", "Which bot?", 'data-where="practice"', 'data-where="signal"', 'data-where="broker"'):
        assert text in page
    setup = client.get("/trade/api/setup").get_json()
    assert setup["ok"] and {b["id"] for b in setup["bots"]} >= {"bot-pass", "bot-payout"}
    assert setup["rule_sets"][0]["firm"] == "Alpha Futures" and setup["enable_phrase"]


def test_live_page_answers_unchanged_with_304(client):
    assert client.get("/live").status_code == 200
    first = client.get("/live/api")
    assert first.get_json()["ok"] and first.headers["ETag"]
    assert client.get("/live/api", headers={"If-None-Match": first.headers["ETag"]}).status_code == 304


def test_practice_uses_the_bots_own_sandbox(client):
    r = client.post("/trading-bots/api/bot/bot-pass/settings", json={"account": {"venue": "paper", "size": 50000, "preset_key": "lucid_50k"}})
    assert r.get_json()["ok"]
    account = store.get_bot("bot-pass")["config"]["account"]
    assert account["venue"] == "paper" and account["account_id"] == "sandbox-bot-pass"


def test_sidebar_has_the_two_new_pages(client):
    html = client.get("/dashboard").get_data(as_text=True)
    assert 'href="/trade"' in html and 'href="/live"' in html


# ------------------------------------------------------------------ Data Center does not hold the page for a first scan
def test_unchecked_files_are_listed_as_pending_not_broken(monkeypatch, tmp_path):
    csv = tmp_path / "x.csv"
    csv.write_text("timestamp,open,high,low,close,volume\n2026-01-02 10:00,1,1,1,1,1\n", encoding="utf-8")

    class _Stored:
        name, path, size_bytes = "x.csv", csv, csv.stat().st_size

    monkeypatch.setattr(health, "list_stored_datasets", lambda: [_Stored()])
    monkeypatch.setattr(health, "_health_cache_path", lambda: tmp_path / "cache.json")
    monkeypatch.setattr(health, "_scan_in_background", lambda: None)
    report = health.compute_data_center(budget_seconds=0.0)
    assert report["pending"] == 1 and report["total_unhealthy"] == 0
    assert health.compute_data_center()["pending"] == 0
