# Signal Desk: using the bots on firms that ban bots

Alpha Futures, Apex, Take Profit Trader, Leeloo and Top One Futures ban automated order placement. T58 sends them no orders.
The bot works out the trade, you place it yourself, and your fills are tracked.

## Try it with no setup

Signal Desk > put a bot on the desk > **Start**. With no price feed yet it offers **Practice mode**: free CME data about 10 minutes late.
Practice tickets are labelled, send no phone alerts and are kept out of the journal and the learning. **Do not trade them.**
The free source is unofficial and can refuse or change; TradingView alerts (below) are the live feed.

## Setup (once)

1. **Phone**: open Account settings > Mobile Access on the computer and follow it (Tailscale). Turn on HTTPS there, then install the app on the phone.
2. **Alerts**: add Telegram, Discord or email under Account settings > notifications, so a ticket reaches you with the page closed.
3. **Public address**: open Deploy > Webhook Relay and start the tunnel (TradingView has to reach your computer).
4. **Price feed**: Signal Desk > Price feed. In TradingView, on a 1-minute chart of MNQ1!, MES1! and MGC1!, create an alert with
   "Once Per Bar Close", paste the webhook URL and the alert message. Needs a TradingView plan with webhooks and real-time CME data.
5. **History**: press **Load history automatically** (free: two years of daily and hourly bars, about four weeks of 1-minute bars), or export chart data from
   TradingView and upload it under "Warm-up history". Start Trading loads it for you. A strategy stays idle until it has the history it needs to give the
   same signals as its backtest; the Live page names each one that is waiting.
   **The gold strategy (Prior-day break GC) waits for about 134 full days of 1-minute bars.** It ranks today's volatility against 120 sessions, and
   history rebuilt from hourly bars made it trade days the backtest skips. Your TradingView alerts build that history up over roughly seven months.
6. **Each account**: Put the bot on the desk, pick the plan, type the balance and loss floor from your firm's dashboard, press Start.

## Each trade

- A waiting ticket says **Still good**, **Too late, skip it** or **Do not enter**, from the newest price.
- A gold **ACT NOW** bar appears on every T58 page while a ticket waits.
- **Set platform link** adds an "Open my platform" button. T58 stores only the web address, never your login. **Keep screen on** stops a phone sleeping.

- A ticket shows side, size, entry, the worst price worth chasing, stop and target. Place it with a bracket in your platform.
- Tap **I am in** with your fill price. When the ticket says **GET OUT**, close it and log the exit (or type the P&L the platform shows).
- Did not take it? Press **I did not take it**, so the account and the statistics stay true.
- If the balance drifts from the firm's dashboard, press **Match my account**.

## Automatic, signals, or both (per bot)

| You want | Do this |
| --- | --- |
| Automatic orders (firms that allow bots) | Trading Bots > Settings > Where it trades: your broker account |
| Automatic orders plus a message on each entry and exit | The same, and tick **Also message me** |
| Signals you place yourself | Put the bot on the Signal Desk |
| One bot automatic and also by hand elsewhere | Duplicate the bot: one copy on the broker account, one on the desk |

## Limits

- The public tunnel address only accepts TradingView alerts. The app's pages are not reachable through it; use Tailscale on your phone.
- With **No install** the tunnel address changes every few hours; with the others it changes on restart (Tailscale Funnel keeps one). When it changes, paste
  the new URL into your three alerts, or no prices arrive.
- The computer must be on, awake and running T58 while the market is open.
- A ticket you never answer is counted at the model's price and labelled "model (unconfirmed)".
- Tickets are meant to be placed by you. Do not script or auto-click them: that is automation, and the firm bans it.
- Learning only reduces size (after 12 or more real trades of a strategy lose on average) and allows for your entry slippage. It never
  raises size or rewrites a strategy.
