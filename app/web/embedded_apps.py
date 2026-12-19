"""Kalshi Trading Bot and T58 Trade Engine, served from inside the T58 Quant Engine.

Both apps are vendored UNCHANGED under ``integrations/`` (see integrations/README.md for the source commits). This blueprint is the
only glue: it serves their files, and it replaces the little Node "desktop program" the Kalshi bot normally ships with, so the bot's
live trading, account sync, one-device-trades-at-a-time lease and phone watch mode all work from the quant engine's own server.

URLs
  /kalshi-bot                          the Kalshi bot inside the quant engine's sidebar (an iframe of the app below)
  /kalshi-bot/app/                     the Kalshi bot itself (every page and tab, full screen / installable)
  /kalshi-bot/app/kalshi/...           signed-request relay to Kalshi (port of worker/cors-proxy.js)
  /kalshi-bot/app/sync/v1/account      encrypted account sync (port of worker/account-sync.js)
  /kalshi-bot/app/desktop/api/...      info, qr.svg, lease, mirror, mirror/cmd, tailscale-serve, install, quit
  /kalshi-bot/app/phone                page that shows the phone QR codes
  /data/yahoo/v8/finance/chart/<sym>   read-only Yahoo chart pass-through the bot's charts use (origin-root, like the original)
  /trade-engine                        the Trade Engine inside the quant engine's sidebar
  /trade-engine/app/                   the Trade Engine itself (every page and feature, installable as a web app)
  /trade-engine/api/android            JSON: is the Android APK (floating overlay scanner) bundled, and where to get it
  /trade-engine/download/android       the Android APK, or a plain page that says how to build it

Why the mount paths avoid the literal ``/kalshi/``: the Kalshi bot's own service worker never touches paths that contain
``/kalshi/``, ``/sync/`` or ``/desktop/`` (those are live calls). ``/kalshi-bot/app/kalshi/...`` still matches, ``/kalshi-bot/`` does not,
so the app's pages are cached normally and its live calls never are.
"""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import mimetypes
import os
import re
import secrets
import socket
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

from flask import Blueprint, Response, abort, jsonify, redirect, render_template, request, send_file

embedded_apps_bp = Blueprint("embedded_apps", __name__)

# ---------------------------------------------------------------------------------------------------------------- locating the files
KALSHI_DIR = "integrations/kalshi_bot"
TRADE_DIR = "integrations/trade_engine"
APK_DIR = "integrations/android_apk"
APK_NAME = "T58-Trade-Engine.apk"
RELEASES_URL = "https://github.com/okmantz/T58-QUANT-ENGINE/releases/latest"

# Only these files / folders of each app are ever served (tests, CI files, the Android project and the Node host stay private).
KALSHI_ALLOW = {"files": ("index.html", "manifest.webmanifest", "sw.js"), "dirs": ("css", "js", "icons")}
TRADE_ALLOW = {"files": ("index.html", "styles.css", "manifest.webmanifest", "sw.js"),
               "dirs": ("js", "icons", "knowledge", "tradingview", "resources")}

_KNOWN_TYPES = {".webmanifest": "application/manifest+json", ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8", ".html": "text/html; charset=utf-8", ".pine": "text/plain; charset=utf-8",
                ".json": "application/json", ".svg": "image/svg+xml", ".pdf": "application/pdf", ".md": "text/plain; charset=utf-8"}


def project_root() -> Path:
    """The folder that holds ``integrations/``: the PyInstaller bundle when frozen, otherwise the repo root."""
    mei = getattr(sys, "_MEIPASS", None)
    if mei and (Path(mei) / KALSHI_DIR).is_dir():
        return Path(mei)
    return Path(__file__).resolve().parents[2]


def app_root(key: str) -> Path:
    return project_root() / (KALSHI_DIR if key == "kalshi" else TRADE_DIR)


def apk_candidates() -> list[Path]:
    """Where a built APK may live: bundled with the app, in the user's data folder, or next to the executable."""
    out = [project_root() / APK_DIR / APK_NAME]
    try:
        out.append(state_dir() / APK_NAME)
    except Exception:  # noqa: BLE001
        pass
    if getattr(sys, "frozen", False):
        out.append(Path(sys.executable).resolve().parent / APK_NAME)
    return out


def find_apk() -> Path | None:
    for p in apk_candidates():
        try:
            if p.is_file() and p.stat().st_size > 100_000:   # a Git LFS pointer or a placeholder is not an APK
                return p
        except OSError:
            continue
    return None


