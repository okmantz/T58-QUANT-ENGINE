"""One-click public address for the TradingView webhook relay.

TradingView's servers can only call a public https address on port 443 (or http on port 80), so the app's
own ``http://127.0.0.1:<port>`` address can never work. A Cloudflare "quick tunnel" gives this computer a
public https address with no account and no port forwarding::

    cloudflared tunnel --url http://127.0.0.1:<port>

This module starts and stops that process for the person, reads the ``https://<words>.trycloudflare.com``
address it prints, and hands it to ``config.set_public_url`` so the webhook URLs on the page fill in by
themselves. The only prerequisite is the free ``cloudflared`` program being installed (``install_hint``
says how on this operating system). Nothing here is required: ngrok / Tailscale Funnel still work by pasting
their address into the page.

Tailscale Funnel (``provider="tailscale"``) is the best choice when Tailscale is installed: its https address is permanent, so the
TradingView alert never has to be edited again, and it keeps working after a restart (``--bg``).

No cloudflared? There is a no-install fallback: ``ssh`` (already part of Windows 10+, macOS and Linux) can open a
free tunnel through localhost.run with nothing to download::

    ssh -R 80:127.0.0.1:<port> nokey@localhost.run

``start(..., provider="auto")`` uses Tailscale when it is installed, then cloudflared, then ssh.

A quick tunnel's address (cloudflared / ssh) changes every time it is started, so after a restart the
person needs to start it again and then paste the NEW webhook URL into the TradingView alert.
"""
from __future__ import annotations

import atexit
import json
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from typing import Callable, Optional

# One or MORE labels before the domain: localhost.run moved to https://<id>.app.lhr.life (Nov 2026) and a single-label pattern never
# saw it, so a working tunnel sat on "Connecting..." forever.
_URL_RE = re.compile(r"https://((?:[a-z0-9][a-z0-9-]*\.)+)(trycloudflare\.com|lhr\.life|lhr\.rocks|localhost\.run)(?![a-z0-9.-]*[a-z0-9])",
                     re.IGNORECASE)
# The services' own web pages and APIs, which they mention in banners and error messages. Never a tunnel address.
_NOT_TUNNELS = frozenset({"admin", "www", "docs", "api", "localhost", "dashboard"})
_TAILSCALE_LINK_RE = re.compile(r"https://login\.tailscale\.com/\S+")
_SSH_HOST = "nokey@localhost.run"
_LABELS = {"tailscale": "Tailscale Funnel", "cloudflared": "cloudflared", "ssh": "ssh (localhost.run)"}
# How long a tunnel may sit without an address before it is stopped and explained. Tailscale waits on a person clicking "Enable".
START_TIMEOUT = {"ssh": 40.0, "cloudflared": 60.0, "tailscale": 300.0}

_LOCK = threading.RLock()
_PROC: Optional[subprocess.Popen] = None
_STATE = "stopped"          # stopped | starting | running | error
_URL = ""
_ERROR = ""
_PROVIDER = ""
_ACTION_URL = ""            # Tailscale: the page where the person has to click "Enable" once
_STARTED = 0.0              # time.monotonic() of the last start
_LOG: deque = deque(maxlen=40)


class TunnelError(RuntimeError):
    """The tunnel could not be started (message is meant for the person)."""


def find_binary() -> Optional[str]:
    return shutil.which("cloudflared") or shutil.which("cloudflared.exe")


def find_ssh() -> Optional[str]:
    return shutil.which("ssh") or shutil.which("ssh.exe")


def find_tailscale() -> Optional[str]:
    from app.web.network_info import _tailscale_binary

    return _tailscale_binary()


def parse_public_url(line: str, provider: str) -> str:
    """The tunnel's own https address in one line of output, or "". localhost.run prints links to its admin site before the tunnel
    address, and cloudflared names its API in errors; neither may be mistaken for the tunnel."""
    for m in _URL_RE.finditer(line or ""):
        sub, domain = m.group(1).lower().rstrip("."), m.group(2).lower()
        if sub.split(".")[0] in _NOT_TUNNELS:
            continue
        if provider == "cloudflared" and domain != "trycloudflare.com":
            continue
        if provider == "ssh" and (domain == "trycloudflare.com" or (domain == "localhost.run" and "tunneled" not in line)):
            continue
        return m.group(0).lower()
    return ""


def pick_provider(preferred: str = "auto") -> Optional[str]:
    """"tailscale", "cloudflared" or "ssh" (whichever is usable), or None when none is."""
    preferred = (preferred or "auto").lower()
    if preferred == "tailscale":
        return "tailscale" if find_tailscale() else None
    if preferred == "auto" and find_tailscale():
        return "tailscale"
    if preferred == "cloudflared":
        return "cloudflared" if find_binary() else None
    if preferred == "ssh":
        return "ssh" if find_ssh() else None
    if find_binary():
        return "cloudflared"
    return "ssh" if find_ssh() else None


def install_hint() -> str:
    if sys.platform.startswith("win"):
        return "Open a terminal and run:  winget install --id Cloudflare.cloudflared   (then restart T58)"
    if sys.platform == "darwin":
        return "Open Terminal and run:  brew install cloudflared   (then restart T58)"
    return ("Install cloudflared (free): https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/"
            "   (then restart T58)")


