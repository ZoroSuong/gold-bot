"""EXPERIMENT: fast gold bot (London breakout), fake money only.

Unproven: it lost money on 2020-2023 prices and made money after that.
It has no broker connection and cannot place real orders.

    python fast_bot.py backtest   test on past hourly prices
    python fast_bot.py paper      trade with fake money (Ctrl+C to stop)
    python fast_bot.py status     show the fake-money account
"""
import argparse
import json
import time
from collections import Counter
from datetime import datetime

from bot import DAY_MS, ROOT, YEAR_MS, curve_stats, lock_paper, save_state, stamp
from compare_fast import (COST, HOUR, RULES, SWAP_LONG, SWAP_SHORT, futures_bars, measure,
                          paxg_bars, simulate)

STATE = ROOT / "fast_paper_state.json"
RULE = RULES["London breakout"]
START_CASH = 10_000
LOCAL_HOURS = 7  # your clock is this many hours ahead of UTC


def new_account(opened):
    return {"cash": START_CASH, "qty": 0.0, "entry": 0.0, "entry_time": None, "before": START_CASH,
            "opened": opened, "price": 0.0, "trades": []}


def equity(s, price):
    return s["cash"] + s["qty"] * price


def step(s, bars):
    """Trade every hour that opened since the last call. Returns messages.

    Each hour's position comes from the hours finished before it, so repeated calls
    are safe and missed hours are caught up.
    """
    wanted, messages = RULE(bars), []
    for i in range(1, len(bars)):
        bar = bars[i]
        if bar.time <= s["opened"]:
            continue
        nights = (bar.time - 22 * HOUR) // DAY_MS - (s["opened"] - 22 * HOUR) // DAY_MS
        rate = SWAP_LONG if s["qty"] > 0 else SWAP_SHORT
        s["cash"] -= abs(s["qty"]) * bar.open * rate * nights * DAY_MS / YEAR_MS
        s["opened"] = bar.time
        side = (s["qty"] > 0) - (s["qty"] < 0)
        if wanted[i - 1] == side:
            continue
        if side:
            price, size = bar.open * (1 - COST * side), abs(s["qty"])
            s["cash"], s["qty"] = s["cash"] + s["qty"] * price, 0.0
            profit = s["cash"] - s["before"]
            s["trades"].append({"side": "long" if side > 0 else "short", "entry_time": s["entry_time"],
                                "exit_time": bar.time, "entry": s["entry"], "exit": price, "qty": size,
                                "pnl": profit})
            messages.append(f"{stamp(bar.time)} UTC: CLOSE at {price:,.2f}, profit {profit:+,.2f}")
        side = wanted[i - 1]
        if side:
            price = bar.open * (1 + COST * side)
            s.update(before=s["cash"], qty=side * s["cash"] / price, entry=price,
                     entry_time=bar.time)
            s["cash"] -= s["qty"] * price
            messages.append(f"{stamp(bar.time)} UTC: {'BUY' if side > 0 else 'SELL SHORT'} "
                            f"{abs(s['qty']):.4f} oz at {price:,.2f}")
    s["price"] = bars[-1].close
    return messages


def clock(hour):
    return f"{hour:02}:00 UTC ({(hour + LOCAL_HOURS) % 24:02}:00 your time)"


