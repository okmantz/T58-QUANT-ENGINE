# T58 Trade Engine

Runs your strategy on any candlestick chart and gives you entry, stop loss and take profit. Analysis only: it never places orders.

## Publish (GitHub Pages)
1. Put every file in the **root** of this repo (including `.nojekyll` and `.github/`) and commit to `main`.
2. Settings → Pages → Deploy from a branch → `main` / `/ (root)`.
3. Open `https://okmantz.github.io/T58-TRADE-ENGINE/`.

## Use
1. Pick instrument, timeframe and strategy.
2. For the M15 playbook, scan your **M15** chart first. This saves the bias for 2 hours.
3. Scan your **entry chart** with the **price labels visible on the right**. You get LONG / SHORT / WAIT, the Entry / SL / TP ticket, position size and the levels on your chart.
4. Check that "last price" matches your platform. If the price labels cannot be read, tap **Set prices** and tap two known levels.

Best results: candlestick chart, 60–120 candles, gridlines on, crosshair off, few drawings.

| Phone | Fastest way in |
|---|---|
| Android | The floating overlay below, or install the site and Screenshot → Share → T58 |
| iPhone | Add to Home Screen. Screenshot → Copy → Paste screenshot (iOS does not allow overlays) |
| Computer | **Watch screen live** rescans a chart window and alerts you |

## Android floating scanner (draws over any app)
1. GitHub → Actions → **Build Android APK** (runs on push, or press Run workflow).
2. Download the `T58-Engine-apk` artifact, unzip it, and install the APK.
3. Open T58 Engine → **Start floating scanner** → allow overlay, notifications and screen capture.
4. Open your chart in any app. Tap the bubble to scan, tap again to clear. Long-press for auto watch.

| Panel control | Does |
|---|---|
| **MES ▾** (top) | Change the instrument to match your chart |
| 🔔 Alert me at entry / on the breakout | Track it and turn on auto watch |
| Tracking N alerts | See every tracked setup, remove one or all |
| Strategies | Pick the one on screen; turn on 🔔 for any others you want alerts from |
| M1 … H4 | Rescan as that timeframe |
| News clear? / All layers / Area / Prices | As before |
| Test alert | Send a test to your phone (and push / email if on) |

## Each strategy draws its own indicator
The **Strategy view** (the default) draws what the active strategy reads, and **All layers** adds every layer you switched on.

| Strategy | Indicator on the chart |
|---|---|
| M15 Pro Trend Intraday | SMC Structure Suite (`tradingview/t58_smc_suite.pine`): swing levels, HH/HL/LH/LL, BOS/CHoCH, bias-aligned order blocks, FVGs, Asia/London/NY sessions, PDH/PDL/PWH/PWL with sweeps, the 50% premium/discount line and the structure dashboard (H4, M15, M5, M1) |
| Session Sweep Reversal | Sessions, session and previous-day levels with sweeps, BOS/CHoCH, zones |
| EMA Trend Pullback | 20/50/200 EMA, zones |
| Classic ORB | Opening range box, BUY ABOVE / SELL BELOW, 20/50 EMA |
| DTR Method | M30 midpoint areas, the M3 leg and its 0.50 |
| Your own strategies | Built from the rules you switched on |

Entry, stop and target are drawn whenever the strategy has a direction and a zone. When the rules are not all met yet (for example on the M15 chart, before your M1–M5 entry), they show as **WATCH LONG / WATCH SHORT**. A zone more than 6 ATR from price is shown to watch but never becomes a signal.

## Same call when you zoom or scroll (candle memory)
Earlier versions analysed only the candles on screen, so zooming in or out changed the structure, EMAs, zones and targets, and the call could flip from SHORT to LONG on the same chart. Now each scan is matched to the candles already seen for that instrument and timeframe (in real prices, so a different zoom still matches). The analysis always runs on the full remembered history, and the drawing is mapped back onto whatever part is on screen.

