"""The Kalshi Trading Bot and the T58 Trade Engine, served from inside the Quant Engine (app/web/embedded_apps.py).

What must hold: every page of both apps is reachable and complete, nothing private leaks, the Kalshi host API behaves like the Node
program it replaces (relay rules, account sync, live lease, phone mirror), and the Android download is reachable from inside the web app.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

from app.web import embedded_apps as ea
from app.web.server import app

ROOT = Path(__file__).resolve().parents[2]
KALSHI = ROOT / "integrations" / "kalshi_bot"
TRADE = ROOT / "integrations" / "trade_engine"
DESKTOP = {"X-KQE-Desktop": "1"}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("T58_EMBEDDED_STATE_DIR", str(tmp_path / "state"))
    ea.reset_live_state()
    ea._store = None
    return app.test_client()


# ------------------------------------------------------------------------------------------------------------------ pages and files
def test_wrapper_pages_render_inside_the_quant_chrome(client):
    for url, text, frame in (("/kalshi-bot", b"Kalshi Trading Bot", b'src="/kalshi-bot/app/"'),
                             ("/trade-engine", b"T58 Trade Engine", b'src="/trade-engine/app/"')):
        r = client.get(url)
        assert r.status_code == 200
        assert text in r.data and frame in r.data
        assert b"t58-nav-group" in r.data            # the quant sidebar is there
    side = client.get("/dashboard").data
    assert b'href="/kalshi-bot"' in side and b'href="/trade-engine"' in side


def test_every_runtime_file_of_both_apps_is_served(client):
    n = 0
    for key, base, allow in (("kalshi", KALSHI, ea.KALSHI_ALLOW), ("trade", TRADE, ea.TRADE_ALLOW)):
        mount = "/kalshi-bot/app/" if key == "kalshi" else "/trade-engine/app/"
        files = [base / f for f in allow["files"]]
        for d in allow["dirs"]:
            files += [p for p in (base / d).rglob("*") if p.is_file()]
        assert len(files) > 20
        for p in files:
            rel = p.relative_to(base).as_posix()
            r = client.get(mount + rel)
            assert r.status_code == 200, rel
            if rel != "index.html":
                assert r.data == p.read_bytes(), rel
            n += 1
    assert n > 100


def test_mime_types(client):
    assert client.get("/kalshi-bot/app/manifest.webmanifest").mimetype == "application/manifest+json"
    assert client.get("/kalshi-bot/app/js/app.js").mimetype == "text/javascript"
    assert client.get("/kalshi-bot/app/css/style.css").mimetype == "text/css"
    assert client.get("/trade-engine/app/resources/DTR-Student-Handbook.pdf").mimetype == "application/pdf"
    assert client.get("/trade-engine/app/tradingview/t58_smc_suite.pine").status_code == 200


@pytest.mark.parametrize("url", [
    "/kalshi-bot/app/tests/all.mjs", "/kalshi-bot/app/desktop/server.mjs", "/kalshi-bot/app/worker/account-sync.js",
    "/kalshi-bot/app/app/kqe-release.keystore", "/kalshi-bot/app/package.json", "/kalshi-bot/app/.env.example",
    "/kalshi-bot/app/.github/workflows/ci.yml", "/kalshi-bot/app/js/../package.json", "/kalshi-bot/app/js/%2e%2e/package.json",
    "/kalshi-bot/app/%2e%2e/%2e%2e/README.md", "/kalshi-bot/app/css/", "/kalshi-bot/app/js",
    "/trade-engine/app/android/build.gradle", "/trade-engine/app/tests/engine.test.js", "/trade-engine/app/tools/x",
    "/trade-engine/app/email/Code.gs", "/trade-engine/app/js/..%2f..%2fREADME.md", "/trade-engine/app/..%5cREADME.md",
    "/trade-engine/app/engine.html",
])
def test_nothing_private_or_outside_the_allow_list_is_served(client, url):
    assert client.get(url).status_code in (301, 308, 404)


def test_resolve_rejects_traversal_and_dotfiles():
    for rel in ("../README.md", "js/../../README.md", ".git/config", "js/.hidden", "js//app.js", "js\\app.js", "tests/all.mjs", "css", "x\x00"):
        assert ea._resolve("kalshi", rel) is None, rel
    assert ea._resolve("kalshi", "js/app.js") is not None
    assert ea._resolve("kalshi", "") is not None            # the app's index
    assert ea._resolve("trade", "knowledge/knowledge.js") is not None


def test_embedded_pages_are_not_touched_by_the_quant_html_hooks(client):
    for url in ("/kalshi-bot/app/", "/trade-engine/app/"):
        body = client.get(url).get_data(as_text=True)
        assert "t58-poll.js" not in body and "t58-prefs-sync" not in body and "?v=" not in body, url


def test_kalshi_index_gets_the_desktop_host_config(client):
    body = client.get("/kalshi-bot/app/", base_url="http://localhost:5000").get_data(as_text=True)
    m = re.search(r"window\.KQE_DESKTOP=(\{.*?\});</script>", body)
    assert m
    cfg = json.loads(m.group(1))
    assert cfg["relay"] == "kalshi" and cfg["sync"] == "sync" and cfg["api"] == "desktop/api" and cfg["local"] is True
    assert body.index("KQE_DESKTOP") < body.index("<script", body.index("KQE_DESKTOP") + 20)   # defined before the app's modules run
    # every other byte of the page is the original
    original = (KALSHI / "index.html").read_text("utf8")
    assert body.replace(m.group(0), "").replace("\n  <script", "<script", 1) == original or original.split("<script", 1)[1] in body


def test_kalshi_service_worker_still_skips_the_live_calls():
    """The bot's own service worker never caches paths with /kalshi/, /sync/ or /desktop/ -- our mount must keep that true for the
    live calls and false for the pages."""
    sw = (KALSHI / "sw.js").read_text("utf8")
    m = re.search(r"(/\\/\(kalshi\|sync\|desktop\)\\//)", sw)
    assert m, "the bot's service worker no longer has the live-call bypass this integration relies on"
    rx = re.compile(r"/(kalshi|sync|desktop)/")
    for live in ("/kalshi-bot/app/kalshi/trade-api/v2/portfolio/balance", "/kalshi-bot/app/sync/v1/account", "/kalshi-bot/app/desktop/api/lease"):
        assert rx.search(live), live
    for page in ("/kalshi-bot/app/", "/kalshi-bot/app/js/app.js", "/kalshi-bot/app/css/style.css", "/kalshi-bot/app/index.html"):
        assert not rx.search(page), page


def test_quant_service_worker_leaves_the_apps_caches_alone():
    sw = (ROOT / "app" / "web" / "static" / "sw.js").read_text("utf8")
    assert 'k.startsWith("t58-quant-engine-shell-")' in sw
    assert '"/kalshi-bot/app"' in sw and '"/trade-engine/"' in sw


# -------------------------------------------------------------------------------------------------------------- Kalshi relay
def test_relay_target_rules_match_the_worker():
    worker = (KALSHI / "worker" / "cors-proxy.js").read_text("utf8")
    assert f"'{ea.KALSHI_PROD}'" in worker and f"'{ea.KALSHI_DEMO}'" in worker
    assert all(f"'{h}'" in worker for h in ea.KALSHI_FORWARD)
    assert ea.relay_target("/trade-api/v2/markets") == "https://external-api.kalshi.com/trade-api/v2/markets"
    assert ea.relay_target("/demo/trade-api/v2/portfolio/balance") == "https://external-api.demo.kalshi.co/trade-api/v2/portfolio/balance"
    for bad in ("/", "/health", "/trade-api/v1/x", "/demo/other", "/trade-api/v2/../../x", "/evil/trade-api/v2/x", "//evil.com/trade-api/v2/x"):
        assert ea.relay_target(bad) is None, bad


def test_relay_forwards_only_signed_headers_and_streams_back(client, monkeypatch):
    seen = {}

    class Up:
        status_code = 200
        content = b'{"balance": 1}'
        headers = {"content-type": "application/json", "date": "Sat, 19 Dec 2026 00:00:00 GMT", "set-cookie": "x=1", "content-encoding": "gzip"}

    def fake(method, url, headers, body):
        seen.update(method=method, url=url, headers=headers, body=body)
        return Up()

    monkeypatch.setattr(ea, "_http_get_post", fake)
    r = client.post("/kalshi-bot/app/kalshi/demo/trade-api/v2/portfolio/orders?x=1", data=b'{"a":1}',
                    headers={"content-type": "application/json", "kalshi-access-key": "K", "kalshi-access-signature": "S",
                             "kalshi-access-timestamp": "T", "Authorization": "secret", "Cookie": "sid=1"})
    assert r.status_code == 200 and r.data == b'{"balance": 1}'
    assert seen["url"] == "https://external-api.demo.kalshi.co/trade-api/v2/portfolio/orders?x=1" and seen["method"] == "POST"
    assert seen["body"] == b'{"a":1}'
    assert set(seen["headers"]) == {"accept", "content-type", "kalshi-access-key", "kalshi-access-signature", "kalshi-access-timestamp"}
    assert not any("x=1" in v for v in r.headers.getlist("Set-Cookie")) and r.headers["Date"].startswith("Sat")
    assert client.get("/kalshi-bot/app/kalshi/not-kalshi").status_code == 404
    assert client.get("/kalshi-bot/app/kalshi/health").get_json()["ok"] is True


def test_relay_reports_an_unreachable_kalshi_as_502(client, monkeypatch):
    def boom(*a):
        raise OSError("offline")
    monkeypatch.setattr(ea, "_http_get_post", boom)
    r = client.get("/kalshi-bot/app/kalshi/trade-api/v2/markets")
    assert r.status_code == 502 and r.get_json()["error"]["code"] == "relay_upstream"


# ----------------------------------------------------------------------------------------------------------------- account sync
def _backup(salt="s"):
    return json.dumps({"kqe": "account-backup", "user": {"salt": salt}, "vault": "sealed"})


def _hdr(email="a@b.c", token="T" * 44):
    return {"x-kqe-id": hashlib.sha256(email.encode()).hexdigest(), "x-kqe-auth": token}


def test_sync_constants_match_the_worker():
    w = (KALSHI / "worker" / "account-sync.js").read_text("utf8")
    assert f"MAX_BODY = {ea.SYNC_MAX_BODY // 1024} * 1024" in w
    assert f"FAIL_LIMIT = {ea.SYNC_FAIL_LIMIT}, FAIL_WINDOW_S = {ea.SYNC_FAIL_WINDOW_S}, RATE_PER_MIN = {ea.SYNC_RATE_PER_MIN}" in w


def test_sync_create_read_replace_delete(client):
    u = "/kalshi-bot/app/sync/v1/account"
    assert client.get(u, headers=_hdr()).status_code == 404
    r = client.put(u, data=_backup(), headers=_hdr())
    assert r.status_code == 201 and r.get_json()["rev"] == 1 and r.get_json()["created"] is True
    g = client.get(u, headers=_hdr())
    assert g.status_code == 200 and g.get_json()["rev"] == 1 and json.loads(g.get_json()["backup"])["vault"] == "sealed"
    assert client.put(u, data=_backup(), headers={**_hdr(), "if-match": "1"}).get_json()["rev"] == 2
    assert client.put(u, data=_backup(), headers={**_hdr(), "if-match": "1"}).status_code == 409
    assert client.put(u, data=_backup(), headers=_hdr(token="U" * 44)).status_code == 401
    assert client.delete(u, headers=_hdr(token="U" * 44)).status_code == 401
    assert client.delete(u, headers=_hdr()).status_code == 200
    assert client.get(u, headers=_hdr()).status_code == 404
    # persisted as ciphertext only, with a salted hash instead of the sign-in token
    client.put(u, data=_backup(), headers=_hdr())
    saved = (ea.state_dir() / "accounts-sync.json").read_text("utf8")
    assert "T" * 44 not in saved


def test_sync_validates_input(client):
    u = "/kalshi-bot/app/sync/v1/account"
    assert client.get(u).status_code == 400
    assert client.get(u, headers={"x-kqe-id": "zz", "x-kqe-auth": "T" * 44}).status_code == 400
    assert client.put(u, data="nope", headers=_hdr()).status_code == 400
    assert client.put(u, data=json.dumps({"kqe": "other"}), headers=_hdr()).status_code == 400
    assert client.put(u, data=" " * (ea.SYNC_MAX_BODY + 1), headers=_hdr()).status_code == 413
    assert client.get("/kalshi-bot/app/sync/other", headers=_hdr()).status_code == 404


def test_sync_locks_after_too_many_wrong_tokens(client):
    u = "/kalshi-bot/app/sync/v1/account"
    client.put(u, data=_backup(), headers=_hdr())
    for _ in range(ea.SYNC_FAIL_LIMIT):
        assert client.get(u, headers=_hdr(token="X" * 44)).status_code == 401
    assert client.get(u, headers=_hdr(token="X" * 44)).status_code == 429
    assert client.get(u, headers=_hdr()).status_code == 429       # even the right token, for the rest of the window


def test_sync_is_rate_limited(client):
    u = "/kalshi-bot/app/sync/v1/account"
    codes = [client.get(u, headers=_hdr("rate@x.y")).status_code for _ in range(ea.SYNC_RATE_PER_MIN + 2)]
    assert codes[: ea.SYNC_RATE_PER_MIN] == [404] * ea.SYNC_RATE_PER_MIN and codes[-1] == 429


def test_sync_refuses_a_foreign_host_header(client):
    r = client.get("/kalshi-bot/app/sync/v1/account", headers=_hdr(), base_url="http://evil.example.com")
    assert r.status_code == 403


# ---------------------------------------------------------------------------------------------------------------- lease and mirror
def test_host_endpoints_need_the_app_header_and_a_known_host(client):
    assert client.get("/kalshi-bot/app/desktop/api/lease").status_code == 403
    assert client.get("/kalshi-bot/app/desktop/api/lease", headers=DESKTOP, base_url="http://evil.example.com").status_code == 403
    assert client.get("/kalshi-bot/app/desktop/api/lease", headers=DESKTOP).status_code == 200
    for host in ("http://localhost:5000", "http://127.0.0.1:5000", "http://192.168.1.20:5000", "http://100.64.1.2:5000", "https://pc.tail1234.ts.net"):
        assert client.get("/kalshi-bot/app/desktop/api/lease", headers=DESKTOP, base_url=host).status_code == 200, host


def test_only_one_device_may_trade_live(client):
    u = "/kalshi-bot/app/desktop/api/lease"
    a, b = {"device": "d-a", "label": "the computer", "env": "demo"}, {"device": "d-b", "label": "an iPhone", "env": "demo"}
    assert client.get(u, headers=DESKTOP).get_json() == {"lease": None}
    assert client.post(u, json=a, headers=DESKTOP).status_code == 200
    held = client.post(u, json=b, headers=DESKTOP)
    assert held.status_code == 409 and held.get_json()["lease"]["label"] == "the computer"
    assert client.post(u, json=a, headers=DESKTOP).status_code == 200            # heartbeat by the holder
    assert client.delete(u, json=b, headers=DESKTOP).status_code == 200          # a non-holder cannot release it
    assert client.get(u, headers=DESKTOP).get_json()["lease"]["device"] == "d-a"
    assert client.post(u, json={**b, "force": True}, headers=DESKTOP).status_code == 200
    assert client.get(u, headers=DESKTOP).get_json()["lease"]["device"] == "d-b"
    assert client.delete(u, json=b, headers=DESKTOP).status_code == 200
    assert client.get(u, headers=DESKTOP).get_json() == {"lease": None}
    assert client.post(u, json={"label": "x"}, headers=DESKTOP).status_code == 400
    assert "at_s" not in json.dumps(client.post(u, json=a, headers=DESKTOP).get_json())


def test_a_lease_expires(client, monkeypatch):
    u = "/kalshi-bot/app/desktop/api/lease"
    client.post(u, json={"device": "d-a"}, headers=DESKTOP)
    real = ea.time.time
    monkeypatch.setattr(ea.time, "time", lambda: real() + ea.LEASE_TTL_S + 1)
    assert client.get(u, headers=DESKTOP).get_json() == {"lease": None}
    assert client.post(u, json={"device": "d-b"}, headers=DESKTOP).status_code == 200


def test_phone_mirror_and_commands(client):
    m, c, lease = "/kalshi-bot/app/desktop/api/mirror", "/kalshi-bot/app/desktop/api/mirror/cmd", "/kalshi-bot/app/desktop/api/lease"
    assert client.get(m, headers=DESKTOP).get_json() == {"box": None}
    assert client.post(c, json={"device": "phone", "box": "CMD1"}, headers=DESKTOP).status_code == 200
    r = client.post(m, json={"device": "pc", "box": "SNAP"}, headers=DESKTOP)
    assert r.get_json() == {"ok": True, "cmds": ["CMD1"]}                      # the trading device collects the commands once
    assert client.post(m, json={"device": "pc", "box": "SNAP2"}, headers=DESKTOP).get_json()["cmds"] == []
    assert client.get(m, headers=DESKTOP).get_json()["box"] == "SNAP2"
    client.post(lease, json={"device": "pc"}, headers=DESKTOP)
    assert client.post(m, json={"device": "phone", "box": "X"}, headers=DESKTOP).status_code == 409   # a watcher never overwrites the live view
    assert client.post(m, json={"device": "pc", "box": "SNAP3"}, headers=DESKTOP).status_code == 200
    assert client.post(m, json={"device": "pc"}, headers=DESKTOP).status_code == 400
    assert client.post(m, json={"device": "pc", "box": "x" * (ea.MIRROR_MAX_BYTES + 1)}, headers=DESKTOP).status_code == 400
    assert client.put(m, headers=DESKTOP).status_code == 405


# ---------------------------------------------------------------------------------------------------- info, QR, install, quit, Yahoo
def test_info_has_what_the_settings_and_phone_pages_read(client):
    j = client.get("/kalshi-bot/app/desktop/api/info").get_json()
    for k in ("app", "version", "os", "computer", "ports", "https", "urls", "tailscale", "lease"):
        assert k in j
    assert set(j["urls"]) == {"local", "wifi", "tailscale"} and j["urls"]["wifi"] == [] and j["urls"]["local"].endswith("/kalshi-bot/app/")
    assert set(j["tailscale"]) >= {"installed", "running", "ip", "dnsName", "serveUrl"}


def test_qr_svg(client):
    r = client.get("/kalshi-bot/app/desktop/api/qr.svg?s=180&u=https://example.com/x")
    assert r.status_code == 200 and r.mimetype == "image/svg+xml" and b"<svg" in r.data and b'width="180"' in r.data
    assert client.get("/kalshi-bot/app/desktop/api/qr.svg?u=javascript:alert(1)").status_code == 400
    assert client.get("/kalshi-bot/app/desktop/api/qr.svg?u=https://x.co/" + "a" * 400).status_code == 400


def test_install_quit_and_tailscale_serve_are_local_only(client):
    for ep in ("install", "quit", "tailscale-serve"):
        ok = client.post("/kalshi-bot/app/desktop/api/" + ep, headers=DESKTOP) if ep != "tailscale-serve" else None
        remote = client.post("/kalshi-bot/app/desktop/api/" + ep, headers={**DESKTOP, "X-Forwarded-For": "1.2.3.4"})
        assert remote.status_code == 403, ep
        if ok is not None:
            assert ok.status_code == 200
    assert client.post("/kalshi-bot/app/desktop/api/nope", headers=DESKTOP).status_code == 404


def test_phone_page(client):
    r = client.get("/kalshi-bot/app/phone")
    assert r.status_code == 200 and b"Connect your phone" in r.data


def test_yahoo_passthrough_only_allows_the_chart_path(client, monkeypatch):
    got = {}

    class R:
        status_code, content, headers = 200, b'{"chart":{}}', {"content-type": "application/json; charset=utf-8"}

    import requests
    monkeypatch.setattr(requests, "get", lambda url, params=None, **kw: got.update(url=url, params=params) or R())
    r = client.get("/data/yahoo/v8/finance/chart/%5EGSPC?interval=1d&range=5d&evil=1")
    assert r.status_code == 200 and got["url"].endswith("/v8/finance/chart/^GSPC") and got["params"] == {"interval": "1d", "range": "5d"}
    assert client.get("/data/yahoo/v7/finance/quote").status_code == 404
    assert client.get("/data/yahoo/v8/finance/chart/a/b").status_code == 404
    assert client.get("/data/yahoo/v8/finance/chart/AAPL", base_url="http://evil.example.com").status_code == 403


# ------------------------------------------------------------------------------------------------------- Trade Engine and Android
def test_trade_engine_gets_the_host_config(client):
    body = client.get("/trade-engine/app/").get_data(as_text=True)
    m = re.search(r"window\.T58_HOST=(\{.*?\});</script>", body)
    assert m and json.loads(m.group(1))["mount"] == "/trade-engine/app/"


def test_android_download_without_a_bundled_apk(client, monkeypatch, tmp_path):
    monkeypatch.setattr(ea, "apk_candidates", lambda: [tmp_path / "none.apk"])
    s = client.get("/trade-engine/api/android").get_json()
    assert s["available"] is False and s["url"] == "/trade-engine/download/android" and s["overlay"] is True
    r = client.get("/trade-engine/download/android")
    assert r.status_code == 404 and b"T58-Trade-Engine.apk" in r.data and b"releases" in r.data
    assert b"How to get the Android app" in client.get("/trade-engine").data


def test_android_download_with_an_apk(client, monkeypatch, tmp_path):
    apk = tmp_path / ea.APK_NAME
    apk.write_bytes(b"PK\x03\x04" + b"0" * 200_000)
    monkeypatch.setattr(ea, "apk_candidates", lambda: [apk])
    s = client.get("/trade-engine/api/android").get_json()
    assert s["available"] is True and s["size"] == apk.stat().st_size
    r = client.get("/trade-engine/download/android")
    assert r.status_code == 200 and r.mimetype == "application/vnd.android.package-archive"
    assert "attachment" in r.headers["Content-Disposition"] and ea.APK_NAME in r.headers["Content-Disposition"]
    assert r.data == apk.read_bytes()
    assert b"Download for Android" in client.get("/trade-engine").data
    cfg = json.loads(re.search(r"window\.T58_HOST=(\{.*?\});</script>", client.get("/trade-engine/app/").get_data(as_text=True)).group(1))
    assert cfg["apk"] is True and cfg["apkUrl"] == "/trade-engine/download/android"


def test_a_placeholder_is_not_offered_as_an_apk(monkeypatch, tmp_path):
    tiny = tmp_path / ea.APK_NAME
    tiny.write_bytes(b"version https://git-lfs.github.com/spec/v1\n")
    monkeypatch.setattr(ea, "apk_candidates", lambda: [tiny])
    assert ea.find_apk() is None


def test_trade_engine_share_target_posts_go_back_to_the_app(client):
    r = client.post("/trade-engine/app/share", data={})
    assert r.status_code == 303 and r.headers["Location"].endswith("/trade-engine/app/")


def test_trade_engine_install_card_points_at_the_in_app_download():
    js = (TRADE / "js" / "app.js").read_text("utf8")
    assert "androidInstallHtml()" in js and "window.T58_HOST" in js


# --------------------------------------------------------------------------------------------------------------------- packaging
def test_vendored_apps_have_what_the_server_needs():
    for base, allow in ((KALSHI, ea.KALSHI_ALLOW), (TRADE, ea.TRADE_ALLOW)):
        for f in allow["files"]:
            assert (base / f).is_file(), f
        for d in allow["dirs"]:
            assert (base / d).is_dir(), d
    assert (ROOT / "integrations" / "README.md").is_file()


def test_the_build_bundles_every_served_file():
    from build_tools import spec_common as sc
    dests = {d for _s, d in sc.EMBEDDED_APP_DATA}
    for key, base, allow in (("kalshi_bot", KALSHI, ea.KALSHI_ALLOW), ("trade_engine", TRADE, ea.TRADE_ALLOW)):
        for f in allow["files"]:
            assert f"integrations/{key}" in dests
        for d in allow["dirs"]:
            assert f"integrations/{key}/{d}" in dests, d
