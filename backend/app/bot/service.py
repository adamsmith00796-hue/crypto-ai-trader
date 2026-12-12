"""Keeps the bot's view of the market fresh and builds what the dashboard shows.

Paper trading only: no exchange keys, no real orders.
"""

from __future__ import annotations

import asyncio
import calendar
import json
import time

import csv
import io

from . import alerts, bigposts, checkin, data, engine, holdings_watch, live as live_trading, moonshot, news_brake
from .strategy import DOTS, REQUIRED, all_green, coin_signals, trend_broken

CAPITAL = 800.0  # main six-dot bot; the real plan is $800 here + $200 moonshot
MOON_CAPITAL = 200.0
BACKTEST_START_MS = 1609459200000  # 2021-01-01
REFRESH_SECONDS = 5 * 60
PAPER_FILE = data.DATA_DIR / "paper.json"
DAY_MS = 86_400_000
# Safety switch: sell everything and stop if the account falls this far below its peak. The worst
# drop in the track record is about 37%, so 40% only trips on something unusual. Restart by setting
# "safety_reset_ms" in data/paper.json to the restart day (ask Claude).
SAFETY = 0.40

# The app shows only the dots the bot actually requires (Calm stopped being one on 10 Oct 2026)
SHOWN = [d for d in DOTS if d[0] in REQUIRED]

_state: dict = {"ready": False, "message": "Downloading price history, first run takes about a minute"}


def _paper_start(latest_closed_ms: int) -> int:
    """Paper trading starts from the first day that closes after it was switched on."""
    if PAPER_FILE.exists():
        return json.loads(PAPER_FILE.read_text())["start_ms"]
    start = latest_closed_ms + DAY_MS
    data.DATA_DIR.mkdir(parents=True, exist_ok=True)
    PAPER_FILE.write_text(json.dumps({"start_ms": start, "capital": CAPITAL, "created": time.time()}))
    return start


def _rule_200(prep: dict, start_ms: int, capital: float) -> list[tuple[int, float]]:
    """Benchmark: hold Bitcoin only while yesterday's close was above its 200-day average."""
    rows = prep["coins"]["BTC"]["rows"]
    cash, units, curve = capital, 0.0, []
    for i in range(200, len(rows)):
        if rows[i][0] < start_ms:
            continue
        above = rows[i - 1][4] > sum(r[4] for r in rows[i - 200:i]) / 200
        if above and not units:
            units, cash = cash * (1 - engine.COST) / rows[i][1], 0.0
        elif not above and units:
            cash, units = units * rows[i][1] * (1 - engine.COST), 0.0
        curve.append((rows[i][0], cash + units * rows[i][4]))
    return curve


def _sample(curve: list[tuple[int, float]], every: int) -> list[list[float]]:
    pts = curve[::every]
    if curve and pts[-1] != curve[-1]:
        pts.append(curve[-1])
    return [[t, round(v, 2)] for t, v in pts]


def _window(curve: list[tuple[int, float]], days: int) -> float | None:
    if len(curve) <= days:
        return None
    return (curve[-1][1] / curve[-1 - days][1] - 1) * 100


def _moon_start(latest_closed_ms: int) -> int:
    """The moonshot paper pot starts from the day it was switched on (27 Sep 2026)."""
    settings = json.loads(PAPER_FILE.read_text())
    if "moonshot_start_ms" not in settings:
        settings["moonshot_start_ms"] = latest_closed_ms + DAY_MS
        PAPER_FILE.write_text(json.dumps(settings))
    return settings["moonshot_start_ms"]


def _paper_settings() -> dict:
    return json.loads(PAPER_FILE.read_text()) if PAPER_FILE.exists() else {}


def _health(paper: dict | None, bt: dict, hold_btc: list, bt_stats: dict) -> dict:
    """Is the bot behaving like it did in testing? Re-checked on every refresh with the latest prices."""
    bot_6m, btc_6m = _window(bt["curve"], 182), _window(hold_btc, 182)
    drop_now = 0.0
    if paper and paper["curve"]:
        peak = max(v for _, v in paper["curve"])
        drop_now = (1 - paper["curve"][-1][1] / peak) * 100
    worst = bt_stats["worst_drop_pct"]
    if paper and paper.get("halted"):
        verdict, note = "STOPPED", f"Safety switch tripped on {paper['halted']}: everything sold, trading paused"
    elif drop_now > worst:
        verdict, note = "WARNING", f"Down {drop_now:.0f}% from its peak, worse than anything in testing ({worst:.0f}%)"
    elif bot_6m is not None and btc_6m is not None and bot_6m < btc_6m - 10:
        verdict, note = "WATCH", f"Trailing just holding Bitcoin over 6 months ({bot_6m:+.0f}% vs {btc_6m:+.0f}%)"
    else:
        verdict, note = "ON TRACK", "Behaving within its tested range"
    return {"verdict": verdict, "note": note, "drop_now_pct": drop_now, "worst_tested_pct": worst,
            "safety_limit_pct": SAFETY * 100, "bot_6m_pct": bot_6m, "btc_6m_pct": btc_6m}


