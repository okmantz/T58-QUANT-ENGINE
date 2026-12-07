"""One answer to "may a program send orders to this firm?", used by every path that can place an order.

The firm facts live in ``app.prop.firm_registry``. A firm marked NOT_ALLOWED there bans automation outright, so nothing in this app sends it an
automated order: not the Trading Bots page, not a restart resuming a bot, not a copy-trading follower, not Deploy Live. There is no override and
no "I have permission" tick box: the account is the thing at risk. For those firms the bots run on the SIGNAL DESK instead (app/bots/signal_desk.py):
they work out the trade, a person places it, and the fills the person typed in are what gets tracked.

Firms marked CONDITIONAL / UNVERIFIED keep the existing acknowledgement step (app.live_deploy.connect_flow.preflight_checklist).
"""
from __future__ import annotations

import re
from typing import Optional

from app.prop.firm_registry import FIRM_REGISTRY

BANNED = "NOT_ALLOWED"


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower().replace("%", ""))


def _banned_firms() -> dict:
    return {name: p for name, p in FIRM_REGISTRY.items() if p.get("algo") == BANNED}


def banned_firm(*names: str) -> Optional[str]:
    """The banned firm any of ``names`` refers to (a firm name, a nickname like "Alpha 50K #2", a server name), else None.

    Matches on the firm's distinctive words so a hand-typed "Alpha futures" or "apex" is caught, without catching "TopOne Trader"
    (the CFD brand, which is a different firm from Top One Futures)."""
    aliases = {
        "alphafutures": "Alpha Futures", "alphatrader": "Alpha Futures", "alphacapitalfutures": "Alpha Futures",
        "apextraderfunding": "Apex Trader Funding", "apextrader": "Apex Trader Funding",
        "takeprofittrader": "Take Profit Trader",
        "leelootrading": "Leeloo Trading", "leeloo": "Leeloo Trading",
        "toponefutures": "Top One Futures",
    }
    banned = _banned_firms()
    for raw in names:
        n = _norm(raw)
        if not n:
            continue
        for key, firm in aliases.items():
            if key in n and firm in banned:
                return firm
        for word, firm in (("alpha", "Alpha Futures"), ("apex", "Apex Trader Funding")):
            if re.search(rf"(?<![a-z]){word}(?![a-z])", str(raw).lower()) and firm in banned:
                return firm
    return None


def firm_of_preset(preset_key: str) -> str:
    if not preset_key:
        return ""
    try:
        from app.prop.presets import get_preset
        return str(get_preset(preset_key).firm)
    except Exception:  # noqa: BLE001 -- an unknown key names no firm
        return ""


def ban_reason(account=None, *, preset_key: str = "", firm_name: str = "") -> Optional[str]:
    """Why automated orders must not be sent, or None when nothing here bans them.

    ``account`` is a saved ``LiveAccount`` (firm name, nickname and server are all checked, because a mis-picked firm drop-down must not
    open the gate); ``preset_key`` is the rule set chosen for the bot or deploy."""
    names = [firm_name, firm_of_preset(preset_key)]
    if account is not None:
        names += [getattr(account, "firm_name", ""), getattr(account, "nickname", ""), getattr(account, "server", "")]
    firm = banned_firm(*names)
    if firm is None:
        return None
    return (f"{firm} bans bots and automated order placement, so T58 will not send this account any order. "
            f"Switch the bot to the Signal desk: it gives you each trade, you place it yourself, and your fills are tracked here and on your phone.")


def account_ban_reason(account_id: str, *, preset_key: str = "") -> Optional[str]:
    """``ban_reason`` for a saved account id (used where only the id is at hand)."""
    acct = None
    try:
        from app.live_deploy.live_settings import load_accounts
        acct = next((a for a in load_accounts() if a.id == account_id), None)
    except Exception:  # noqa: BLE001
        acct = None
    return ban_reason(acct, preset_key=preset_key)
