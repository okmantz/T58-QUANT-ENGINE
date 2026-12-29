"""
Factory: turns a saved LiveAccount (app.live_deploy.live_settings) into
the right BrokerAdapter instance. This is the one place that needs to
know about every platform module -- everything downstream (execution_engine,
the Deploy Live routes) just gets back a BrokerAdapter and never imports
a platform-specific module directly.
"""
from __future__ import annotations

from app.live_deploy.broker_base import BrokerAdapter
from app.live_deploy.live_settings import LiveAccount, normalize_platform

PLATFORM_MT4_MT5 = "MT4/MT5"
PLATFORM_CTRADER = "cTrader"
PLATFORM_TRADOVATE = "Tradovate"
PLATFORM_TRADELOCKER = "TradeLocker"
PLATFORM_DXTRADE = "DXtrade"
PLATFORM_PROJECTX = "ProjectX"

SUPPORTED_PLATFORMS = [
    PLATFORM_MT4_MT5, PLATFORM_CTRADER, PLATFORM_TRADOVATE, PLATFORM_TRADELOCKER, PLATFORM_DXTRADE, PLATFORM_PROJECTX,
]

# Connectors that only read (balance, positions, orders, bars). Nothing can be deployed, copied or traded through them.
READ_ONLY_PLATFORMS = (PLATFORM_PROJECTX,)


def adapter_class_for(platform: str):
    """The BrokerAdapter subclass for a platform name, or None when unsupported. Nothing is constructed or
    connected, so callers (the trade-copier preflight) can read class-level capability flags
    (supports_bars, supports_broker_stops) cheaply."""
    platform = normalize_platform(platform)
    try:
        if platform == PLATFORM_MT4_MT5:
            from app.live_deploy.broker_mt5 import MT5BrokerAdapter
            return MT5BrokerAdapter
        if platform == PLATFORM_CTRADER:
            from app.live_deploy.broker_ctrader import CTraderBrokerAdapter
            return CTraderBrokerAdapter
        if platform == PLATFORM_TRADOVATE:
            from app.live_deploy.broker_tradovate import TradovateBrokerAdapter
            return TradovateBrokerAdapter
        if platform == PLATFORM_TRADELOCKER:
            from app.live_deploy.broker_tradelocker import TradeLockerBrokerAdapter
            return TradeLockerBrokerAdapter
        if platform == PLATFORM_DXTRADE:
            from app.live_deploy.broker_dxtrade import DXtradeBrokerAdapter
            return DXtradeBrokerAdapter
        if platform == PLATFORM_PROJECTX:
            from app.live_deploy.broker_projectx import ProjectXBrokerAdapter
            return ProjectXBrokerAdapter
    except Exception:  # noqa: BLE001 -- a missing optional dependency means "not available here"
        return None
    return None


def _parse_symbol_overrides(raw) -> dict:
    """``"NQ=NQZ6, ES=ESZ6"`` (or a dict) -> {"NQ": "NQZ6", "ES": "ESZ6"}: pin a contract month instead of the automatic front month."""
    if isinstance(raw, dict):
        return {str(k).strip().upper(): str(v).strip().upper() for k, v in raw.items() if str(v).strip()}
    out: dict = {}
    for part in str(raw or "").replace(";", ",").split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            if k.strip() and v.strip():
                out[k.strip().upper()] = v.strip().upper()
    return out


_ORDER_METHODS = ("place_market_order", "place_limit_order", "place_stop_order", "place_order", "close_position", "modify_order",
                  "modify_position_stops", "cancel_order")


def apply_automation_ban(adapter, reason: str):
    """Make every order-sending method of this adapter refuse. Reading (balance, positions, bars) still works.

    This is the last line of defence behind the page-level checks: whatever code path built the adapter, an account at a firm that bans
    automation cannot be sent an order through it."""
    from app.live_deploy.broker_base import OrderResult

    def refuse(*_a, **_k):
        return OrderResult(False, reason)

    for name in _ORDER_METHODS:
        setattr(adapter, name, refuse)
    adapter.close_all = lambda *_a, **_k: [OrderResult(False, reason)]
    adapter.cancel_all_orders = lambda *_a, **_k: 0
    adapter.place_protective_orders = lambda *_a, **_k: (OrderResult(False, reason), OrderResult(False, reason))
    adapter.automation_ban = reason
    return adapter


