"""Plain-English status: why the bot isn't in a trade, a daily Telegram check-in, and an alert when
the live side reports an error. So problems reach Adam without him having to spot them."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime

from . import alerts
from .data import DATA_DIR

CHECKIN_FILE = DATA_DIR / "checkin.json"
CHECKIN_HOUR = 9  # Sydney time
WEEK_GAP = 5.0  # percentage points between the real account and the tests that is worth a look
# Jobs only Adam can do, added to the 9am check-in on these Sydney dates. Delete once done.
REMINDERS = [
    (("2027-03-03", "2027-03-10", "2027-03-17", "2027-03-22", "2027-03-24", "2027-03-25"),
     "🔑 REMINDER, two jobs before 25 March. 1) New Hyperliquid trading key: the current one expires 26 March and "
     "without it the bot can't buy, sell or use its stops. 2) Tailscale: turn off key expiry for crypto-bot (sign in "
     "with Google) or the dashboard stops opening. Message Claude and it will walk you through both."),
]
log = logging.getLogger(__name__)


def why_waiting(state: dict) -> str | None:
    """One line on what's stopping a buy, or None while the bot holds a coin."""
    live = state.get("live") or {}
    if any(v >= 1 for v in (live.get("holdings") or {}).values()):
        return None
    if live.get("halted"):
        return f"Safety switch tripped on {live['halted']}: trading is stopped."
    scan = state.get("scanner") or []
    if not scan:
        return "Waiting for price data."
    labels = {d["key"]: d["label"] for d in state.get("dots") or []}
    best = max(s["green"] for s in scan)
    top = [s for s in scan if s["green"] == best]
    coins = ", ".join(s["coin"] for s in top[:3]) + (" and others" if len(top) > 3 else "")
    brake = (state.get("news_brake") or {}).get("on")
    weather = (state.get("market") or {}).get("btc_above_200") is False
    blocks = [t for t, on in (("the news brake is on", brake), ("Bitcoin is below its 200-day average", weather)) if on]
    if best >= len(labels) and labels:
        return f"{coins} on all {best} dots, " + (f"but {' and '.join(blocks)}, so no buy today." if blocks else "buying at the next check.")
    missing = sorted({labels.get(k, k) for s in top for k, on in s["dots"].items() if not on})
    line = f"Waiting: best is {coins} on {best} of {len(labels)} dots (missing {', '.join(missing)})."
    return line + (f" Also {' and '.join(blocks)}." if blocks else "")


def message(state: dict) -> str:
    live = state.get("live") or {}
    held = {c: v for c, v in (live.get("holdings") or {}).items() if v >= 1}
    holding = ", ".join(f"{c} ${v:,.0f}" for c, v in held.items()) or "no coins"
    lines = [f"☀️ Bot check-in: ${live.get('equity') or 0:,.0f} (${live.get('usdc') or 0:,.0f} cash, holding {holding})"]
    if why := state.get("waiting"):
        lines.append(why)
    week = state.get("week")
    if week and datetime.now(alerts.LOCAL_TZ).weekday() == 0:  # Mondays: the weekly live-vs-test check
        gap = week["live_pct"] - week["test_pct"]
        lines.append(f"📊 Week since {week['from']}: real {week['live_pct']:+.1f}%, same rules tested {week['test_pct']:+.1f}%"
                     + (f". ⚠️ {abs(gap):.1f} points {'behind' if gap < 0 else 'ahead of'} the tests: Claude should check why."
                        if abs(gap) > WEEK_GAP else ". On track."))
    health = (state.get("health") or {}).get("verdict")
    if health:
        lines.append(f"Health: {health}")
    if live.get("error"):
        lines.append(f"⚠️ {live['error']}")
    today = datetime.now(alerts.LOCAL_TZ).date().isoformat()
    lines += [text for days, text in REMINDERS if today in days]
    return "\n".join(lines)


def notify(state: dict) -> None:
    """Send the morning check-in once a day, and each different live error once a day."""
    try:
        now = datetime.now(alerts.LOCAL_TZ)
        today = now.date().isoformat()
        sent = json.loads(CHECKIN_FILE.read_text()) if CHECKIN_FILE.exists() else {}
        changed = False
        error = (state.get("live") or {}).get("error")
        same = re.sub(r"[\d.,$]+", "#", error or "")  # prices in the text change every pass: same problem, one message
        if error and sent.get("error") != f"{today}:{same}":
            alerts.send(f"⚠️ Trading bot problem: {error}")
            sent["error"] = f"{today}:{same}"
            changed = True
        if now.hour >= CHECKIN_HOUR and sent.get("day") != today:
            alerts.send(message(state))
            sent["day"] = today
            changed = True
        if changed:
            CHECKIN_FILE.write_text(json.dumps(sent))
    except Exception as e:  # a failed message must never stop the bot
        log.warning("check-in failed: %s", type(e).__name__)
