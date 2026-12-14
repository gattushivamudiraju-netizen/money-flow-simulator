# Money Flow Simulator

A local dashboard that tracks **where big money appears to be flowing** in Indian large-cap stocks (NSE). It also detects **order blocks** and lets you **replay and backtest** them bar by bar.

Data comes from Yahoo Finance (free, no key, quotes may be delayed), or from Upstox automatically once you add an Upstox Analytics Token.

> For learning and research only. Nothing here is investment advice.

## Features

| Mode | What it shows |
|---|---|
| **Live money flow** | A heatmap of the watchlist (size = turnover, colour = accumulation/distribution score), net flow by sector, stocks ranked by net money flow, and a "big print" tape of unusually large volume bars. Auto-refreshes. |
| **Stock deep dive** | A candlestick chart with VWAP, order-block zones, big buy/sell markers, volume, and cumulative money flow. Includes tables of order blocks and big prints. The candle picker above the chart also offers **Day**, **Week** and **Month** candles (1, 5 and 10 years of history from Yahoo); on these, VWAP and the BUY/SELL signals are left out because they are built for one trading day. |
| **Replay & backtest** | Steps through any loaded session bar by bar (play, pause, step) with no look-ahead. Backtests an order-block retest strategy on one stock or the whole watchlist, with win rate, R multiples, profit factor and an equity curve. |

## What the signals mean

- **Money flow**: rupee turnover × close location value. A bar closing at its high counts fully as buying, and one closing at its low counts fully as selling.
- **Big print**: a bar whose volume is N× the recent median (N is set in the sidebar). This is a footprint of large orders.
- **Score (−100 … +100)**: 50% net-flow ratio + 25% price vs VWAP + 25% direction of big prints. Above +30 is *Accumulation*; below −30 is *Distribution*.
- **Order block**: the last opposite candle before a strong move (≥ X ATR) that breaks recent structure. Its status is *fresh*, *mitigated* (price came back into the zone) or *invalidated* (price closed through the zone).

## BUY / SELL signals

Signals appear as labelled **BUY ▲ / SELL ▼** markers on the charts, in a "Latest signal" column, in a live signal feed, and in a coloured banner on the deep-dive and replay pages. Each signal comes from one or more of these rules:

| Rule | BUY | SELL |
|---|---|---|
| Order block retest | Price dips into a bullish order block and closes back above it on a green candle | Price pokes into a bearish order block and closes back below it on a red candle |
| VWAP + money flow | Close crosses above VWAP while session money flow is positive and volume is above normal | Close crosses below VWAP while money flow is negative and volume is above normal |
| Big print | A big-volume bar closing near its high, above VWAP | A big-volume bar closing near its low, below VWAP |

- When two or more rules agree on the same bar, the signal is marked **Strong** (shown as `BUY+` / `SELL+` and ⭐).
- A cooldown stops the same side repeating every few bars.
- Every rule uses only past bars, so the replay mode shows signals exactly as they would have appeared live.
- Turn rules on or off and tune them under **Buy / sell signal settings** in the sidebar.

Signals are indications for study, not trading advice. Test them in replay mode before trusting them.

Public price/volume data cannot show *who* traded. These are proxies for big-player activity.

## On-demand Telegram bot (recommended)

Message your bot and it scans the market right then and replies. It only answers your own chat id.

| Command | Reply |
|---|---|
| `/scan` | Strong BUY / SELL signals right now (stocks under `ALERT_MAX_PRICE`, default ₹1,000) |
| `/scan SBIN` (or just `SBIN`) | price, bias, money flow, latest signal and nearest order blocks for one stock |
| `/top` | top money inflows and outflows |
| `/help` | list of commands |

Results are cached for 2 minutes, so repeated commands don't use up the Upstox request limit.

**Run on Render (free, works with your PC off):**
1. On render.com, sign in with GitHub, then **New → Web Service** and pick this repository.
2. Set: Language **Python 3**, Build command `pip install -r requirements-bot.txt`, Start command `python bot.py`, Instance type **Free**.
3. Add Environment Variables: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `UPSTOX_ANALYTICS_TOKEN`, `TELEGRAM_WEBHOOK_SECRET` (any random text), and `PYTHON_VERSION` = `3.11.9`.
4. Deploy. The bot registers itself with Telegram on start.

Free Render services sleep after 15 minutes without messages. The first message after that takes about a minute to answer.

**Run on your PC instead:** double-click `bot.bat`. It works while the window is open. While it runs, the Render copy doesn't get messages; restart the Render service afterwards.

## Scheduled Telegram alerts (older option)

> Note: GitHub's terms limit Actions on GitHub-hosted runners to work related to building, testing and publishing the project, so a market-scanning schedule there is not a good fit. Prefer the on-demand bot above, and disable this workflow in the Actions tab.


`alerts.py` runs on **GitHub Actions** every 5 minutes, Monday to Friday, 09:15–15:35 IST. It sends new signals to your Telegram through your own bot, using Telegram's official Bot API (free).

Default rules (change them in GitHub under Settings → Secrets and variables → Actions → **Variables**):