_prep: dict | None = None  # last prepared market data, reused by live trading
_bt_curve: list = []  # the full backtest curve, to compare with the real account


def _week(live: dict) -> dict | None:
    """The real account against the same rules over the last 7 days, from the daily equity snapshots."""
    snaps = json.loads(live_trading.EQUITY_FILE.read_text()) if live_trading.EQUITY_FILE.exists() else {}
    since = engine._day(time.time() * 1000 - 7 * DAY_MS)
    start_day = min((d for d in snaps if d >= since), default=None)
    if not start_day or live.get("equity") is None or not _bt_curve:
        return None
    start_ms = calendar.timegm(time.strptime(start_day, "%Y-%m-%d")) * 1000  # UTC midnight, whatever the server clock
    test = [v for t, v in _bt_curve if t >= start_ms]
    if len(test) < 2:
        return None
    return {"from": start_day, "live_pct": (live["equity"] / snaps[start_day] - 1) * 100, "test_pct": (test[-1] / test[0] - 1) * 100}


def _versus(live: dict) -> dict | None:
    """Real account against the same rules on the same dates, since going live."""
    pts = [v for t, v in _bt_curve if t >= live.get("start_ms", 10**15)]
    if not pts or not live.get("capital") or live.get("equity") is None:
        return None
    return {"live_pct": (live["equity"] / live["capital"] - 1) * 100, "test_pct": (pts[-1] / pts[0] - 1) * 100}