def _why_no_address(provider: str, log: list[str]) -> str:
    """A sentence the person can act on, from whatever the tunnel program printed."""
    text = " ".join(log).lower()
    other = " Try the Tailscale Funnel or Cloudflare button instead."
    if provider == "ssh":
        if "could not resolve" in text:
            return "This computer could not look up localhost.run. Check the internet connection." + other
        if "timed out" in text or "connection refused" in text or "network is unreachable" in text:
            return "Your network blocks ssh (port 22), so the No-install tunnel cannot connect." + other
        if "permission denied" in text:
            return "localhost.run refused the free connection." + other
        if "host key verification failed" in text or "identification has changed" in text:
            return "ssh no longer trusts the saved key for localhost.run. Run  ssh-keygen -R localhost.run  once, then try again."
        if "forwarding failed" in text:
            return "localhost.run would not open the public address (their free service may be busy)." + other
    if provider == "cloudflared" and ("failed to request quick tunnel" in text or "429" in text):
        return "Cloudflare would not create a quick tunnel right now. Wait a minute, or use the Tailscale Funnel button."
    tail = next((line for line in reversed(log) if line.strip()), "")
    seen = f" Last message: {tail[:200]}" if tail else ""
    return f"{_LABELS.get(provider, 'The tunnel')} did not give a public address." + other + seen


def _watchdog(proc: subprocess.Popen, seconds: float) -> None:
    """Never leave the page on "Connecting..." forever: stop a tunnel that has produced no address and say why."""
    global _STATE, _ERROR
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        time.sleep(0.2)
        with _LOCK:
            if proc is not _PROC or _STATE != "starting":
                return
    with _LOCK:
        if proc is not _PROC or _STATE != "starting":
            return
        _STATE = "error"
        _ERROR = _why_no_address(_PROVIDER, list(_LOG))
    _end_process(proc)


def status() -> dict:
    with _LOCK:
        running = _PROC is not None and _PROC.poll() is None
        state = _STATE
        # A Funnel runs inside Tailscale itself: the command that set it up exits, and that is success.
        if state in ("starting", "running") and not running and _PROVIDER != "tailscale":
            state = "stopped" if state == "running" else "error"
        waited = int(time.monotonic() - _STARTED) if state == "starting" else 0
        return {
            "available": pick_provider() is not None, "cloudflared_available": find_binary() is not None,
            "ssh_available": find_ssh() is not None, "tailscale_available": find_tailscale() is not None,
            "provider": _PROVIDER, "install_hint": install_hint(), "state": state,
            "url": _URL if state == "running" else "", "error": _ERROR, "log": list(_LOG)[-8:],
            "action_url": _ACTION_URL if state == "starting" else "",
            "permanent": _PROVIDER == "tailscale", "waited_seconds": waited,
        }


def _reader(proc: subprocess.Popen, on_url: Callable[[str], None]) -> None:
    global _STATE, _URL, _ERROR
    try:
        for line in iter(proc.stdout.readline, ""):
            line = line.rstrip()
            if not line:
                continue
            with _LOCK:
                _LOG.append(line[-300:])
            url = parse_public_url(line, _PROVIDER)
            if url and proc is _PROC:
                try:
                    on_url(url)
                except Exception as exc:  # noqa: BLE001 -- the tunnel is still up even if saving failed
                    with _LOCK:
                        _ERROR = f"The tunnel is up at {url} but the address could not be saved: {exc}"
                with _LOCK:
                    _URL, _STATE = url, "running"
    except Exception:  # noqa: BLE001
        pass
    finally:
        with _LOCK:
            if proc is _PROC:
                if _STATE == "starting":
                    reason = _why_no_address(_PROVIDER, list(_LOG))
                    _STATE, _ERROR = "error", _ERROR or f"{_LABELS.get(_PROVIDER, 'The tunnel')} exited before it printed a public address. {reason}"
                elif _STATE == "running":            # "error" (set by the watchdog) keeps its explanation
                    _STATE = "stopped"


def _tailscale_dns(binary: str) -> str:
    """This computer's https name, or a TunnelError that says what to do."""
    try:
        out = subprocess.run([binary, "status", "--json"], capture_output=True, text=True, timeout=8)
        data = json.loads(out.stdout or "{}")
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise TunnelError("Tailscale did not answer. Open the Tailscale app, sign in, then click again.") from exc
    state = str(data.get("BackendState") or "")
    if state and state != "Running":
        raise TunnelError("Tailscale is installed but not connected. Open the Tailscale app, sign in, then click again.")
    name = str((data.get("Self") or {}).get("DNSName") or "").strip().rstrip(".")
    if not name:
        raise TunnelError("Turn on MagicDNS and HTTPS Certificates at login.tailscale.com/admin/dns, then click again.")
    return name


