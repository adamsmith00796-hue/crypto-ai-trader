"""News brake: pause NEW buys for the day when a crisis headline hits where this bot's money sits:
Hyperliquid (the exchange) or USDC (its cash).

It never forces a sale and never buys, it only skips a day of new entries. Until 30 Dec 2026 any two
crypto crisis headlines tripped it, and it was on for 56% of days (27 Sep to 29 Dec), mostly over old
or unrelated hacks. Replaying that pattern on past prices cut the unseen 2024+ return from +169% to a
median of +88%, and was worse in 98% of 47 shifted replays. Braked days are remembered in
backend/data/news_brake.json so the paper account replays the same way every time.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import datetime

from ..news import get_news
from .data import DATA_DIR

BRAKE_FILE = DATA_DIR / "news_brake.json"
# When each day's brake switched on. Without it the brake reached back to the start of its day and
# undid that morning's hourly buys: on 30 Oct 2026 (AEDT) HYPE and ZEC were sold 2 hours after buying.
BRAKE_TIMES_FILE = DATA_DIR / "news_brake_times.json"
MIN_HEADLINES = 1  # one is enough: the headline has to be about our own exchange or cash
DAY_MS = 86_400_000

CRISIS = re.compile(
    r"\b(hack(ed|er|ers)?|exploit(ed)?|drain(ed)?|stolen|insolven\w*|bankrupt\w*|collapse[sd]?|"
    r"depeg(ged|s)?|de-peg\w*|(halts?|suspends?|freezes?|pauses?) withdrawals?|ponzi|"
    r"crash(es|ed)? \d+%|plunges? \d+%|liquidations? (top|hit|surge)\w*)\b",
    re.IGNORECASE,
)
VENUE = re.compile(r"\bhyper(liquid|core|evm|unit)\b", re.IGNORECASE)
# USDC needs its own words: "hackers drain $3M in USDC" says nothing about USDC itself
CASH = re.compile(r"\b(usdc|circle)\b.*\b(depeg\w*|de-peg\w*|loses? (its )?peg|insolven\w*|bankrupt\w*|"
                  r"(halts?|suspends?|freezes?|pauses?) (redemptions?|withdrawals?))\b", re.IGNORECASE)
# Follow-up stories about an old event (lawsuits, arrests, sentencing) and names that merely contain
# a crisis word don't count: on 26 Sep 2026 "Hack VC" and a lawsuit over an old exploit falsely tripped it.
IGNORE = re.compile(
    r"\bhack vc\b|\bsue[sd]?\b|lawsuit|\bcourt\b|\btrial\b|sentenc\w*|arrest\w*|\bcharged\b|indict\w*|"
    r"\bextradit\w*|\byears? (ago|later)\b|anniversary",
    re.IGNORECASE,
)


def is_crisis(title: str) -> bool:
    """A crisis at the bot's own exchange or in its cash, not just anywhere in crypto."""
    if IGNORE.search(title):
        return False
    return bool(CASH.search(title) or (VENUE.search(title) and CRISIS.search(title)))


def load() -> dict[str, list[str]]:
    """{day_start_ms (as str): [headlines that triggered it]}."""
    return json.loads(BRAKE_FILE.read_text()) if BRAKE_FILE.exists() else {}


def brake_days() -> dict[int, int]:
    """{day_start_ms: ms the brake switched on}. Days from before the times were kept count from midnight."""
    times = json.loads(BRAKE_TIMES_FILE.read_text()) if BRAKE_TIMES_FILE.exists() else {}
    return {int(k): int(times.get(k, k)) for k in load()}


def check() -> dict:
    """Scan the latest headlines. If the brake triggers, record today (UTC day) as a no-buy day."""
    try:
        items = asyncio.run(get_news(limit_per_source=30))
    except Exception:
        items = []
    cutoff = time.time() - 86_400
    hits = []
    for n in items:
        pub = n.get("published")
        title = n["title"]
        if pub and datetime.fromisoformat(pub).timestamp() >= cutoff and is_crisis(title):
            hits.append(title)
    today = int(time.time() * 1000) // DAY_MS * DAY_MS
    days = load()
    if len(hits) >= MIN_HEADLINES and str(today) not in days:
        days[str(today)] = hits[:5]
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        BRAKE_FILE.write_text(json.dumps(days, indent=1))
        times = json.loads(BRAKE_TIMES_FILE.read_text()) if BRAKE_TIMES_FILE.exists() else {}
        times[str(today)] = int(time.time() * 1000)
        BRAKE_TIMES_FILE.write_text(json.dumps(times, indent=1))
    on = str(today) in days
    return {"on": on, "headlines": days.get(str(today), hits[:5]), "crisis_headlines_24h": len(hits)}