def build(candles: dict, live: dict, brake: dict | None = None) -> dict:
    global _prep, _bt_curve
    prep = _prep = engine.prepare(candles)
    btc = prep["coins"]["BTC"]
    last_t = btc["rows"][-1][0]

    bt = engine.run_account(prep, BACKTEST_START_MS, CAPITAL)
    _bt_curve = bt["curve"]
    hold_btc = engine.hold(prep, "BTC", BACKTEST_START_MS, CAPITAL)
    rule = _rule_200(prep, BACKTEST_START_MS, CAPITAL)

    start = _paper_start(last_t)
    paper = engine.run_account(prep, start, CAPITAL, live, safety=SAFETY,
                               safety_from_ms=_paper_settings().get("safety_reset_ms", start),
                               no_buy_days=news_brake.brake_days())
    if not paper["curve"]:
        paper = None  # today's candle not available yet

    mstart = _moon_start(last_t)
    moon = moonshot.run(candles, mstart, MOON_CAPITAL, live)
    moon_started = bool(moon["curve"])

    # Statuses come from the paper account only. Before it starts, all-green coins show BUY,
    # meaning the paper account will buy them at its first open.
    held = {p["coin"] for p in paper["positions"]} if paper else set()
    pending = {p["coin"]: p["action"] for p in paper["pending"]} if paper else {}
    scanner = []
    for coin, v in prep["coins"].items():
        s = v["sig"][-1] if v["rows"][-1][0] == last_t else None
        if not s or coin not in engine.TRADEABLE and coin not in held:
            continue
        if coin in held:
            status = "SELL" if pending.get(coin) == "sell" or trend_broken(s) else "IN TRADE"
        else:
            # BUY = queued for tomorrow's open; READY = all green but the bot's slots are full
            status = ("BUY" if pending.get(coin) == "buy" or (not paper and all_green(s))
                      else "READY" if all_green(s) else "WATCHING")
        # Live dots: the same rules with today's unfinished candle as if it closed now. Display only,
        # the bot still acts on the finished day at 10am AEST.
        now_sig = coin_signals(v["rows"] + [live[coin]])[-1] if coin in live else None
        dots = {k: bool(now_sig[k] if now_sig and k != "big" else s[k]) for k, _, _ in SHOWN}
        scanner.append({
            "coin": coin, "price": live[coin][4] if coin in live else v["rows"][-1][4], "status": status,
            "dots": dots, "green": sum(dots.values()),
            "dots_at_close": {k: bool(s[k]) for k, _, _ in SHOWN},
            "strength": round(s["strength"], 2),
        })
    order = {"IN TRADE": 0, "SELL": 1, "BUY": 2, "READY": 3, "WATCHING": 4}
    scanner.sort(key=lambda x: (order[x["status"]], -x["green"], -x["strength"]))
    # last 90 daily closes plus today's price, for the Command Centre charts
    closes = {c: [[r[0], r[4]] for r in prep["coins"][c]["rows"][-90:]] + ([[live[c][0], live[c][4]]] if c in live else [])
              for c in engine.TRADEABLE if c in prep["coins"]}

    return {
        "ready": True,
        "mode": "paper",
        "capital": CAPITAL,
        "updated_at": time.time(),
        "last_candle": engine._day(last_t),
        "coins_scanned": len(prep["coins"]),
        "dots": [{"key": k, "label": label, "desc": desc} for k, label, desc in SHOWN],
        "sleeves": [{k: s[k] for k in ("key", "label", "share", "slots")} for s in engine.SLEEVES],
        "cost_per_side_pct": engine.COST * 100,
        "exchange": engine.EXCHANGE,
        "scanner": scanner,
        "closes": closes,
        "paper": {
            "start_date": engine._day(start),
            "started": paper is not None,
            "stats": engine.stats(paper["curve"], paper["trades"]) if paper else None,
            "curve": _sample(paper["curve"], 1) if paper else [],
            "positions": paper["positions"] if paper else [],
            "pending": paper["pending"] if paper else [],
            "trades": paper["trades"][::-1] if paper else [],
            "cash": paper["cash"] if paper else CAPITAL,
            "halted": paper["halted"] if paper else None,
        },
        "moonshot": {
            "capital": MOON_CAPITAL,
            "start_date": engine._day(mstart),
            "started": moon_started,
            "stats": engine.stats(moon["curve"], moon["trades"]) if moon_started else None,
            "positions": moon["positions"],
            "trades": moon["trades"][::-1],
            "pending": moon["pending"],
            "cash": moon["cash"],
            "watch": moon["watch"],
            "btc_uptrend": moon["btc_uptrend"],
            "elsewhere": moonshot.elsewhere(candles, live),
            "halted": None,
            "rules": {"slots": moonshot.SLOTS, "stop_pct": moonshot.STOP * 100, "trail_pct": moonshot.TRAIL * 100,
                      "take_half_pct": moonshot.TAKE * 100, "time_stop_days": moonshot.DAYS_MAX},
        },
        "health": _health(paper, bt, hold_btc, engine.stats(bt["curve"])),
        "market": {"btc_above_200": bool(btc["sig"][-1] and btc["sig"][-1].get("btc_regime"))},
        "news_brake": brake or {"on": False, "headlines": [], "crisis_headlines_24h": 0},
        "backtest": {
            "start_date": engine._day(BACKTEST_START_MS),
            "bot": engine.stats(bt["curve"], bt["trades"]),
            "hold_btc": engine.stats(hold_btc),
            "rule_200": engine.stats(rule),
            "windows": {
                label: {"bot": _window(bt["curve"], d), "hold_btc": _window(hold_btc, d)}
                for label, d in (("90 days", 90), ("12 months", 365))
            },
            "curves": {"bot": _sample(bt["curve"], 7), "hold_btc": _sample(hold_btc, 7), "rule_200": _sample(rule, 7)},
            "positions": bt["positions"],
            "recent_trades": bt["trades"][::-1][:25],
        },
    }


_STARTED = time.time()
_checks: dict[str, int] = {}  # successful refreshes per UTC day, for the Command Centre


