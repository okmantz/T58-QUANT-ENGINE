"""The two embedded apps' own test suites, run from where they live inside the Quant Engine, plus the Kalshi bot's real browser-side
clients driven against the Quant Engine's server (lease, account sync, phone mirror).

Needs Node 20+; skipped cleanly without it. The Kalshi suite takes a few minutes, so those tests are in the slow lane (tests/slow_tests.txt).
"""
from __future__ import annotations

import shutil
import subprocess
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js is not installed")


def _run(cmd, cwd, timeout):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)


@pytest.mark.parametrize("name", ["engine", "dtr", "history", "alerts", "studies", "vision", "accuracy"])
def test_trade_engine_suite(name):
    r = _run([NODE, f"tests/{name}.test.js"], ROOT / "integrations" / "trade_engine", 300)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]


def test_kalshi_bot_suite():
    r = _run([NODE, "tests/all.mjs"], ROOT / "integrations" / "kalshi_bot", 1500)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
    assert "tests passed in" in r.stdout


def test_the_kalshi_bots_own_clients_work_against_the_quant_engine(tmp_path, monkeypatch):
    from werkzeug.serving import make_server
    from app.web import embedded_apps as ea
    from app.web.server import app

    monkeypatch.setenv("T58_EMBEDDED_STATE_DIR", str(tmp_path))
    ea.reset_live_state()
    ea._store = None
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        # Host header is "localhost", like a browser on this computer
        r = _run([NODE, str(ROOT / "tests" / "web" / "js" / "kalshi_host_client.mjs"), f"http://localhost:{srv.server_port}"], ROOT, 120)
        assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-3000:]
        assert "all checks passed" in r.stdout
    finally:
        srv.shutdown()
        t.join(5)
