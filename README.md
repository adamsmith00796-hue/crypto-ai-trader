# Six-Dot Bot

A self-running crypto trend-following bot that trades **real money on Hyperliquid spot**: no
leverage, no shorting, 24/7 on a small cloud server, with a phone-friendly dashboard and Telegram
alerts.

Its main idea isn't a secret indicator. It's **discipline about testing**: every rule was chosen on
2021-23 prices and only kept if it also worked on 2024-26 prices it never saw. Most ideas failed
that test, and the [list of rejected ideas](#tested-and-rejected) is half the value of this repo.

> Not financial advice. Past results are not a promise of future returns. Only trade money you can
> afford to lose.

## How it trades

Once a day, on the finished daily candle (00:00 UTC), it checks the 10 coins Hyperliquid lists
for spot trading (BTC, ETH, SOL, ZEC, NEAR, HYPE, ENA, PUMP, XPL, PENGU).

**It buys a coin when five dots are green:**

| Dot | Green when |
|---|---|
| Trend | Price is above its 100-day average |
| Momentum | Price is higher than 28 days ago |
| Breakout | Price is in the upper half of at least 2 of its 20/55/100-day ranges |
| Weekly | Last week's close is above its 20-week average |
| Big coin | It's one of the 10 most-traded coins (30-day volume) that day |

**...and only while the market weather is good:** Bitcoin closes above its 200-day average.
Below that line, no new buys at all.

**Money:** one pot split across up to 3 green coins, strongest first, with Bitcoin competing like any other coin
(since 30 Oct 2026; before that it kept a fixed 30% Bitcoin core).

**It sells when:**
- 2 of Trend, Momentum and Breakout turn red, or
- a day closes below its trailing stop (2.5 x ATR below the highest close since buying), or
- a disaster stop is hit intraday (the price crashes 20% below the trailing stop).

## Track record (same rules on past prices)

1 Jan 2021 to 17 Oct 2026, $1,000 start, 0.12% fees and slippage per trade:

| | $1,000 became | Worst drop |
|---|---|---|
| **Six-Dot Bot** | **about $15,100** | **26%** |
| Just hold Bitcoin | about $2,800 | 77% |
| Bitcoin 200-day rule | about $2,700 | 64% |

| Year | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 (to Oct) |
|---|---|---|---|---|---|---|
| Bot | +164% | 0% | +98% | +45% | +26% | +58% |

144 trades, 48% winners: it loses small often and wins big occasionally.

**Treat these numbers as the best case, not the expected case.** Two things inflate them:

- **The "unseen" years aren't unseen any more.** Every rule change since October 2026 (tighter stop,
  Bitcoin 200-day filter, dropping Calm, one pot) was kept only after it also won on 2024-26. Each
  of those checks used up a little of that data, so 2024-26 now partly measures how well the rules
  were tuned, not how well they'll do.
- **The coin list is today's.** Coins that collapsed and were never listed on Hyperliquid are missing
  (survivorship bias), and coins like HYPE and ZEC are on the list partly because they did well.

