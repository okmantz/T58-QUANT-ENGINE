"""Put the TradingView door back the way it was when the app starts again."""
from __future__ import annotations


def resume(wsgi_app, app_port: int) -> str:
    """Start the webhook listener, then: a Tailscale Funnel is re-asserted (same address as before); a quick tunnel's old address is
    forgotten, because it died with the last run and showing it would send TradingView nowhere. Returns what was done. Never raises."""
    try:
        from app.webhook_relay import config, gate, tunnel

        provider = config.get_tunnel_provider()
        if not provider and not config.get_public_url():
            return "nothing to resume"
        port = gate.ensure_gate(wsgi_app)
        if provider == "tailscale":
            tunnel.start(port, config.set_public_url, provider="tailscale")
            return "tailscale funnel resumed"
        if provider in ("cloudflared", "ssh"):
            config.set_public_url("")
            tunnel.start(port, config.set_public_url, provider=provider)
            return f"{provider} tunnel restarted with a new address"
        return "listener started for your own tunnel"
    except Exception as exc:  # noqa: BLE001 -- the app must start even when a tunnel cannot
        return f"tunnel not resumed: {exc}"