def state_dir() -> Path:
    env = os.environ.get("T58_EMBEDDED_STATE_DIR")
    if env:
        d = Path(env)
    else:
        from app.data.storage import user_data_dir
        d = user_data_dir() / "embedded_apps"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _resolve(key: str, rel: str) -> Path | None:
    """A file under an app's root, only if it is on that app's allow-list and does not escape the root. None = 404."""
    allow = KALSHI_ALLOW if key == "kalshi" else TRADE_ALLOW
    rel = (rel or "").lstrip("/")
    if not rel or rel.endswith("/"):
        rel += "index.html"
    parts = rel.split("/")
    if any(p in ("", ".", "..") or p.startswith(".") or "\\" in p or "\x00" in p for p in parts):
        return None
    if not (len(parts) == 1 and parts[0] in allow["files"]) and parts[0] not in allow["dirs"]:
        return None
    if len(parts) == 1 and parts[0] not in allow["files"]:
        return None
    root = app_root(key).resolve()
    target = (root / rel).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None
    return target if target.is_file() else None


def _mime(path: Path) -> str:
    return _KNOWN_TYPES.get(path.suffix.lower()) or mimetypes.guess_type(str(path))[0] or "application/octet-stream"


def _no_cache(resp: Response) -> Response:
    resp.headers["Cache-Control"] = "no-cache"
    return resp


def _serve_file(path: Path) -> Response:
    resp = send_file(path, mimetype=_mime(path), conditional=True, max_age=0)
    return _no_cache(resp)


# --------------------------------------------------------------------------------------------------------------- host / device rules
_LOOPBACK = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
_PRIVATE_HOST = re.compile(r"^(10|192\.168|172\.(1[6-9]|2\d|3[01])|100)\.")


def _is_chromeos_bridge(ip: str) -> bool:
    p = str(ip).replace("::ffff:", "").split(".")
    return len(p) == 4 and p[0] == "100" and p[1] == "115" and p[2] in ("92", "93")


def _is_chromebook() -> bool:
    return sys.platform.startswith("linux") and any(os.path.exists(p) for p in ("/opt/google/cros-containers", "/dev/.cros_milestone", "/usr/bin/garcon-url-handler"))


def computer_name() -> str:
    try:
        return socket.gethostname().split(".")[0] or "this computer"
    except Exception:  # noqa: BLE001
        return "this computer"


def from_this_computer(addr: str | None) -> bool:
    a = addr or ""
    return a in _LOOPBACK or (_is_chromebook() and _is_chromeos_bridge(a))


def is_local_request() -> bool:
    """Called from this computer itself, not a phone. ``tailscale serve`` also connects from 127.0.0.1 but adds forwarding headers."""
    h = request.headers
    return (from_this_computer(request.remote_addr) and not h.get("X-Forwarded-For")
            and not h.get("Tailscale-User-Login") and not h.get("Tailscale-Headers-Info"))


def host_ok() -> bool:
    """The Host header must be one of this computer's own names (stops DNS rebinding)."""
    host = (request.host or "").rsplit(":", 1)[0] if not (request.host or "").startswith("[") else (request.host or "").split("]")[0]
    host = host.strip("[]").lower()
    if not host:
        return False
    if host == "localhost" or host in _LOOPBACK or host == computer_name().lower() or host == computer_name().lower() + ".local":
        return True
    if host.endswith(".ts.net") or _PRIVATE_HOST.match(host) or (_is_chromebook() and host.endswith(".linux.test")):
        return True
    return False


def guarded() -> bool:
    """State-changing host endpoints need a custom header (a page on another site cannot add it without a CORS preflight, which is never
    approved) AND an own-computer Host header."""
    return request.headers.get("X-KQE-Desktop") == "1" and host_ok()


def _json(obj, status=200):
    resp = jsonify(obj)
    resp.status_code = status
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ----------------------------------------------------------------------------------------------------------------------- Kalshi relay
KALSHI_PROD = "https://external-api.kalshi.com"
KALSHI_DEMO = "https://external-api.demo.kalshi.co"
KALSHI_FORWARD = ("content-type", "kalshi-access-key", "kalshi-access-signature", "kalshi-access-timestamp")
_RELAY_SKIP = {"content-encoding", "content-length", "transfer-encoding", "connection", "keep-alive", "set-cookie"}