- Zoom in or out, or scroll back: same call, same entry, stop and target.
- New candles join the memory; closed candles are frozen.
- A different chart (no match) starts a fresh memory. **Fresh read** does the same by hand.
- If the call really changes on new candles, the card says "changed from X" and why.
- Memory needs a readable price scale. Without one the app falls back to on-screen candles and says so.

## Alerts
Any number of setups can be tracked at once, one card per strategy and instrument. You are told when price nears the entry, reaches it, hits stop or target, or leaves without you. Prices are only compared within the same instrument: if the chart on screen does not look like the selected market, alerts pause and the panel asks you to switch.

| Where | How |
|---|---|
| Phone notification | Android scanner on auto watch (or live watch on a computer), **chart on screen** |
| ntfy push and email | Same, set up under **Alerts** |
| Phone locked or another app open | TradingView: `tradingview/t58_watchlist_alerts.pine`. **Alerts → Copy my watchlist**, paste it into the script's settings, create one alert per chart |

**T58 cannot check prices it cannot see.** Use the TradingView watchlist (or `t58_orb_alerts.pine`) whenever you will not be looking at the chart, and keep a real stop order with your broker.

## Strategies
- **M15 Pro Trend Intraday**, **Session Sweep Reversal**, **EMA Trend Pullback**, plus your own.
- **MS-LSD Confirmation** (experimental): bias, internal liquidity swept, unmitigated zone that broke structure, lower-timeframe CHoCH, 1:3.
- **Classic ORB**: first break of the opening range until 11:30 ET. With **Auto** on: ES/MES 15 min and 1.5R; NQ, gold, RTY, YM 30 min and 2R; crude 09:00, 30 min. The stop must fit your risk per trade, a close has to clear the range by a little, and candle direction, weekday, volume, EMA and RSI raise the grade. Optional second-break entry.

Zone strategies now skip zones that were already revisited after price left them. Session tags add Frank sweep (01:00–02:00 ET) and lull sweep (05:00–07:00 ET); those hours are defaults, not from your playbook.

