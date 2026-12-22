"""Write docs/data.json, which the website (docs/index.html) draws from.

    python site_data.py [failed]     "failed" marks the last check as having had errors
"""
import json
import sys
import time

from bot import DAY_MS, ROOT, save_state
from compare_fast import futures_bars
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


def build(fast, slow, bars, old, now, ok):
    gold = next(iter(slow["accounts"]))
    slow_account, slow_price = slow["accounts"][gold], slow["prices"][gold]
    accounts = []
    for key, name, state, value, start, about in (
            ("fast", "Fast bot", fast, equity(fast, fast["price"]), START_CASH,
             "Trades the day's breakout, about 3 or 4 times a week"),
            ("slow", "Slow bot", slow, slow_account["cash"] + slow_account["qty"] * slow_price,
             slow["config"]["starting_cash"], "Follows long trends, about 3 trades a year")):
        trades, position = account(state)
        accounts.append({"key": key, "name": name, "about": about, "start": start,
                         "equity": round(value, 2), "position": position,
                         "trades": [{k: t[k] for k in ("side", "entry_time", "exit_time", "entry",
                                                       "exit", "pnl")} for t in trades]})
    history = old.get("equity", []) + [[now] + [a["equity"] for a in accounts]]
    return {"checked": now, "ok": ok, "price": bars[-1].close if bars else old.get("price"),
            "signal": signal_plan(bars) if bars else old.get("signal"),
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