def relay_target(path: str) -> str | None:
    """``/trade-api/v2/...`` -> production, ``/demo/trade-api/v2/...`` -> demo, anything else is refused (same rule as the worker)."""
    base = KALSHI_PROD
    if path.startswith("/demo/"):
        base, path = KALSHI_DEMO, path[5:]
    if not path.startswith("/trade-api/v2/") or ".." in path or "\\" in path:
        return None
    return base + path


def _http_get_post(method: str, url: str, headers: dict, body: bytes | None):
    """The one place the relay touches the network, so tests can swap it for a fake Kalshi."""
    import requests
    return requests.request(method, url, headers=headers, data=body, timeout=30, allow_redirects=False)


def _relay_health_response():
    return _json({"relay": "kalshi", "ok": True, "desktop": True})


# --------------------------------------------------------------------------------------------------------------------- account sync
SYNC_MAX_BODY = 96 * 1024
SYNC_FAIL_LIMIT, SYNC_FAIL_WINDOW_S, SYNC_RATE_PER_MIN = 6, 900, 30
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{40,64}$")


class _AccountStore:
    """File-backed stand-in for the worker's KV namespace. Account records are saved to disk; throttle counters stay in memory."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.RLock()
        self.counters: dict[str, tuple[int, float]] = {}
        self.accounts: dict[str, dict] = {}
        try:
            if path.is_file():
                self.accounts = json.loads(path.read_text("utf8")) or {}
        except (OSError, ValueError):
            self.accounts = {}

    def _save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.accounts), "utf8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.path)

    def get_counter(self, key: str) -> int:
        v = self.counters.get(key)
        if not v:
            return 0
        if v[1] <= time.time():
            self.counters.pop(key, None)
            return 0
        return v[0]

    def put_counter(self, key: str, n: int, ttl: float):
        self.counters[key] = (n, time.time() + ttl)
        if len(self.counters) > 5000:
            now = time.time()
            self.counters = {k: v for k, v in self.counters.items() if v[1] > now}

    def get(self, id_: str):
        return self.accounts.get(id_)

    def put(self, id_: str, rec: dict):
        self.accounts[id_] = rec
        self._save()

    def delete(self, id_: str):
        if self.accounts.pop(id_, None) is not None:
            self._save()


_store: _AccountStore | None = None
_store_lock = threading.Lock()


def account_store() -> _AccountStore:
    global _store
    with _store_lock:
        path = state_dir() / "accounts-sync.json"
        if _store is None or _store.path != path:
            _store = _AccountStore(path)
        return _store


def _sha256_hex(s: str) -> str:
    return hashlib.sha256(s.encode("utf8")).hexdigest()


def handle_account_sync() -> Response:
    """Port of worker/account-sync.js: one encrypted backup per account, replaced only with the sign-in token that created it."""
    id_ = request.headers.get("x-kqe-id", "")
    auth = request.headers.get("x-kqe-auth", "")
    if not _HEX64.match(id_) or not _TOKEN.match(auth):
        return _json({"error": "bad credentials format"}, 400)
    st = account_store()
    with st.lock:
        fail_key, rate_key = f"fail:{id_}", f"rate:{id_}:{int(time.time() // 60)}"
        fails, rate = st.get_counter(fail_key), st.get_counter(rate_key)
        if fails >= SYNC_FAIL_LIMIT:
            return _json({"error": "too many wrong attempts — try again later"}, 429)
        if rate >= SYNC_RATE_PER_MIN:
            return _json({"error": "slow down"}, 429)
        st.put_counter(rate_key, rate + 1, 120)
        rec = st.get(id_)

        def auth_ok() -> bool:
            return bool(rec) and hmac.compare_digest(_sha256_hex(rec["salt"] + auth), rec["hash"])

        def bad():
            st.put_counter(fail_key, fails + 1, SYNC_FAIL_WINDOW_S)
            return _json({"error": "email or password is incorrect"}, 401)

        if request.method == "GET":
            if not rec:
                return _json({"error": "no account on the sync server"}, 404)
            if not auth_ok():
                return bad()
            return _json({"rev": rec["rev"], "updated": rec["updated"], "backup": rec["backup"]})
        if request.method == "PUT":
            raw = request.get_data()
            if len(raw) > SYNC_MAX_BODY:
                return _json({"error": "backup too large"}, 413)
            text = raw.decode("utf8", "replace")
            try:
                body = json.loads(text)
            except ValueError:
                return _json({"error": "body must be JSON"}, 400)
            if not (isinstance(body, dict) and body.get("kqe") == "account-backup" and (body.get("user") or {}).get("salt") and body.get("vault")):
                return _json({"error": "not an account backup"}, 400)
            if rec:
                if not auth_ok():
                    return bad()
                im = request.headers.get("if-match")
                if im is not None:
                    try:
                        mismatch = int(im) != rec["rev"]
                    except ValueError:
                        mismatch = True
                    if mismatch:
                        return _json({"error": "newer version on the server — pull first", "rev": rec["rev"]}, 409)
            salt = rec["salt"] if rec else secrets.token_hex(16)
            nxt = {"salt": salt, "hash": rec["hash"] if rec else _sha256_hex(salt + auth), "rev": (rec["rev"] if rec else 0) + 1,
                   "updated": int(time.time() * 1000), "backup": text}
            st.put(id_, nxt)
            return _json({"rev": nxt["rev"], "updated": nxt["updated"], "created": not rec}, 200 if rec else 201)
        if request.method == "DELETE":
            if not rec:
                return _json({"ok": True})
            if not auth_ok():
                return bad()
            st.delete(id_)
            return _json({"ok": True})
    return _json({"error": "method not allowed"}, 405)


# ------------------------------------------------------------------------------------------------------- live lease and phone mirror
LEASE_TTL_S = 45.0
MIRROR_TTL_S = 10 * 60.0
MIRROR_CMD_TTL_S = 2 * 60.0
MIRROR_MAX_BYTES = 600_000

_live_lock = threading.RLock()
_live: dict = {"lease": None, "mirror": None, "cmds": []}


def reset_live_state():
    with _live_lock:
        _live.update(lease=None, mirror=None, cmds=[])


def _fresh_lease(now: float):
    """The current lease as the client sees it (without the internal clock), or None once it has expired."""
    ls = _live["lease"]
    return _public_lease(ls) if ls and now - ls["at_s"] < LEASE_TTL_S else None


def _body_json(limit: int):
    raw = request.get_data()
    if len(raw) > limit:
        return None
    try:
        return json.loads(raw.decode("utf8") or "{}")
    except ValueError:
        return None


def handle_lease() -> Response:
    with _live_lock:
        now = time.time()
        fresh = _fresh_lease(now)
        if request.method == "GET":
            return _json({"lease": fresh})
        b = _body_json(4096)
        if not isinstance(b, dict):
            return _json({"error": "bad request"}, 400)
        device, label = str(b.get("device") or "")[:64], str(b.get("label") or "a device")[:80]
        if not device:
            return _json({"error": "device missing"}, 400)
        if request.method == "DELETE":
            if _live["lease"] and _live["lease"]["device"] == device:
                _live["lease"] = None
            return _json({"ok": True})
        if request.method == "POST":
            if fresh and fresh["device"] != device and not b.get("force"):
                return _json({"error": "held", "lease": fresh}, 409)
            _live["lease"] = {"device": device, "label": label, "env": str(b.get("env") or ""), "at": int(now * 1000), "at_s": now}
            return _json({"ok": True, "lease": _public_lease(_live["lease"])})
    return _json({"error": "method"}, 405)


def _public_lease(ls):
    return {k: v for k, v in ls.items() if k != "at_s"} if ls else None


def handle_mirror(cmd: bool) -> Response:
    with _live_lock:
        now = time.time()
        _live["cmds"] = [c for c in _live["cmds"] if now - c["at"] < MIRROR_CMD_TTL_S]
        mirror = _live["mirror"]
        if request.method == "GET" and not cmd:
            return _json(mirror["public"] if mirror and now - mirror["at"] < MIRROR_TTL_S else {"box": None})
        if request.method != "POST":
            return _json({"error": "method"}, 405)
        b = _body_json(MIRROR_MAX_BYTES)
        if not isinstance(b, dict):
            return _json({"error": "bad request"}, 400)
        device, box = str(b.get("device") or "")[:64], b.get("box") if isinstance(b.get("box"), str) else ""
        if not device or not box or len(box) > MIRROR_MAX_BYTES:
            return _json({"error": "bad request"}, 400)
        if cmd:
            _live["cmds"].append({"box": box, "at": now})
            _live["cmds"] = _live["cmds"][-20:]
            return _json({"ok": True})
        fresh = _fresh_lease(now)
        if fresh and fresh["device"] != device:
            return _json({"error": "held", "lease": fresh}, 409)
        _live["mirror"] = {"at": now, "public": {"device": device, "box": box, "at": int(now * 1000)}}
        out = [c["box"] for c in _live["cmds"]]
        _live["cmds"] = []
        return _json({"ok": True, "cmds": out})


# ---------------------------------------------------------------------------------------------------------------- addresses and QR codes
def _tailscale_serve_url() -> str:
    try:
        from app.web.network_info import tailscale_https_url
        return tailscale_https_url() or ""
    except Exception:  # noqa: BLE001
        return ""


def _app_url(base: str, mount: str) -> str:
    return base.rstrip("/") + mount if base else ""


def host_info() -> dict:
    """The ``desktop/api/info`` answer the Kalshi bot's Settings and phone pages read. Only HTTPS addresses are offered for phones:
    the bot's encryption (WebCrypto) is refused by browsers on plain-http addresses other than localhost."""
    from app.web.network_info import get_active_port, is_tailscale_installed, get_tailscale_ip, tailscale_dns_name
    port = get_active_port()
    serve = _tailscale_serve_url()
    ts_ip = ""
    try:
        ts_ip = get_tailscale_ip() or ""
    except Exception:  # noqa: BLE001
        pass
    dns = ""
    try:
        dns = tailscale_dns_name() or ""
    except Exception:  # noqa: BLE001
        pass
    mount = "/kalshi-bot/app/"
    lease = _fresh_lease(time.time())
    return {
        "app": "kalshi-quant", "version": "embedded", "os": sys.platform, "computer": computer_name(), "started": _STARTED_MS,
        "packaged": bool(getattr(sys, "frozen", False)), "chromebook": _is_chromebook(),
        "ports": {"http": port, "https": 443 if serve else 0}, "https": {"port": 443 if serve else 0, "fingerprint": ""},
        "urls": {"local": f"http://localhost:{port}{mount}", "wifi": [], "tailscale": [_app_url(serve, mount)] if serve else []},
        "tailscale": {"installed": bool(is_tailscale_installed()), "running": bool(serve or ts_ip), "ip": ts_ip, "dnsName": dns,
                      "serveUrl": _app_url(serve, mount), "error": ""},
        "lease": lease,
    }


