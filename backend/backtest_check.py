"""Honest backtest check: how much of the track record survives stricter tests.

Run on the server, from backend/:   ./venv/bin/python backtest_check.py
It reads only the price history the bot has already cached in data/candles/ (no downloads, no
exchange calls, no orders) and prints one table. Takes about a minute.

Why it exists. Every rule change since October 2026 (stop 3.0 -> 2.5 ATR, the Bitcoin 200-day
filter, dropping Calm, one pot instead of a Bitcoin core) was kept only if it also beat the old
version on 2024-26. Each of those checks leaks a little of the "unseen" data into the choice, so
2024-26 is no longer unseen, and the $15,100 headline is the best of many tries. The coin list is
also today's Hyperliquid list, picked with hindsight. This script shows the same rules under:

  1. higher trading costs (real slippage on thin coins is often well above 0.05%)
  2. 2021-23 and 2024+ run as separate accounts, so one great year can't carry the other
  3. coin lists without hindsight: BTC and ETH only, and the list without ZEC
  4. with real costs from the bot's own order log, once there are enough logged orders

The only clean test left is forward: results from RULES_FROZEN on, with no rule changes. If you
change a rule, that clock restarts. Log every variant you try in research_notes/, kept or not.
"""

from __future__ import annotations

import argparse
import calendar
import json
import sys
from pathlib import Path

from app.bot import engine
from app.bot.data import CANDLE_DIR

RULES_FROZEN = "2026-12-30"  # the clean forward test starts here; reset it whenever a rule changes
FEE = 0.0007  # Hyperliquid spot taker fee per side, as in engine.COST
CAPITAL = 1000.0


def ms(day: str) -> int:
    return calendar.timegm(tuple(int(x) for x in day.split("-")) + (0, 0, 0)) * 1000


def load(folder: Path) -> dict[str, list[list[float]]]:
    out = {}
    for f in sorted(folder.glob("*.json")):
        rows = json.loads(f.read_text())
        if rows:
            out[f.stem] = rows
    return out


def run(candles: dict, start: str, end: str | None = None, cost: float = 0.0012,
        coins: list[str] | None = None) -> dict:
    """The engine's own backtest, with the cost, end date and tradeable coins swapped for one run."""
    end_ms = ms(end) if end else None
    cut = {c: [r for r in rows if end_ms is None or r[0] < end_ms] for c, rows in candles.items()}
    saved = engine.COST, engine.SLEEVES
    try:
        engine.COST = cost
        engine.SLEEVES = [{**s, "coins": coins or s["coins"]} for s in saved[1]]
        prep = engine.prepare(cut)
        acct = engine.run_account(prep, ms(start), CAPITAL)
    finally:
        engine.COST, engine.SLEEVES = saved
    st = engine.stats(acct["curve"], acct["trades"])
    hold = engine.hold(prep, "BTC", ms(start), CAPITAL)
    st["btc_end"] = hold[-1][1] if hold else None
    return st


def real_cost() -> float | None:
    """Fee plus the average slippage the live bot has really paid (needs logged orders with a mid)."""
    try:
        from app.bot import live
        c = live.realised_costs()
    except Exception:  # no order log here: skip the line
        return None
    return FEE + max(c["avg_pct"], 0) / 100 if c and c["orders"] >= 10 else None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--candles", type=Path, default=CANDLE_DIR, help="folder of cached daily candles")
    args = ap.parse_args()
    candles = load(args.candles)
    if "BTC" not in candles:
        sys.exit(f"No cached candles in {args.candles}: start the bot once so it downloads them.")
    allc = engine.TRADEABLE
    rows = [
        ("As in the README (0.12% a side)", dict(start="2021-01-01")),
        ("Costs 0.25% a side", dict(start="2021-01-01", cost=0.0025)),
        ("Costs 0.40% a side", dict(start="2021-01-01", cost=0.0040)),
        ("2021-23 only, own account", dict(start="2021-01-01", end="2024-01-01")),
        ("2024 on only, own account", dict(start="2024-01-01")),
        ("2024 on, costs 0.25%", dict(start="2024-01-01", cost=0.0025)),
        ("No hindsight: BTC and ETH only", dict(start="2021-01-01", coins=["BTC", "ETH"])),
        ("Coin list without ZEC", dict(start="2021-01-01", coins=[c for c in allc if c != "ZEC"])),
    ]
    rc = real_cost()
    if rc:
        rows.append((f"Real costs from the order log ({rc:.2%})", dict(start="2021-01-01", cost=rc)))
    print(f"$1,000 start. Bitcoin's 200-day filter, stops and coin list as in the live bot.\n")
    print(f"{'Test':<40} {'$1,000 became':>14} {'Worst drop':>11} {'Trades':>7} {'Hold BTC':>10}")
    for label, kw in rows:
        s = run(candles, **kw)
        if not s:
            print(f"{label:<40} {'no data':>14}")
            continue
        btc = f"${s['btc_end']:,.0f}" if s.get("btc_end") else "-"
        print(f"{label:<40} {'$' + format(s['end'], ',.0f'):>14} {s['worst_drop_pct']:>10.0f}% "
              f"{s.get('trades', 0):>7} {btc:>10}")
    print(f"\nRead it as a range, not a promise. The coin list still only holds coins that exist today"
          f"\n(survivorship), so even the strict rows lean optimistic. The clean test is the live and"
          f"\npaper record from {RULES_FROZEN}, with no rule changes since.")


if __name__ == "__main__":
    main()