def signal_plan(bars):
    """Today's one signal as data. The last bar is still forming.

    kind is wait (levels not ready), plan (levels set), trade (triggered) or none.
    """
    day = bars[-1].time // DAY_MS
    hour = bars[-1].time // HOUR % 24
    today = [(b, side) for b, side in zip(bars[:-1], RULE(bars)) if b.time // DAY_MS == day]
    night = [b for b, _ in today if b.time // HOUR % 24 < 7]
    plan = {"kind": "wait", "day": day * DAY_MS, "high": None, "low": None, "side": None,
            "price": None, "time": None, "over": hour >= 20}
    if hour < 7:
        return plan
    if not night:
        return {**plan, "kind": "none"}
    plan.update(kind="none" if hour >= 15 else "plan", high=max(b.high for b in night),
                low=min(b.low for b in night))
    for i, (bar, side) in enumerate(today):
        if side:
            fill = today[i + 1][0].open if i + 1 < len(today) else bars[-1].open
            return {**plan, "kind": "trade", "side": "long" if side > 0 else "short",
                    "price": fill, "time": bar.time + HOUR}
    return plan


def daily_signal(bars):
    """Today's one signal in words."""
    p = signal_plan(bars)
    text = f"Signal for {stamp(p['day'])[:10]}: "
    if p["kind"] == "wait":
        return text + f"WAIT. Today's levels are ready after {clock(7)}."
    if p["high"] is None:
        return text + "NO TRADE. No morning prices (weekend or holiday)."
    if p["kind"] == "trade":
        return (text + f"{'BUY' if p['side'] == 'long' else 'SELL'} at about {p['price']:,.2f}, "
                f"triggered at {clock(p['time'] // HOUR % 24)}. "
                f"{'Closed at' if p['over'] else 'Close it at'} {clock(20)}.")
    if p["kind"] == "none":
        return text + f"NO TRADE. Price stayed between {p['low']:,.2f} and {p['high']:,.2f}."
    return (text + f"BUY if an hour closes above {p['high']:,.2f}, SELL if one closes below "
            f"{p['low']:,.2f}. Whichever comes first, before {clock(15)}. Otherwise no trade.")


def summary(s):
    total = equity(s, s["price"])
    position = (f"{'long' if s['qty'] > 0 else 'short'} from {s['entry']:,.2f}" if s["qty"]
                else "no position")
    return (f"Fast paper account ${total:,.2f} ({total / START_CASH - 1:+.2%}), gold at "
            f"{s['price']:,.2f}, {position}, {len(s['trades'])} closed trades")


def backtest():
    print("London breakout, all-in without leverage, spread and swap included\n")
    for name, bars in (("Gold token (PAXG)", paxg_bars()), ("Gold futures", futures_bars()[:-1])):
        curve = simulate(bars, RULE(bars))
        s = new_account(bars[0].time)
        step(s, bars)
        won = [t["pnl"] for t in s["trades"] if t["pnl"] > 0]
        lost = -sum(t["pnl"] for t in s["trades"] if t["pnl"] <= 0)
        weeks = Counter((t["entry_time"] // DAY_MS + 3) // 7 for t in s["trades"])
        total = (bars[-1].time // DAY_MS + 3) // 7 - (bars[0].time // DAY_MS + 3) // 7 + 1
        print(f"{name}, {stamp(bars[0].time)[:10]} to {stamp(bars[-1].time)[:10]}")
        print(f"  ${START_CASH:,} became ${equity(s, s['price']):,.0f}, "
              f"{measure(curve)['yearly']:+.1%} a year, worst drop {measure(curve)['drawdown']:.1%}")
        print(f"  {len(s['trades'])} trades, {measure(curve)['weekly']:.1f} a week, "
              f"{sum(n >= 3 for n in weeks.values()) / total:.0%} of weeks had 3 or more")
        print(f"  {len(won) / len(s['trades']):.0%} won, ${sum(won) / lost:.2f} won per $1 lost")
        years = sorted({stamp(t)[:4] for t, _, _ in curve})
        for year in years:
            part = [(t, e) for t, e, _ in curve if stamp(t)[:4] == year]
            print(f"  {year} {curve_stats(part)['return']:+.1%}", end="")
        print("\n")


def paper(once):
    lock = lock_paper("fast_paper.lock")  # held until this function ends
    s = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else None
    print("EXPERIMENT with fake money: fast gold bot. Ctrl+C to stop; progress is saved.")
    shown = None
    while True:
        try:
            away = (time.time() * 1000 - s["opened"]) / DAY_MS if s else 0
            bars = futures_bars(min(725, int(away) + 7))
            s = s or new_account(bars[-1].time)
            messages = step(s, bars)
            signal = daily_signal(bars)
            if signal != s.get("signal"):
                messages.append(signal)
                s["signal"] = signal
            save_state(s, STATE)
            for message in messages:
                print(message)
            if messages or s["opened"] != shown:
                print(f"[{datetime.now():%Y-%m-%d %H:%M}] {summary(s)}", flush=True)
                shown = s["opened"]
        except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
            if once:
                raise
            print(f"[{datetime.now():%Y-%m-%d %H:%M}] Price feed problem, will retry: {error!r}",
                  flush=True)
        if once:
            return
        time.sleep(60)


def main():
    parser = argparse.ArgumentParser(description="Experimental fast gold bot, fake money only")
    parser.add_argument("command", choices=["backtest", "paper", "status"])
    parser.add_argument("--once", action="store_true", help="paper: check once and exit")
    args = parser.parse_args()
    if args.command == "backtest":
        backtest()
    elif args.command == "paper":
        try:
            paper(args.once)
        except KeyboardInterrupt:
            print("\nStopped. Progress is saved.")
    else:
        if not STATE.exists():
            raise SystemExit("No fast paper account yet.")
        s = json.loads(STATE.read_text(encoding="utf-8"))
        print(s.get("signal", "No signal yet."))
        print(summary(s))


if __name__ == "__main__":
    main()