_STARTED_MS = int(time.time() * 1000)


def qr_svg(text: str, size: int = 220) -> str:
    import qrcode
    import qrcode.image.svg
    qr = qrcode.QRCode(border=2, image_factory=qrcode.image.svg.SvgPathImage)
    qr.add_data(text)
    qr.make(fit=True)
    buf = io.BytesIO()
    qr.make_image().save(buf)
    svg = buf.getvalue().decode("utf8")
    svg = re.sub(r"<svg\b", f'<svg width="{size}" height="{size}"', svg, count=1)
    return svg


# --------------------------------------------------------------------------------------------------------------------------- routes
def _kalshi_index() -> Response:
    path = _resolve("kalshi", "index.html")
    if not path:
        abort(404)
    raw = path.read_text("utf8")
    from app.web.network_info import get_active_port
    cfg = {"v": "embedded", "relay": "kalshi", "sync": "sync", "api": "desktop/api", "computer": computer_name(), "local": is_local_request(),
           "os": sys.platform, "https": bool(request.is_secure or request.headers.get("X-Forwarded-Proto") == "https"),
           "chromebook": _is_chromebook(), "port": get_active_port()}
    tag = "<script>window.KQE_DESKTOP=" + json.dumps(cfg).replace("<", "\\u003c") + ";</script>"
    html = raw.replace("<script", tag + "\n  <script", 1) if "<script" in raw else raw.replace("</head>", tag + "</head>", 1)
    resp = Response(html, mimetype="text/html")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@embedded_apps_bp.route("/kalshi-bot/app")