def _pipeline(state: dict, took: dict[str, float]) -> list[dict]:
    """What the bot did on this run, step by step, for the Command Centre's checklist."""
    live = state.get("live") or {}
    err = live.get("error") or ""
    placed = [o for o in live.get("orders") or [] if (o.get("result") or {}).get("ok")]
    brake = (state.get("news_brake") or {}).get("on")
    weather = (state.get("market") or {}).get("btc_above_200")

    def step(name, ms, status, note):
        return {"step": name, "ms": round(ms), "status": status, "note": note}
    return [
        step("Prices", took["prices"], "DONE", f"{state.get('coins_scanned', 0)} coins"),
        step("News brake", took["news"], "BLOCK" if brake else "DONE", "no new buys" if brake else "clear"),
        step("Dots", took["dots"], "DONE", f"{sum(1 for x in state.get('scanner', []) if x['green'] == len(SHOWN))} on all {len(SHOWN)}"),
        step("BTC weather", 0, "DONE" if weather is not False else "BLOCK", "above 200-day" if weather is not False else "below 200-day"),
        step("Hourly", took["hourly"], "DONE", f"{len(engine.TRADEABLE)} coins"),
        step("Cross-check", 0, "WAIT" if "prices disagree" in err else "DONE", "Binance vs Hyperliquid"),
        step("Replay", took["sync"], "WAIT" if err else "DONE", "matches rules" if not err else "see note"),
        step("Orders", 0, "DONE", f"{len(placed)} placed" if placed else "none needed"),
    ]


async def _refresh_once() -> None:
    global _state
    took: dict[str, float] = {}

    async def timed(name, fn, *args):
        t = time.perf_counter()
        out = await asyncio.to_thread(fn, *args)
        took[name] = (time.perf_counter() - t) * 1000
        return out
    candles, live = await timed("prices", data.refresh_all)
    brake = await timed("news", news_brake.check)
    state = await timed("dots", build, candles, live, brake)
    hourly = await timed("hourly", data.refresh_hourly, engine.TRADEABLE)
    state["live"] = await timed("sync", live_trading.sync, _prep, candles, live, SAFETY, news_brake.brake_days(), hourly)
    state["waiting"] = checkin.why_waiting(state)
    state["versus"] = _versus(state["live"])
    state["week"] = _week(state["live"])
    day = engine._day(time.time() * 1000)
    _checks[day] = _checks.get(day, 0) + 1
    btc_h = [r for rows in (hourly.get("BTC") or {}).values() for r in rows][-48:]
    btc_rows = _prep["coins"]["BTC"]["rows"] if _prep else []
    state["command"] = {
        "pipeline": _pipeline(state, took),
        "run_ms": round(sum(took.values())),
        "checks_today": _checks[day],
        "uptime_s": round(time.time() - _STARTED),
        "next_check_at": time.time() + REFRESH_SECONDS,
        "btc_hourly": [[r[0], r[4]] for r in btc_h],
        "btc_200d": sum(r[4] for r in btc_rows[-200:]) / 200 if len(btc_rows) >= 200 else None,
        "round_trips": live_trading.round_trips(),
    }
    _state = state
    await asyncio.to_thread(checkin.notify, state)
    # Paper-account Telegram alerts stopped 18 Oct 2026 (confusing next to the real ones); LIVE alerts come from live.sync.
    # Breakout alerts and their sell signals were switched off on 10 Oct 2026 at Adam's request (trading
    # them by hand wasn't working for him); the breakouts still show on the dashboard.
    await asyncio.to_thread(holdings_watch.notify)
    await asyncio.to_thread(bigposts.notify, live)


async def refresh_loop() -> None:
    """Refresh every REFRESH_SECONDS of real (wall-clock) time. Survives the Mac sleeping: a refresh
    stuck on a network call dropped by sleep is abandoned after 4 minutes, and the wait between
    refreshes is checked against the wall clock, so a wake-up triggers a refresh straight away."""
    global _state
    while True:
        started = time.time()
        try:
            await asyncio.wait_for(_refresh_once(), timeout=240)
        except Exception as e:  # includes timeouts; keep serving the last good result
            if not _state.get("ready"):
                _state = {"ready": False, "message": f"Price download failed, retrying: {e}"}
        while time.time() - started < REFRESH_SECONDS:
            await asyncio.sleep(15)


def status() -> dict:
    return _state


def tax_csv() -> str:
    """Every filled real order on Hyperliquid, one row each, for an accountant. Amounts in USD."""
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Date (UTC)", "Action", "Coin", "Quantity", "Price (USD)", "Value (USD)"])
    for o in reversed(live_trading.history(n=100_000)):
        w.writerow([time.strftime("%Y-%m-%d %H:%M", time.gmtime(o["t"] / 1000)), o["side"].upper(), o["coin"],
                    f"{o['size']:.8g}", f"{o['price']:.6g}", f"{o['usd']:.2f}"])
    return out.getvalue()
