"""Tradovate DEMO smoke test: run this once against a demo (sim) account before a funded one.

Checks, in order, and prints PASS / FAIL for each:
  1. login and account selection
  2. front-month contract resolution for the bot's symbol
  3. 1-minute price bars over the market-data WebSocket (the thing that used to halt the bots after a minute)
  4. the long warm-up history: DAILY bars of the continuous contract (@MNQ ...); Context Drive Long needs 200+ sessions of it
  5. the other instruments Bot A trades (MES, MGC): front month + 1-minute bars
  6. the account summary (balance / net liquidation)
  7. OPTIONAL (--place): one micro market order with a broker-side stop + target, stop confirmed at the broker, then flattened

Credentials come from the environment so nothing is written to disk:
  TV_USER  TV_PASSWORD  TV_APP_ID  TV_APP_SECRET  TV_CID  TV_SEC   [TV_ACCOUNT_ID]   [TV_LIVE=1 only for a funded account: refused with --place]

    python scripts/tradovate_smoke_test.py --symbol MNQ            # read-only
    python scripts/tradovate_smoke_test.py --symbol MNQ --place    # demo only: sends 1 contract and flattens it
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _step(name: str, ok: bool, detail: str = "") -> bool:
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail else ""))
    return ok


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="MNQ")
    ap.add_argument("--also", default="MES,MGC", help="other instruments the bot trades (comma list); '' to skip")
    ap.add_argument("--place", action="store_true", help="demo only: place and flatten one contract with a bracket")
    args = ap.parse_args()
    need = ["TV_USER", "TV_PASSWORD", "TV_APP_ID", "TV_APP_SECRET", "TV_CID", "TV_SEC"]
    missing = [k for k in need if not os.environ.get(k)]
    if missing:
        print("Missing environment variables: " + ", ".join(missing))
        return 2
    live = os.environ.get("TV_LIVE", "").strip() in ("1", "true", "yes")
    if args.place and live:
        print("Refusing to place a test order on a LIVE account. Use a demo account.")
        return 2
    from app.live_deploy.broker_tradovate import TradovateBrokerAdapter
    a = TradovateBrokerAdapter(os.environ["TV_USER"], os.environ["TV_PASSWORD"], os.environ["TV_APP_ID"], os.environ["TV_APP_SECRET"],
                               os.environ["TV_CID"], os.environ["TV_SEC"], is_live=live, account_id=os.environ.get("TV_ACCOUNT_ID") or None)
    ok = True
    r = a.connect()
    ok &= _step("login", bool(r.ok), r.message)
    if not r.ok:
        return 1
    _step("market-data token", bool(a.md_access_token), "mdAccessToken received" if a.md_access_token else
          "the login returned no mdAccessToken: the price feed will try the trading token instead")
    contract = a.resolve_symbol(args.symbol)
    ok &= _step("front-month contract", contract != args.symbol or args.symbol[-1].isdigit(), f"{args.symbol} -> {contract}, tick {a.tick_size(contract)}")
    try:
        df = a.fetch_completed_bars(args.symbol, 1, 300)
        fresh = len(df) > 0 and (time.time() - df["timestamp"].iloc[-1].timestamp()) < 3 * 86400
        ok &= _step("1-minute bars", len(df) >= 50, f"{len(df)} bars, last {df['timestamp'].iloc[-1] if len(df) else 'none'}"
                    + ("" if fresh else " (market may be closed: the last bar is old)"))
    except Exception as exc:  # noqa: BLE001
        ok &= _step("1-minute bars", False, str(exc))
    from app.live_deploy.broker_tradovate import contract_root
    try:
        dd = a.fetch_completed_bars("@" + contract_root(args.symbol), 1440, 400)
        ok &= _step("daily warm-up history", len(dd) >= 210, f"@{contract_root(args.symbol)}: {len(dd)} daily bars"
                    + ("" if len(dd) >= 210 else " (Context Drive Long needs 210+; it stays flat until enough history exists)"))
    except Exception as exc:  # noqa: BLE001
        ok &= _step("daily warm-up history", False, str(exc))
    for other in [x for x in args.also.split(",") if x.strip() and x.strip().upper() != args.symbol.upper()]:
        other = other.strip().upper()
        try:
            c2 = a.resolve_symbol(other)
            d2 = a.fetch_completed_bars(other, 1, 120)
            ok &= _step(f"{other} bars", len(d2) >= 50, f"{other} -> {c2}: {len(d2)} bars")
        except Exception as exc:  # noqa: BLE001
            ok &= _step(f"{other} bars", False, str(exc))
    s = a.account_summary() or {}
    ok &= _step("account summary", bool(s), str(s))
    if args.place and ok:
        px = float(df["close"].iloc[-1])
        tick = a.tick_size(contract) or 0.25
        res = a.place_market_order(args.symbol, 1, 1, sl_price=px - 40 * tick, tp_price=px + 80 * tick)
        _step("bracket order", res.ok, f"{res.message} fill {res.price} stop {res.stop_order_id} target {res.target_order_id}")
        time.sleep(2)
        held = a.get_open_positions(contract)
        _step("stop visible at the broker", bool(held and held[0].sl > 0), f"sl={held[0].sl if held else None}")
        for p in held:
            c = a.close_position(p.ticket)
            _step("flatten", c.ok, c.message)
        _step("flat", not a.get_open_positions(contract))
    a.disconnect()
    print("ALL PASS" if ok else "SOME CHECKS FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