def kalshi_app_noslash():
    return redirect("/kalshi-bot/app/", 301)


@embedded_apps_bp.route("/kalshi-bot/app/", defaults={"rel": ""})
@embedded_apps_bp.route("/kalshi-bot/app/<path:rel>", methods=["GET", "HEAD"])
def kalshi_app_files(rel):
    if rel in ("", "index.html"):
        return _kalshi_index()
    if rel in ("phone", "phone/"):
        return kalshi_phone()
    path = _resolve("kalshi", rel)
    if not path:
        abort(404)
    return _serve_file(path)


@embedded_apps_bp.route("/kalshi-bot/app/kalshi/health")
def kalshi_relay_health():
    return _relay_health_response()


@embedded_apps_bp.route("/kalshi-bot/app/kalshi/<path:rest>", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])
def kalshi_relay(rest):
    """Forward a request the app has ALREADY signed to Kalshi's own API paths. Never sees the private key and stores nothing."""
    if request.method == "OPTIONS":
        return Response(status=204)
    url = relay_target("/" + rest)
    if not url:
        return Response("not found", status=404)
    if request.query_string:
        url += "?" + request.query_string.decode("latin-1")
    headers = {"accept": "application/json"}
    for k in KALSHI_FORWARD:
        v = request.headers.get(k)
        if v:
            headers[k] = v
    body = None if request.method in ("GET", "HEAD") else request.get_data()
    try:
        up = _http_get_post(request.method, url, headers, body)
    except Exception as e:  # noqa: BLE001
        return Response(json.dumps({"error": {"code": "relay_upstream", "message": f"relay could not reach Kalshi: {e}"}}), status=502,
                        mimetype="application/json")
    resp = Response(up.content, status=up.status_code)
    for k, v in up.headers.items():
        if k.lower() not in _RELAY_SKIP:
            resp.headers[k] = v
    resp.headers["Cache-Control"] = "no-store"
    return resp


