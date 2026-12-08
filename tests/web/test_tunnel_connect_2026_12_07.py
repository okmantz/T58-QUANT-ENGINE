"""The No-install tunnel sat on "Connecting..." forever (Dec 2026): the new localhost.run address was never recognised and nothing timed out."""
from __future__ import annotations

import stat
import sys
import time

import pytest

from app.webhook_relay import tunnel


@pytest.fixture(autouse=True)
def _no_tailscale(monkeypatch):
    monkeypatch.setattr(tunnel, "find_tailscale", lambda: None)
    yield
    tunnel.stop()


@pytest.mark.parametrize("line", [
    "3f9ac1d2.app.lhr.life tunneled with tls termination, https://3f9ac1d2.app.lhr.life",
    '{"data":{"message":"3f9ac1d2.app.lhr.life tunneled with tls termination, https://3f9ac1d2.app.lhr.life"}}',
    "https://3f9ac1d2.app.lhr.life.",
])
def test_the_two_label_localhost_run_address_is_read(line):
    assert tunnel.parse_public_url(line, "ssh") == "https://3f9ac1d2.app.lhr.life"


@pytest.mark.parametrize("line", [
    "see https://admin.localhost.run/ to manage domains",
    "https://localhost.run/docs/",
    "https://abc.lhr.life.example.com",
])
def test_pages_and_lookalikes_are_still_ignored(line):
    assert tunnel.parse_public_url(line, "ssh") == ""


def _fake_ssh(tmp_path, body):
    script = tmp_path / "fake_ssh.py"
    script.write_text(body, encoding="utf-8")
    launcher = tmp_path / "ssh"
    launcher.write_text(f'#!/bin/sh\nexec {sys.executable} {script} "$@"\n', encoding="utf-8")
    launcher.chmod(launcher.stat().st_mode | stat.S_IEXEC)
    return str(launcher)


def _wait(want, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end and tunnel.status()["state"] != want:
        time.sleep(0.05)
    return tunnel.status()


@pytest.mark.skipif(sys.platform == "win32", reason="uses a shell script as the fake command")
def test_a_silent_tunnel_times_out_with_a_reason(monkeypatch, tmp_path):
    fake = _fake_ssh(tmp_path, "import time\nprint('Welcome to localhost.run!', flush=True)\ntime.sleep(60)\n")
    monkeypatch.setattr(tunnel, "find_ssh", lambda: fake)
    monkeypatch.setitem(tunnel.START_TIMEOUT, "ssh", 1.0)
    tunnel.start(5058, lambda url: None, provider="ssh")
    st = _wait("error")
    assert st["state"] == "error" and "did not give a public address" in st["error"] and "Welcome" in st["error"]


@pytest.mark.skipif(sys.platform == "win32", reason="uses a shell script as the fake command")
def test_a_blocked_ssh_port_says_so(monkeypatch, tmp_path):
    fake = _fake_ssh(tmp_path, "import sys\nprint('ssh: connect to host localhost.run port 22: Connection timed out', flush=True)\nsys.exit(255)\n")
    monkeypatch.setattr(tunnel, "find_ssh", lambda: fake)
    tunnel.start(5058, lambda url: None, provider="ssh")
    st = _wait("error")
    assert "blocks ssh (port 22)" in st["error"]


@pytest.mark.skipif(sys.platform == "win32", reason="uses a shell script as the fake command")
def test_a_qr_code_banner_does_not_break_the_reader(monkeypatch, tmp_path):
    body = ("import sys, time\nsys.stdout.buffer.write(b'\\xe2\\x96\\x88\\x81\\x9d\\n')\n"
            "sys.stdout.buffer.write(b'ab.app.lhr.life tunneled with tls termination, https://ab.app.lhr.life\\n')\n"
            "sys.stdout.flush()\ntime.sleep(60)\n")
    fake = _fake_ssh(tmp_path, body)
    monkeypatch.setattr(tunnel, "find_ssh", lambda: fake)
    seen = []
    tunnel.start(5058, seen.append, provider="ssh")
    assert _wait("running")["url"] == "https://ab.app.lhr.life" and seen == ["https://ab.app.lhr.life"]