def build_adapter(account: LiveAccount) -> BrokerAdapter:
    """A connector for ``account``; its order methods are disabled when the account's firm bans automation (see ``apply_automation_ban``)."""
    from app.prop.automation_policy import ban_reason
    adapter = _build_adapter(account)
    reason = ban_reason(account)
    return apply_automation_ban(adapter, reason) if reason else adapter


def _build_adapter(account: LiveAccount) -> BrokerAdapter:
    """Raises ValueError for an unknown/unsupported platform string, or
    KeyError-style ValueError if a platform-specific required field is
    missing from account.extra_credentials -- both are meant to surface
    as a clear form-validation-style error in the Deploy Live UI, not a
    traceback."""
    platform = normalize_platform(account.platform)

    if platform == PLATFORM_MT4_MT5:
        from app.live_deploy.broker_mt5 import MT5BrokerAdapter
        return MT5BrokerAdapter(
            login=account.login, password=account.password,
            server=account.server, terminal_path=account.terminal_path,
        )

    extra = account.extra_credentials or {}

    if platform == PLATFORM_CTRADER:
        from app.live_deploy.broker_ctrader import CTraderBrokerAdapter
        _require(extra, ["client_id", "client_secret", "refresh_token", "ctid_trader_account_id"], platform)
        return CTraderBrokerAdapter(
            client_id=extra["client_id"], client_secret=extra["client_secret"],
            refresh_token=extra["refresh_token"],
            ctid_trader_account_id=int(extra["ctid_trader_account_id"]),
            host=extra.get("host", "demo"),
        )

    if platform == PLATFORM_TRADOVATE:
        from app.live_deploy.broker_tradovate import TradovateBrokerAdapter
        _require(extra, ["app_id", "app_secret", "cid", "sec"], platform)
        return TradovateBrokerAdapter(
            username=account.login, password=account.password,
            app_id=extra["app_id"], app_secret=extra["app_secret"],
            cid=extra["cid"], sec=extra["sec"],
            is_live=extra.get("is_live", "false").lower() == "true" if isinstance(extra.get("is_live"), str) else bool(extra.get("is_live")),
            account_id=(str(extra.get("account_id") or "").strip() or None),
            symbol_overrides=_parse_symbol_overrides(extra.get("symbol_overrides")),
        )

    if platform == PLATFORM_TRADELOCKER:
        from app.live_deploy.broker_tradelocker import TradeLockerBrokerAdapter
        return TradeLockerBrokerAdapter(
            email=account.login, password=account.password, server=account.server,
            is_live=extra.get("is_live", "false").lower() == "true" if isinstance(extra.get("is_live"), str) else bool(extra.get("is_live")),
            account_id=(str(extra.get("account_id") or "").strip() or None),
        )

    if platform == PLATFORM_DXTRADE:
        from app.live_deploy.broker_dxtrade import DXtradeBrokerAdapter
        _require(extra, ["base_url"], platform)
        return DXtradeBrokerAdapter(
            base_url=extra["base_url"], username=account.login, password=account.password,
            domain=extra.get("domain", "default"),
            account_id=(str(extra.get("account_id") or "").strip() or None),
        )

    if platform == PLATFORM_PROJECTX:
        from app.live_deploy.broker_projectx import ProjectXBrokerAdapter
        _require(extra, ["api_key"], platform)
        return ProjectXBrokerAdapter(username=account.login, api_key=extra["api_key"],
                                     account_id=(str(extra.get("account_id") or "").strip() or None))

    raise ValueError(f"Unsupported platform '{platform}'. Supported: {SUPPORTED_PLATFORMS}.")


def _require(extra: dict, keys: list[str], platform: str) -> None:
    missing = [k for k in keys if not extra.get(k)]
    if missing:
        raise ValueError(f"Missing required {platform} credential field(s): {', '.join(missing)}.")