@embedded_apps_bp.route("/kalshi-bot/app/sync/<path:rest>", methods=["GET", "PUT", "DELETE", "OPTIONS"])
def kalshi_sync(rest):
    if request.method == "OPTIONS":
        return Response(status=204)
    if not host_ok():
        return _json({"error": "unknown host"}, 403)
    if rest != "v1/account":
        return _json({"error": "not found"}, 404)
    return handle_account_sync()


@embedded_apps_bp.route("/kalshi-bot/app/desktop/api/<path:rest>", methods=["GET", "POST", "DELETE"])
def kalshi_host_api(rest):
    if rest == "info":
        return _json(host_info())
    if rest == "qr.svg":
        u = request.args.get("u", "")
        if not re.match(r"^https?://", u) or len(u) > 300:
            return _json({"error": "bad address"}, 400)
        try:
            size = int(request.args.get("s") or 220)
        except ValueError:
            size = 220
        resp = Response(qr_svg(u, max(60, min(size, 800))), mimetype="image/svg+xml")
        resp.headers["Cache-Control"] = "no-store"
        return resp
    if not guarded():
        return _json({"error": "This request must come from the Kalshi Quant app itself."}, 403)
    if rest == "lease":
        return handle_lease()
    if rest in ("mirror", "mirror/cmd"):
        return handle_mirror(rest == "mirror/cmd")
    if rest == "tailscale-serve" and request.method == "POST":
        if not is_local_request():
            return _json({"ok": False, "fix": "Do this on the computer that runs the app (not from the phone)."}, 403)
        from app.web.network_info import enable_tailscale_https
        ok, msg = enable_tailscale_https()
        return _json({"ok": bool(ok), "note": msg, "info": host_info()})
    if rest == "install" and request.method == "POST":
        if not is_local_request():
            return _json({"ok": False}, 403)
        return _json({"ok": False, "note": "This is part of the T58 Quant Engine: install the Quant Engine itself (nothing extra to install)."})
    if rest == "quit" and request.method == "POST":
        if not is_local_request():
            return _json({"ok": False}, 403)
        return _json({"ok": False, "note": "Close the T58 Quant Engine window to stop it."})
    return _json({"error": "not found"}, 404)


def kalshi_phone() -> Response:
    info = host_info()
    urls = info["urls"]["tailscale"]
    return Response(render_template("_embedded_phone.html", info=info, urls=urls), mimetype="text/html", headers={"Cache-Control": "no-store"})


_YAHOO_PATH = re.compile(r"^v8/finance/chart/[A-Za-z0-9%^=.\-]{1,24}$")