def _tailscale_reader(proc: subprocess.Popen, url: str, on_url: Callable[[str], None]) -> None:
    global _STATE, _URL, _ERROR, _ACTION_URL
    try:
        for line in iter(proc.stdout.readline, ""):
            line = line.rstrip()
            if not line:
                continue
            link = _TAILSCALE_LINK_RE.search(line)
            with _LOCK:
                _LOG.append(line[-300:])
                if link and proc is _PROC:
                    _ACTION_URL = link.group(0).rstrip(".,)")
        code = proc.wait()
    except Exception:  # noqa: BLE001
        code = 1
    with _LOCK:
        if proc is not _PROC or _STATE == "stopped":
            return
        if code != 0:
            tail = " ".join(list(_LOG)[-4:])
            if "denied" in tail.lower() and not sys.platform.startswith("win"):
                tail += "  Run once in a terminal:  sudo tailscale set --operator=$USER"
            _STATE, _ERROR = "error", tail or "Tailscale did not accept the request."
            return
    try:
        on_url(url)
    except Exception as exc:  # noqa: BLE001
        with _LOCK:
            _ERROR = f"The Funnel is up at {url} but the address could not be saved: {exc}"
    with _LOCK:
        _URL, _STATE, _ACTION_URL = url, "running", ""


def start(port: int, on_url: Callable[[str], None], provider: str = "auto") -> dict:
    """Start a tunnel to ``http://127.0.0.1:<port>``. Returns ``status()`` immediately; the address shows
    up in a few seconds (poll ``status()``). ``provider``: "auto" (Tailscale, else cloudflared, else ssh),
    "tailscale", "cloudflared" or "ssh"."""
    global _PROC, _STATE, _URL, _ERROR, _PROVIDER, _ACTION_URL, _STARTED
    chosen = pick_provider(provider)
    if chosen is None:
        if (provider or "auto").lower() == "tailscale":
            raise TunnelError("Tailscale is not installed on this computer. Get it free at tailscale.com/download, sign in, "
                              "then click Tailscale Funnel again.")
        if (provider or "auto").lower() == "ssh":
            raise TunnelError("ssh was not found on this computer. Windows 10+, macOS and Linux normally include it; "
                              "on Windows turn on 'OpenSSH Client' under Settings > Optional features.")
        raise TunnelError("Neither cloudflared nor ssh was found. " + install_hint())
    port = int(port)
    ts_url = ""
    if chosen == "tailscale":
        binary = find_tailscale()
        ts_url = "https://" + _tailscale_dns(binary).lower()
        cmd = [binary, "funnel", "--bg", "--https=443", f"http://127.0.0.1:{port}"]
    elif chosen == "ssh":
        cmd = [find_ssh(), "-T", "-o", "StrictHostKeyChecking=accept-new", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
               "-o", "ServerAliveInterval=30", "-o", "ExitOnForwardFailure=yes",
               "-R", f"80:127.0.0.1:{port}", _SSH_HOST]
    else:
        cmd = [find_binary(), "tunnel", "--url", f"http://127.0.0.1:{port}", "--no-autoupdate"]
    with _LOCK:
        if _PROC is not None and _PROC.poll() is None and _PROVIDER == chosen:
            return status()
    if _STATE != "stopped":
        stop()                       # switching provider: take the old tunnel down first
    with _LOCK:
        _STATE, _URL, _ERROR, _PROVIDER, _ACTION_URL = "starting", "", "", chosen, ""
        _STARTED = time.monotonic()
        _LOG.clear()
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                text=True, encoding="utf-8", errors="replace", bufsize=1,   # their banners draw QR codes
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as exc:
        with _LOCK:
            _STATE, _ERROR = "error", str(exc)
        raise TunnelError(f"Could not start {_LABELS[chosen]}: {exc}") from exc
    with _LOCK:
        _PROC = proc
    if chosen == "tailscale":
        threading.Thread(target=_tailscale_reader, args=(proc, ts_url, on_url), daemon=True, name="t58-tunnel-reader").start()
    else:
        threading.Thread(target=_reader, args=(proc, on_url), daemon=True, name="t58-tunnel-reader").start()
    threading.Thread(target=_watchdog, args=(proc, START_TIMEOUT[chosen]), daemon=True, name="t58-tunnel-watchdog").start()
    return status()


def _end_process(proc: Optional[subprocess.Popen]) -> None:
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass


def stop() -> dict:
    """The person pressed Stop (or switched provider): take the public address down."""
    global _PROC, _STATE, _URL, _ACTION_URL, _ERROR
    with _LOCK:
        proc, _PROC = _PROC, None
        was_funnel = _PROVIDER == "tailscale" and _STATE != "stopped"
        _STATE, _URL, _ACTION_URL, _ERROR = "stopped", "", "", ""
    _end_process(proc)
    if was_funnel and find_tailscale():
        try:
            subprocess.run([find_tailscale(), "funnel", "--https=443", "off"], capture_output=True, text=True, timeout=10)
        except Exception:  # noqa: BLE001
            pass
    return status()


def _on_exit() -> None:
    """Never leave a tunnel process behind after T58 closes. A Tailscale Funnel is left configured on purpose: it is permanent,
    and it points at a port nothing listens on while the app is closed."""
    with _LOCK:
        proc = _PROC
    _end_process(proc)


atexit.register(_on_exit)