## What the research says (read before trading ORB)
- [tradingstats.net](https://tradingstats.net): on ES/NQ, 30-minute ranges break on both sides less often than 15-minute; Wednesday is the worst day.
- Zarattini, Barbon and Aziz (2024), US stocks: the plain 5-minute ORB was weak; a relative-volume filter did the work. Stocks, not futures.
- Longer after-cost studies on ES/NQ (for example tradingedgejournal.com) mostly find **no ORB variant that survives costs reliably**.

### Our own check
The engine replayed on TradingView futures candles (Aug–Dec 2026, 15-minute bars, costs included). R = multiples of the risk on a trade.

| ORB | Old settings | New settings |
|---|---|---|
| MES | 113 trades, −7.2R | 100 trades, −4.8R |
| MNQ | 74 trades, −1.9R | 4 trades, +0.3R (most ranges exceed $250 risk) |
| MGC | 107 trades, −5.8R | 45 trades, −8.7R (91 trades, −0.8R without the risk limit) |

M15 Pro (5-minute bars, 14–24 trades) lost in both versions. MS-LSD lost on MES and MNQ and gained on MGC (11–21 trades). The replay is simplified (no news filter, approximate M15 bias) and the samples are too small to prove anything either way. **Nothing here has a demonstrated edge. Forward-test on paper or sim first.**

## Knowledge base
`knowledge/` holds 2,900 entries in 9 packs. **Library → Knowledge base** searches them, and a WAIT shows **Why wait: from your playbook** with the entries for the rules that are not met. After editing a pack run `node tools/build-knowledge.js`. These are public if the repo or site is public.

## Two filters on zone strategies
- **Costs small next to the stop:** commission ($1.24 micro, $4.50 full) plus one tick of slippage each side must be at most 10% of the stop. On MES that means a stop of about 7.5 points or more, so most M1 setups are now refused. Change `MAX_COST` in `js/strategy.js`. Strategies you built yourself do not use it unless you switch the rule on.
- **A sweep must hold:** once price closes back beyond the swept level, the sweep no longer counts.

### Replay after these filters
5-minute MES, MNQ and MGC futures, about Oct–Dec 2026, costs included, all six samples added together:

| Strategy | Before | After |
|---|---|---|
| M15 Pro Trend | 109 trades, −72R | 28 trades, +7R |
| Session Sweep | 265 trades, −70R | 57 trades, +24R |
| EMA Pullback | 866 trades, −76R | 649 trades, −4R |
| MS-LSD | 89 trades, −9R | 43 trades, −1R |

**This is not evidence of an edge.** The samples are small, a few large winners carry the totals, and the two filters were chosen after looking at this same data. ORB and DTR are unchanged (DTR cannot be replayed without your macro calls). Replay your own candles with `node tools/replay.js MES candles.json`.

## DTR Method
Pick **DTR Method** under Strategies. Set the macro direction and news (your call), then take **one M3 screenshot** showing about 3 hours or more (60+ candles; 120 is better). T58 builds the M30 body-midpoint areas from that chart's own candles, estimates the H4 phase from the last 4 hours, finds the M3 displacement and waits for the 0.50 retrace with a closed confirmation candle. You can override the H4 phase or add extra midpoints under Advanced. The H4 phase is an estimate because an M3 chart cannot contain real H4 candles. M30 levels need a readable price scale. DTR alerts work only while T58 is watching the chart; there is no DTR TradingView script.

The handbook leaves some things to judgment. The app fills them with defaults you can change in `T.dtr.TUNE` (`js/dtr.js`): what counts as a meaningful M30 candle, midpoint area width, minimum displacement, stop buffer, minimum target (1R) and setup freshness.

## Resources and SMC
The **Library** tab holds the DTR, MS-LSD and M15 PDFs (in `resources/`, public if the repo is public). `tradingview/t58_smc_suite.pine` is the SMC indicator with structure and sweep alerts.

## Limits
- A screenshot has no timestamps. The newest candle is assumed to be "now", so scan fresh screenshots. Session and opening-range levels are only right if the chart has no gap between the open and the newest candle.
- Prices are measured from pixels. Confirm levels on your platform before placing an order.
- Very small axis text (desktop charts around 11px) may not be readable; use Set prices.
- History is built from what you have scanned: 200 EMA needs 200+ candles in memory; previous-day levels need 2+ days. Scroll back once to fill the memory faster.
- The Android drawing does not move frame by frame with your finger. It hides while the chart moves and redraws when it stops.
- Android stops screen capture when the phone locks. Use the TradingView watchlist script for alerts while locked.
- Line charts (the default Google Finance view) have no candles and cannot be read.
- No automatic news feed: add news days in Profile and tap "News is clear".
- Volume profile works with CSV import only.

## How the playbook is coded
| Playbook | Rule |
|---|---|
| M15 pro trend | Bias from swing structure on the M15 scan |
| Strong POI or sweep | Asia/London/NY or PDH/PDL sweep in the last 40 candles, or an order block with a BOS |
| M1 ChoCh/BOS, M1–M5 OB/FVG | Fresh aligned break (20 candles) and a live zone |
| TP at least 1:3 | Target is the highest high / lowest low of the last 150 candles |
| Execution window | 02:00–10:00 New York |
| Confluences | Premium/discount, fib 0.5/0.618/0.786, 20/50 EMA bounce. Two or more = grade A, one = B, none = C |

The lookback numbers, stop buffer (0.15 ATR, minimum stop 0.5 ATR) and target choice are engineering defaults that the playbook does not define. Change them in `js/strategy.js`.

The structure engine ports your Pine script. Lull and Frank sweeps are tagged by the time of the sweep.

## Tests
`node tests/engine.test.js && node tests/dtr.test.js && node tests/history.test.js && node tests/alerts.test.js && node tests/studies.test.js && node tests/vision.test.js && node tests/accuracy.test.js`