@embedded_apps_bp.route("/data/yahoo/<path:rest>", methods=["GET"])
def yahoo_relay(rest):
    """Read-only pass-through to Yahoo's public chart data (a web page cannot call Yahoo itself). Only the chart path and three options."""
    if not host_ok():
        return _json({"error": "unknown host"}, 403)
    if not _YAHOO_PATH.match(rest):
        return _json({"error": "not found"}, 404)
    q = {}
    for k in ("interval", "range", "includePrePost"):
        v = request.args.get(k)
        if v and re.match(r"^[a-z0-9]{1,8}$", v, re.I):
            q[k] = v
    try:
        import requests
        up = requests.get(f"https://query1.finance.yahoo.com/{rest}", params=q, timeout=12,
                          headers={"user-agent": "Mozilla/5.0 (compatible; kalshi-quant-engine)", "accept": "application/json"})
        resp = Response(up.content, status=up.status_code, mimetype=(up.headers.get("content-type") or "application/json").split(";")[0])
        resp.headers["Cache-Control"] = "no-store"
        return resp
    except Exception as e:  # noqa: BLE001
        return _json({"error": f"could not reach Yahoo Finance: {e}"}, 502)


# ------------------------------------------------------------------------------------------------------------------ Trade Engine
def _trade_index() -> Response:
    path = _resolve("trade", "index.html")
    if not path:
        abort(404)
    raw = path.read_text("utf8")
    apk = find_apk()
    cfg = {"mount": "/trade-engine/app/", "apk": bool(apk), "apkUrl": "/trade-engine/download/android" if apk else "",
           "statusUrl": "/trade-engine/api/android", "releasesUrl": RELEASES_URL, "home": "/dashboard"}
    tag = "<script>window.T58_HOST=" + json.dumps(cfg).replace("<", "\\u003c") + ";</script>"
    html = raw.replace("<script", tag + "\n  <script", 1) if "<script" in raw else raw.replace("</head>", tag + "</head>", 1)
    resp = Response(html, mimetype="text/html")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@embedded_apps_bp.route("/trade-engine/app")
def trade_app_noslash():
    return redirect("/trade-engine/app/", 301)


@embedded_apps_bp.route("/trade-engine/app/", defaults={"rel": ""})
@embedded_apps_bp.route("/trade-engine/app/<path:rel>", methods=["GET", "HEAD", "POST"])
def trade_app_files(rel):
    # The Trade Engine's service worker answers its own "share a screenshot to T58" POST (share_target). If that POST ever reaches the
    # server (service worker not yet installed) send the person to the app instead of failing with 405.
    if request.method == "POST":
        if rel.rstrip("/").endswith("share"):
            return redirect("/trade-engine/app/", 303)
        abort(405)
    if rel in ("", "index.html"):
        return _trade_index()
    if rel.rstrip("/") == "share":
        return redirect("/trade-engine/app/", 303)
    path = _resolve("trade", rel)
    if not path:
        abort(404)
    return _serve_file(path)


def android_status() -> dict:
    apk = find_apk()
    return {"available": bool(apk), "url": "/trade-engine/download/android", "file": APK_NAME,
            "size": apk.stat().st_size if apk else 0, "releases": RELEASES_URL,
            "overlay": True, "note": "Android only. Install the APK, then start the floating scanner from the Scan tab."}


@embedded_apps_bp.route("/trade-engine/api/android")
def trade_android_status():
    return _json(android_status())


@embedded_apps_bp.route("/trade-engine/download/android")
def trade_android_download():
    apk = find_apk()
    if not apk:
        html = render_template("_embedded_apk_missing.html", releases=RELEASES_URL, apk_name=APK_NAME)
        return Response(html, status=404, mimetype="text/html", headers={"Cache-Control": "no-store"})
    resp = send_file(apk, mimetype="application/vnd.android.package-archive", as_attachment=True, download_name=APK_NAME, max_age=0)
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ------------------------------------------------------------------------------------------------------------------------ wrapper pages
@embedded_apps_bp.route("/kalshi-bot")
def kalshi_page():
    return render_template("embedded_app.html", active_page="kalshi_bot", app_key="kalshi", title="Kalshi Trading Bot",
                           src="/kalshi-bot/app/", blurb="Prediction-market trading: every page and tab of the Kalshi bot.")


@embedded_apps_bp.route("/trade-engine")
def trade_page():
    return render_template("embedded_app.html", active_page="trade_engine", app_key="trade", title="T58 Trade Engine",
                           src="/trade-engine/app/", blurb="Scan any chart for a verdict. Install it on your phone, or get the Android overlay scanner.",
                           apk=android_status())