`backend/backtest_check.py` reruns the same rules with higher costs, each period as its own account,
and coin lists without hindsight (see [Checking the numbers](#checking-the-numbers)). The only clean
test left is forward: **the rules are frozen from 30 Dec 2026**, and only results after that date
count. Changing a rule restarts that clock.

## Live results (honest)

Live since 27 Sep 2026 with about US$700. As of 18 Oct 2026 (last update here; the dashboard and
the morning Telegram check-in have the current figures) it's **down about 12%**, during a
falling, choppy market where the backtest itself is down about 18% over the same weeks. Trend
following makes its money in a few strong runs and gives some back in between.

## Tested and rejected

Each of these was tested the same way (chosen on 2021-23, checked on unseen 2024-26) and did
worse than the rules above:

- **Short selling** (six red dots to short): $1,000 to $559 on its own; any mix lowered returns.
- **Leverage** (2x/3x) and **perps** (funding costs about 14%/yr).
- **Small-coin breakouts ("moonshots")**: +1,272% in the 2021-23 mania, -63% to -79% since 2024.
- **Buying earlier** (intraday breakout pace): no better price, more false starts.
- **Tighter "quick profit" exits** (sell 10-15% off the peak): sold winners too early.
- **Weekly momentum rotation** and **RSI(2) dip-buying**.
- **Ensemble Donchian with volatility sizing** (Zarattini, Pagani & Barbon, 2025).
- **Fewer or more dots**: 3-4 dots meant more trades and bigger drops; 6 (with a "Calm" filter) was worse than 5.
- **freqtrade-style protections** (cooldowns, stop-loss guards).
- **Kronos** (Tsinghua's financial foundation model) as a coin picker: worse than chance out of sample.
- **Funding-rate crowding filters**: skipped the best runs.
- **A paid newsletter's trade calls**: 1 winner in 8.

See `research_notes/` and `reports/` for details.

## Safeguards

- **Trade-only key:** a Hyperliquid API ("agent") wallet that can trade but **cannot withdraw**.
- **Safety switch:** if the account falls 40% below its peak, it sells everything and stops.
- **News brake:** no new buys on days with a crisis headline about Hyperliquid or USDC, where the bot's money sits.
- **Wrong-wallet guard:** makes no new buys in an account worth more than a set limit (US$1,000), and
  only sells what the bot itself bought. Its own exits and stops still run above the limit.
- **Buy price limits:** buys only fill within 0.5% of the mid price, then 1%, then 2% on later
  checks, so thin coins don't eat the edge. Sells always accept up to 2%, so stops get out.
- **Real-cost check:** every Monday the check-in compares the slippage really paid with the 0.05%
  the backtest assumes.
- **Order rules:** never repeats the same coin and side on the same day; ignores tiny differences
  so price drift doesn't burn fees; tops up when idle cash builds up.
- **Health check:** ON TRACK / WATCH / WARNING / STOPPED, compared with the backtest.

## Alerts (Telegram)

- Every real buy and sell, and any failed order.
- Crypto posts by Donald Trump (alert only, never traded).
- Optional: price alerts when your own long-term coins return to your average buy price.

## Code map

- `backend/app/bot/strategy.py`: the dots and the buy and sell signals
- `backend/app/bot/engine.py`: sizing, stops, market-weather filter, safety switch (the same code
  runs the backtest and the live targets, so they always match)
- `backend/app/bot/live.py`: Hyperliquid execution (makes the real account hold what the rules hold)
- `backend/app/bot/data.py`: daily candles (Binance public data, Hyperliquid for HYPE)
- `backend/app/bot/service.py`: refresh loop, health check, dashboard data, trade log
- `backend/app/bot/alerts.py`, `bigposts.py`, `holdings_watch.py`, `news_brake.py`: alerts and the brake
- `frontend/src/app/page.tsx`: the dashboard (Next.js)

## Running it

```bash
# Backend (the bot)
cd backend
python -m venv venv && ./venv/bin/pip install -r requirements.txt
./venv/bin/uvicorn main:app --port 8000

# Dashboard (separate terminal)
cd frontend
npm install && npm run dev   # http://localhost:3000
```

The first start downloads price history (about a minute). Settings go in `backend/.env`
(gitignored, never commit it):

```bash
TELEGRAM_BOT_TOKEN=...        # optional, for alerts
TELEGRAM_CHAT_ID=...
HL_MODE=dry-run               # off | dry-run | testnet | live
HL_ACCOUNT_ADDRESS=0x...      # your main Hyperliquid wallet (public address)
HL_API_PRIVATE_KEY=...        # an API (agent) wallet key: can trade, cannot withdraw
```

### Checking the numbers

```bash
cd backend
./venv/bin/python backtest_check.py
```

Reads the price history the bot has already cached (no downloads, no exchange calls) and prints the
same rules at 0.12%, 0.25% and 0.40% costs, 2021-23 and 2024+ as separate accounts, BTC and ETH only,
the list without ZEC, and, once there are 10 logged orders, the bot's real costs.

Start with `HL_MODE=dry-run`: it shows the orders it would place without placing any.
`python -m app.bot.live` prints the same thing once.
