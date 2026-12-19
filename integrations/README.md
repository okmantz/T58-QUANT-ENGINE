# integrations/

Two complete apps that live inside the T58 Quant Engine. They are copied here **unchanged** from their own repositories and served by
`app/web/embedded_apps.py`. In the app they are under the sidebar group **Trading Apps**.

| Folder | App | Source repo | Copied from commit | Opens at |
|---|---|---|---|---|
| `kalshi_bot/` | Kalshi Trading Bot | `okmantz/KALSHI-TRADING-BOT` | `792a0af2973220a0cff3d58fcd25984b4dba442e` | `/kalshi-bot` (full screen: `/kalshi-bot/app/`) |
| `trade_engine/` | T58 Trade Engine | `okmantz/T58-TRADE-ENGINE` | `e0b4f756577a2b69b3774f4bcb4a1be19953cfc3` | `/trade-engine` (full screen: `/trade-engine/app/`) |

## Rules

* **Do not edit the Kalshi bot here.** Change it in its own repository and copy the new tree over `kalshi_bot/`. Every page and tab is served as shipped.
* The only change made to the Trade Engine copy is the **Install** card in `trade_engine/js/app.js` (`androidInstallHtml()`): inside the Quant Engine it
  links to the Android download instead of describing how to find the build on GitHub. Re-apply it after copying a newer version.
* The whole repositories are kept (tests, CI files, Android project) because their own test suites read those files. Only the runtime files
  are served and bundled into the packaged app; see `KALSHI_ALLOW` / `TRADE_ALLOW` in `app/web/embedded_apps.py` and `EMBEDDED_APP_*` in
  `build_tools/spec_common.py`.

## What replaces the Kalshi bot's Node desktop program

The bot normally needs a small Node program (`desktop/server.mjs`) next to it for live trading. The Quant Engine does that job itself
(`app/web/embedded_apps.py`): the signed-request relay to Kalshi, encrypted account sync, the "one device trades live" lease, the phone
watch mirror, the connection info and the QR codes. The bot sees the same `window.KQE_DESKTOP` it would get from the Node program.
Browsers only allow the bot's encryption on `localhost` or an https address: use localhost on the computer, and the Tailscale https address
(Account settings, Mobile, Enable HTTPS) on a phone.

## Android (Trade Engine overlay scanner)

The Android app is a WebView wrapper with a floating-scanner overlay (`trade_engine/android/`). The `android` job in
`.github/workflows/web-cross-platform.yml` builds it (debug-signed), the packaging jobs bundle it, and on a version tag it is attached to the
release as `T58-Trade-Engine.apk`. The Quant Engine then offers it from inside the app (Trading Apps, T58 Trade Engine, Download for
Android). To use a APK you built yourself, put it at `integrations/android_apk/T58-Trade-Engine.apk` before packaging, or in the Quant Engine
data folder (`embedded_apps/`). Without any APK that button opens a page that explains where to get the file.

## Tests

* `tests/web/test_embedded_apps.py` -- routes, allow-list, traversal, the host API, packaging.
* `tests/web/test_embedded_apps_suites.py` -- runs both apps' own Node suites from this location (slow lane).
* `cd integrations/trade_engine && for f in engine dtr history alerts studies vision accuracy; do node tests/$f.test.js; done`
* `cd integrations/kalshi_bot && node tests/all.mjs`
