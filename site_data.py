"""Write docs/data.json, which the website (docs/index.html) draws from.

    python site_data.py [failed]     "failed" marks the last check as having had errors
"""
import json
import sys
import time

from bot import DAY_MS, ROOT, save_state
from compare_fast import HOUR, futures_bars
from fast_bot import START_CASH, equity, signal_plan
from report import account

OUT = ROOT / "docs" / "data.json"
HOURS_SHOWN = 32
HOURLY_DAYS = 14  # older account history keeps one point a day


def thin(history, now):
    """Keep every recent point, and only the last point of each older day."""
    recent = [p for p in history if p[0] >= now - HOURLY_DAYS * DAY_MS]
    days = {p[0] // DAY_MS: p for p in history if p[0] < now - HOURLY_DAYS * DAY_MS}
    return [days[d] for d in sorted(days)] + recent


def trade_path(trade, old_path, bars, now):
    """[[time, price, profit]] for each hour from entry until exit, or until now."""
    sign = 1 if trade["side"] == "long" else -1
    start, end = trade["entry_time"], trade.get("exit_time")

    def point(t, price):
        return [t, round(price, 2), round((price - trade["entry"]) * trade["qty"] * sign, 2)]

    # Saved hours cover trades that began before the prices we just fetched. A point
    # that is not on the hour was a "now" point from an earlier run.
    path = {p[0]: p for p in old_path if p[0] % HOUR == 0 and (end is None or p[0] < end)}
    for b in bars[:-1]:
        t = b.time + HOUR
        if t > start and (end is None or t < end):
            path[t] = point(t, b.close)
    path[start] = point(start, trade["entry"])
    points = [path[t] for t in sorted(path)]
    if end is not None:
        points.append([max(end, points[-1][0] + 1), round(trade["exit"], 2), round(trade["pnl"], 2)])
    elif bars and now > points[-1][0]:
        points.append(point(now, bars[-1].close))
    return points


def build(fast, slow, bars, old, now, ok):
    gold = next(iter(slow["accounts"]))
    slow_account, slow_price = slow["accounts"][gold], slow["prices"][gold]
    accounts = []
    old_paths = {(a["key"], t["entry_time"]): t.get("path", []) for a in old.get("accounts", [])
                 for t in a["trades"] + ([a["position"]] if a["position"] else [])}
    for key, name, state, value, start, about in (
            ("fast", "Fast bot", fast, equity(fast, fast["price"]), START_CASH,
             "Trades the day's breakout, about 3 or 4 times a week"),
            ("slow", "Slow bot", slow, slow_account["cash"] + slow_account["qty"] * slow_price,
             slow["config"]["starting_cash"], "Follows long trends, about 3 trades a year")):
        trades, position = account(state)
        for t in trades + ([position] if position else []):
            t["path"] = trade_path(t, old_paths.get((key, t["entry_time"]), []), bars, now)
        accounts.append({"key": key, "name": name, "about": about, "start": start,
                         "equity": round(value, 2), "position": position,
                         "trades": [{k: t[k] for k in ("side", "entry_time", "exit_time", "entry",
                                                       "exit", "pnl", "path")} for t in trades]})
    history = old.get("equity", []) + [[now] + [a["equity"] for a in accounts]]
    return {"checked": now, "ok": ok, "price": bars[-1].close if bars else old.get("price"),
            "signal": signal_plan(bars, fast) if bars else old.get("signal"),
            "bars": ([[b.time, b.close, b.high, b.low] for b in bars[-HOURS_SHOWN:]]
                     if bars else old.get("bars", [])),
            "accounts": accounts, "equity": thin(history, now)}


def main():
    def load(path):
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    ok = "failed" not in sys.argv
    try:
        bars = futures_bars(7)
    except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
        print(f"No new prices for the website: {error!r}")
        bars, ok = [], False
    OUT.parent.mkdir(exist_ok=True)
    save_state(build(load(ROOT / "fast_paper_state.json"), load(ROOT / "paper_state.json"), bars,
                     load(OUT), int(time.time() * 1000), ok), OUT)


if __name__ == "__main__":
    main()