| Variable | Default | Meaning |
|---|---|---|
| `ALERT_STRONG_ONLY` | `true` | only Strong signals (2+ rules agree) |
| `ALERT_MAX_BUY` | `2` | max BUY alerts per day |
| `ALERT_MAX_SELL` | `2` | max SELL alerts per day |
| `ALERT_MAX_PRICE` | `1000` | only stocks priced below this (₹) |

- It scans the dashboard watchlist plus extra liquid stocks that often trade under ₹1,000 (`EXTRA_ALERT_SECTORS` in `mfs/universe.py`).
- It only uses **closed** candles, so an alert never disappears.
- It never sends the same signal twice.

**Setup**

1. In Telegram, open **@BotFather**, send `/newbot`, and choose a name and a username ending in `bot`. BotFather replies with a **token**.
2. Open your new bot in Telegram and press **START**.
3. Put `TELEGRAM_BOT_TOKEN=<token>` in `.env`, then double-click `test_telegram.bat`. It finds your chat id, saves it to `.env`, and sends you a test message.
4. In the project folder, create a folder `.github`, and inside it a folder `workflows`. Move `alerts-workflow.yml` into `.github\workflows\` and rename it to `alerts.yml`. (Skip this if `.github\workflows\alerts.yml` already exists.)
5. Create an empty **public** repository `money-flow-simulator` on GitHub, then double-click `publish.bat`.
6. In the repository, go to **Settings → Secrets and variables → Actions → New repository secret**. Add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` (the test prints the chat id).
7. Open the **Actions** tab, enable workflows if asked, choose **Telegram signal alerts**, then click **Run workflow** to check it.

**Limits:** GitHub's 5-minute schedule can run late when GitHub is busy. Scheduled workflows also pause after 60 days without a commit, so run `publish.bat` now and then.

## Setup (Windows)

1. Install **Python 3.10+** from python.org, and tick **"Add python.exe to PATH"**.
2. Double-click **`setup.bat`**. It creates `.venv`, installs the requirements and creates `.env`.
3. Double-click **`run.bat`**. The app opens at http://localhost:8501.

Manual setup (any OS):

```bash
python -m venv .venv
.venv\Scripts\activate        # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

Run the tests with `pytest -q`.

## Yahoo Finance limits

- `1m` bars: last 7 days only. `5m` / `15m`: last 60 days. The app clamps the history automatically.
- NSE quotes on Yahoo may be delayed, and the latest bar may be incomplete.
- Yahoo has no market depth (order book), so order-book imbalance needs a broker feed.

## Using Upstox data (recommended once your account is active)

The project switches from Yahoo to **Upstox** automatically when an Upstox **Analytics Token** is set. Yahoo stays as a backup for any stock Upstox doesn't return, and for any stock whose Upstox candles don't include the latest session yet (a small grey note says when that happens).

- The Analytics Token is free, read-only (it **cannot place orders**) and valid for 1 year.
- Generate it at account.upstox.com/developer/apps → **Analytics** tab. Only one token is active per account; generating a new one revokes the old one.
- **On your computer:** add `UPSTOX_ANALYTICS_TOKEN=<token>` to `.env`, then restart `run.bat`. The caption at the top of the dashboard then shows the data source as "Upstox".
- **For the Telegram alerts (GitHub):** add a repository secret `UPSTOX_ANALYTICS_TOKEN`. The workflow file must contain the line `UPSTOX_ANALYTICS_TOKEN: ${{ secrets.UPSTOX_ANALYTICS_TOKEN }}` (it is in `alerts-workflow.yml`).
- **On Streamlit Community Cloud:** add `UPSTOX_ANALYTICS_TOKEN = "<token>"` under the app's Settings → Secrets.
- `DATA_PROVIDER=yahoo-only` in `.env` forces Yahoo.

Upstox allows its market data for **your own private use only**, so keep any online copy of the dashboard private.

## Editing the watchlist

Edit `mfs/universe.py`. Use NSE symbols without the `.NS` suffix, grouped by sector.

## Project layout

```
app.py                  Streamlit dashboard
mfs/
  universe.py           watchlist + sectors
  signals.py            money flow, VWAP, relative volume, big prints, score
  order_blocks.py       order block detection + status
  simulation.py         retest backtest, stats, equity curve
  trade_signals.py      BUY / SELL signal rules
  alerting.py           alert rules, memory, Telegram sender
  telegram_bot.py       bot commands: /scan, /top, stock details
  config.py             .env loader
  providers/
    base.py             provider interface + normalize()
    yahoo.py            Yahoo Finance (default)
    upstox.py           Upstox Analytics Token data (+ Yahoo fallback)
bot.py                  on-demand Telegram bot (Render or PC)
alerts.py               scheduled Telegram alert scanner (older option)
.github/workflows/      5-minute schedule for alerts.py
tests/                  unit tests on synthetic data
```

## Publishing to GitHub

```bash
git init
git add .
git commit -m "Money Flow Simulator"
git branch -M main
git remote add origin https://github.com/<your-username>/money-flow-simulator.git
git push -u origin main
```

Check that `.env` is **not** listed by `git status` before pushing. Publishing the code is fine. Hosting a public live-data site is different: exchange and broker terms usually restrict redistributing market data, so check them first.

## License

Add a license of your choice (for example MIT) before publishing.
