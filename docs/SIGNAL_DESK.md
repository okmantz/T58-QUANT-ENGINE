# Signal Desk: using the bots on firms that ban bots

Alpha Futures, Apex, Take Profit Trader, Leeloo and Top One Futures ban automated order placement. T58 sends them no orders.
The bot works out the trade, you place it yourself, and your fills are tracked.

## Setup (once)

1. **Phone**: open Workspace > Mobile Access on the computer and follow it (Tailscale). Turn on HTTPS there, then install the app on the phone.
2. **Alerts**: add Telegram, Discord or email under Account settings > notifications, so a ticket reaches you with the page closed.
3. **Public address**: open Deploy > Webhook Relay and start the tunnel (TradingView has to reach your computer).
4. **Price feed**: Signal Desk > Price feed. In TradingView, on a 1-minute chart of MNQ1!, MES1! and MGC1!, create an alert with
   "Once Per Bar Close", paste the webhook URL and the alert message. Needs a TradingView plan with webhooks and real-time CME data.
5. **History**: export chart data from TradingView (1-minute, and daily) and upload it under "Warm-up history". A strategy stays idle until it
   has at least 60% of the history it was tested with. The long ones need 200 days (gold) and 500 days (Context Drive Long) of daily bars.
6. **Each account**: Put the bot on the desk, pick the plan, type the balance and loss floor from your firm's dashboard, press Start.

## Each trade

- A ticket shows side, size, entry, the worst price worth chasing, stop and target. Place it with a bracket in your platform.
- Tap **I am in** with your fill price. When the ticket says **GET OUT**, close it and log the exit (or type the P&L the platform shows).
- Did not take it? Press **I did not take it**, so the account and the statistics stay true.
- If the balance drifts from the firm's dashboard, press **Match my account**.

## Limits

- The public tunnel address only accepts TradingView alerts. The app's pages are not reachable through it; use Tailscale on your phone.
- The tunnel address changes each time you restart it. Paste the new URL into your three alerts.
- The computer must be on, awake and running T58 while the market is open.
- A ticket you never answer is counted at the model's price and labelled "model (unconfirmed)".
- Tickets are meant to be placed by you. Do not script or auto-click them: that is automation, and the firm bans it.
- Learning only reduces size (after 12 or more real trades of a strategy lose on average) and allows for your entry slippage. It never
  raises size or rewrites a strategy.
