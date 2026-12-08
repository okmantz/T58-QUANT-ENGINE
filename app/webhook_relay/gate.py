"""The webhook-only door that public tunnels point at.

A tunnel forwards the whole internet to a local port. Pointing it at the app itself would rely on the app recognising every public
hostname; pointing it here does not. This second, loopback-only listener answers ``/webhook/tradingview/...`` (each of which checks
its own secret token) and refuses everything else, whatever host name or tunnel the request came through.
"""
from __future__ import annotations

import threading
from typing import Optional

GATE_PORT = 5058            # fixed so a background Tailscale Funnel still points at the right place after a restart
_ALLOWED_PREFIX = "/webhook/tradingview/"
_LOCK = threading.Lock()
_SERVER = None
_PORT: Optional[int] = None


def gated(wsgi_app):
    """Wrap a WSGI app so that only the webhook paths reach it."""
    def app(environ, start_response):
        if str(environ.get("PATH_INFO", "")).startswith(_ALLOWED_PREFIX):
            return wsgi_app(environ, start_response)
        body = b'{"ok": false, "error": "This public address only receives TradingView alerts."}'
        start_response("403 Forbidden", [("Content-Type", "application/json"), ("Content-Length", str(len(body)))])
        return [body]
    return app


def ensure_gate(wsgi_app, preferred: int = GATE_PORT) -> int:
    """Start the listener once per process and return its port. Raises OSError when no port near ``preferred`` is free."""
    global _SERVER, _PORT
    from werkzeug.serving import WSGIRequestHandler, make_server

    class _Quiet(WSGIRequestHandler):
        def log_request(self, *args, **kwargs):      # one alert a minute per symbol would drown the console
            pass

    with _LOCK:
        if _SERVER is not None:
            return _PORT
        last: Exception = OSError("no free port")
        for port in range(preferred, preferred + 20):
            try:
                server = make_server("127.0.0.1", port, gated(wsgi_app), threaded=True, request_handler=_Quiet)
            except (OSError, SystemExit) as exc:      # werkzeug exits rather than raising when the port is taken
                last = exc
                continue
            threading.Thread(target=server.serve_forever, daemon=True, name="t58-webhook-gate").start()
            _SERVER, _PORT = server, server.server_port
            return _PORT
        raise OSError(f"Could not open a local port for TradingView alerts: {last}")


def stop_gate() -> None:
    global _SERVER, _PORT
    with _LOCK:
        server, _SERVER, _PORT = _SERVER, None, None
    if server is not None:
        server.shutdown()
        server.server_close()


def port() -> Optional[int]:
    return _PORT
