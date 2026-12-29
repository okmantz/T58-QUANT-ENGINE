"""
A curated, informational reference list of prop firms and which trading
platform(s) each is known to use -- so the Deploy Live tab can show a
dropdown with a sensible starting point instead of a blank text field.

This is NOT a live directory and nothing here is fetched from the firms
themselves -- server names, exact platform lineups, and which firms are
even still operating all change over time (one well-known firm, for
example, shut down with little warning in February 2026). Always confirm
the exact server name from your own account-issued email or firm
dashboard before connecting; the `notes` field flags anything more
important than that to know up front.

UPDATED: this app's live connectors now cover five platform families
instead of one -- MT4/MT5 (app.live_deploy.broker_mt5, wrapping the
existing app.forward_test.mt5_connector), cTrader Open API
(broker_ctrader.py), Tradovate (broker_tradovate.py, the futures-prop-firm
gap this list used to flag as entirely unaddressed), TradeLocker
(broker_tradelocker.py), and DXtrade (broker_dxtrade.py). See each
adapter module's own docstring for its setup steps and, importantly, its
honesty note: none of the four new adapters have been exercised against a
live account by anyone on this project yet, unlike the MT5 path which the
Forward Test tab already runs routinely against demo accounts. Rithmic
and NinjaTrader are still NOT connectable -- both require either a
proprietary desktop plugin architecture (NinjaTrader) or a licensed data
agreement with Rithmic that isn't obtainable as a simple free API
registration the way cTrader/Tradovate/TradeLocker/DXtrade are, so they
were left out of this pass rather than shipped half-working.
"""
from __future__ import annotations

from dataclasses import dataclass, field

_CONNECTABLE_PLATFORMS = {"MT4", "MT5", "cTrader", "DXtrade", "TradeLocker", "Tradovate", "TopStepX / ProjectX"}


@dataclass
class PropFirm:
    name: str
    platforms: list[str]          # what this firm offers; connectable ones are in _CONNECTABLE_PLATFORMS
    asset_focus: str              # "Forex/CFD", "Futures", etc. -- informational
    notes: str = ""

    @property
    def connectable_today(self) -> bool:
        """True if at least one listed platform has a working adapter.

        Derived from `platforms` rather than a hand-set field so this can
        never drift out of sync with `_CONNECTABLE_PLATFORMS` again the
        next time a new broker adapter ships (see the bug this fixed:
        every entry below used to hardcode `True` as a literal, which
        silently stayed right by luck rather than by construction, and
        the unit tests were the only thing actually checking the two
        stayed consistent -- until this list's own connectable-platform
        set was quietly correct while the tests still assumed the old
        MT4/MT5-only world)."""
        return any(is_platform_connectable(p) for p in self.platforms)


PROP_FIRMS: list[PropFirm] = [
    PropFirm(
        "FTMO", ["MT4", "MT5", "cTrader", "DXtrade"], "Forex/CFD",
        "MT4/MT5 accounts use the mature, demo-tested connector. cTrader and DXtrade accounts "
        "now have a connector too, but it's untested against a live account -- run it against "
        "FTMO's demo/free trial first.",
    ),
    PropFirm(
        "FundedNext", ["MT5", "cTrader", "TradeLocker"], "Forex/CFD",
        "MT5 uses the mature connector. cTrader/TradeLocker accounts now have a connector, "
        "untested against a live account -- verify against FundedNext's own demo first.",
    ),
    PropFirm(
        "The5%ers", ["MT5", "DXtrade"], "Forex/CFD",
        "MT5 uses the mature connector. Some newer The5%ers account tiers use DXtrade, which "
        "now has a connector -- untested against a live account, and DXtrade is white-labeled "
        "per firm, so confirm the exact API host from your own dashboard first.",
    ),
    PropFirm(
        "E8 Markets", ["MT5", "cTrader"], "Forex/CFD",
        "MT5 uses the mature connector; cTrader now has a connector (untested against a live account).",
    ),
    PropFirm(
        "Blue Guardian", ["MT4", "MT5"], "Forex/CFD",
        "MT4/MT5 accounts work with the mature connector.",
    ),
    PropFirm(
        "Alpha Futures", ["AlphaTrader", "TradingView", "WealthCharts", "Quantower", "DeepChart"], "Futures",
        "!! Alpha bans bots, AI and automated order placement on every account type, so T58 sends it no orders. Use Trading Bots -> "
        "Signal desk: the bots give you each trade, you place it yourself in your Alpha platform and log the fill. None of Alpha's "
        "current platforms has a connector here (Alpha ended its NinjaTrader / Tradovate connection in July 2026).",
    ),
    PropFirm(
        "Apex Trader Funding", ["Tradovate", "Rithmic", "NinjaTrader", "TradingView"], "Futures",
        "!! Tradovate gives prop accounts no API access, so the Tradovate adapter cannot connect one. "
        "!! Apex's own prohibited-activities page (checked "
        "2026-10-05) says NO automation or algorithm usage is allowed, so T58 sends Apex accounts no orders. "
        "Use Trading Bots -> Signal desk and place the trades yourself.",
    ),
    PropFirm(
        "Lucid Trading", ["Tradovate", "Rithmic", "NinjaTrader", "TradingView"], "Futures",
        "!! The direct Tradovate connector will NOT work on a Lucid account: Tradovate says prop firm and evaluation accounts "
        "are not eligible for API access (checked 2026-12-22). For automated orders connect TradersPost (Settings -> TradersPost, "
        "added 2026-12-23), or use Trading Bots -> Signal desk and place the trades yourself. "
        "Lucid's help centre (checked 2026-10-05) permits automated systems that do not exploit the "
        "platform; HFT, latency arbitrage and hedge arbitrage are prohibited.",
    ),
    PropFirm(
        "Topstep", ["TopStepX / ProjectX", "NinjaTrader", "Tradovate", "Rithmic"], "Futures",
        "TopstepX connects here with your user name and API key (a paid Topstep API subscription) for VIEWING ONLY: balances, "
        "positions, orders and prices. T58 sends it no orders, so use the Signal desk to place trades. Tradovate gives prop accounts "
        "no API access. Topstep does not allow API use from a VPS and does not offer it on Live Funded accounts -- check its current rules.",
    ),
    PropFirm(
        "MyFundedFutures", ["Tradovate", "Rithmic", "NinjaTrader"], "Futures",
        "!! Tradovate gives prop accounts no API access, so the Tradovate adapter cannot connect one: use the Signal desk. "
        "Reversed an earlier ban on automated trading in mid-2025 -- check current rules before "
        "assuming any given automation is still allowed. Rithmic/NinjaTrader accounts are still NOT connectable.",
    ),
    PropFirm(
        "Other / not listed", ["MT4", "MT5", "cTrader", "Tradovate", "TradeLocker", "DXtrade", "TopStepX / ProjectX", "Other"], "Unknown",
        "Pick this and select the matching platform if your firm isn't listed here -- the "
        "connection works the same way regardless of firm name as long as the platform matches. "
        "If your firm uses Rithmic or NinjaTrader specifically, it isn't connectable yet.",
    ),
]


def find(name: str) -> PropFirm | None:
    return next((f for f in PROP_FIRMS if f.name == name), None)


def is_platform_connectable(platform: str) -> bool:
    return platform in _CONNECTABLE_PLATFORMS
