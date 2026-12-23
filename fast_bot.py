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
                          paxg_bars)

STATE = ROOT / "fast_paper_state.json"
RULE = RULES["London breakout"]
START_CASH = 10_000
SL, TP = 0.02, 0.04  # stop loss and take profit, as a share of the entry price
# US holidays when gold closes early or stays shut. A trade could miss its 20:00 UTC close.
SHORT_DAYS = {"2026-12-24", "2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26",
              "2027-05-31", "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-11-26",
              "2027-12-24", "2027-12-31"}
LOCAL_HOURS = 7  # your clock is this many hours ahead of UTC


def new_account(opened):
    return {"cash": START_CASH, "qty": 0.0, "entry": 0.0, "entry_time": None, "before": START_CASH,
            "opened": opened, "price": 0.0, "trades": []}


def equity(s, price):
    return s["cash"] + s["qty"] * price


def levels(side, entry):
    """(stop loss, take profit) for a trade; side is 1 for a buy and -1 for a sell."""
    return entry * (1 - side * SL), entry * (1 + side * TP)


def close(s, price, when, reason):
    """Close the open trade at this price, after costs. Returns a message."""
    side, size = (1 if s["qty"] > 0 else -1), abs(s["qty"])
    price *= 1 - COST * side
    s["cash"], s["qty"] = s["cash"] + s["qty"] * price, 0.0
    profit = s["cash"] - s["before"]
    s["trades"].append({"side": "long" if side > 0 else "short", "entry_time": s["entry_time"],
                        "exit_time": when, "entry": s["entry"], "exit": price, "qty": size,
                        "pnl": profit, "stop": s.get("stop"), "tp": s.get("tp"), "reason": reason})
    s["stop"] = s["tp"] = None
    return f"{stamp(when)} UTC: CLOSE at {price:,.2f} ({reason}), profit {profit:+,.2f}"


def hit(s, bar):
    """(price, reason) if this finished hour touched the open trade's SL or TP.

    When it touched both, the SL counts, because hourly prices hide which came first.
    """
    side = 1 if s["qty"] > 0 else -1
    worst, best = (bar.low, bar.high) if side > 0 else (bar.high, bar.low)
    if s.get("stop") and (worst - s["stop"]) * side <= 0:
        return (min if side > 0 else max)(s["stop"], bar.open), "SL"  # a jump past the SL costs more
    if s.get("tp") and (best - s["tp"]) * side >= 0:
        return s["tp"], "TP"
    return None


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
        done = hit(s, bars[i - 1]) if s["qty"] and bars[i - 1].time >= s["entry_time"] else None
        if done:
            messages.append(close(s, done[0], min(bar.time, bars[i - 1].time + HOUR), done[1]))
        nights = (bar.time - 22 * HOUR) // DAY_MS - (s["opened"] - 22 * HOUR) // DAY_MS
        rate = SWAP_LONG if s["qty"] > 0 else SWAP_SHORT
        s["cash"] -= abs(s["qty"]) * bar.open * rate * nights * DAY_MS / YEAR_MS
        s["opened"] = bar.time
        side = (s["qty"] > 0) - (s["qty"] < 0)
        target, prev = wanted[i - 1], bars[i - 1]
        if side and prev.time // DAY_MS == s["entry_time"] // DAY_MS and prev.time // HOUR % 24 < 19:
            target = side  # hold until evening, even if the feed revises this morning's prices
        elif target and not side and (wanted[i - 2] == target if i > 1 else False):
            target = 0  # the breakout came earlier and was only revealed by revised prices
        if target and not side and stamp(bar.time)[:10] in SHORT_DAYS:
            target = 0
        if target and not side and s["trades"] and s["trades"][-1]["entry_time"] // DAY_MS == bar.time // DAY_MS:
            target = 0  # one trade a day, also after an SL or TP
        if target == side:
            continue
        if side:
            messages.append(close(s, bar.open, bar.time, "time"))
        side = target
        if side:
            price = bar.open * (1 + COST * side)
            s.update(before=s["cash"], qty=side * s["cash"] / price, entry=price,
                     entry_time=bar.time)
            s["cash"] -= s["qty"] * price
            s["stop"], s["tp"] = levels(side, price)
            messages.append(f"{stamp(bar.time)} UTC: {'BUY' if side > 0 else 'SELL SHORT'} "
                            f"{abs(s['qty']):.4f} oz at {price:,.2f}, SL {s['stop']:,.2f}, TP {s['tp']:,.2f}")
    s["price"] = bars[-1].close
    return messages


def clock(hour):
    return f"{hour:02}:00 UTC ({(hour + LOCAL_HOURS) % 24:02}:00 your time)"


def signal_plan(bars, s):
    """Today's one signal as data. The last bar is still forming; s is the account.

    kind is wait (levels not ready), plan (levels set), trade (triggered) or none.
    """
    day = bars[-1].time // DAY_MS
    hour = bars[-1].time // HOUR % 24
    night = [b for b in bars[:-1] if b.time // DAY_MS == day and b.time // HOUR % 24 < 7]
    plan = {"kind": "wait", "day": day * DAY_MS, "high": None, "low": None, "side": None,
            "price": None, "time": None, "over": hour >= 20}
    if stamp(day * DAY_MS)[:10] in SHORT_DAYS or hour >= 7 and not night:
        return {**plan, "kind": "none"}
    if hour < 7:
        return plan
    plan.update(kind="none" if hour >= 15 else "plan", high=max(b.high for b in night),
                low=min(b.low for b in night))
    return add_trade(plan, s)


def add_trade(plan, s):
    """Fill in the day's trade from the account, if there was one."""
    trades = s["trades"][-1:]
    if s["qty"]:
        trades = [{"side": "long" if s["qty"] > 0 else "short", "entry": s["entry"],
                   "entry_time": s["entry_time"], "stop": s.get("stop"), "tp": s.get("tp")}]
    if trades and trades[0]["entry_time"] // DAY_MS == plan["day"] // DAY_MS:
        t = trades[0]
        plan.update(kind="trade", side=t["side"], price=t["entry"], time=t["entry_time"],
                    over=not s["qty"], exit_time=t.get("exit_time"), stop=t.get("stop"), tp=t.get("tp"))
    return plan


def daily_signal(bars, s):
    """Today's one signal in words."""
    p = signal_plan(bars, s)
    text = f"Signal for {stamp(p['day'])[:10]}: "
    if p["kind"] == "wait":
        return text + f"WAIT. Today's levels are ready after {clock(7)}."
    if p["high"] is None:
        return text + "NO TRADE. The market is closed or closes early."
    if p["kind"] == "trade":
        return (text + f"{'BUY' if p['side'] == 'long' else 'SELL'} at about {p['price']:,.2f}, "
                f"triggered at {clock(p['time'] // HOUR % 24)}. "
                + (f"SL {p['stop']:,.2f}, TP {p['tp']:,.2f}. " if p.get("stop") else "")
                + (f"Closed at {clock(p['exit_time'] // HOUR % 24)}." if p["over"]
                   else f"Close it at {clock(20)} if neither is hit."))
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
    print(f"London breakout, SL {SL:.0%}, TP {TP:.0%}, all-in without leverage, spread and swap included\n")
    for name, bars in (("Gold token (PAXG)", paxg_bars()), ("Gold futures", futures_bars()[:-1])):
        s = new_account(bars[0].time)
        step(s, bars)
        curve, total = [(bars[0].time, START_CASH, 0)], START_CASH
        for n, t in enumerate(s["trades"], 1):
            total += t["pnl"]
            curve.append((t["exit_time"], total, n))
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
            signal = daily_signal(bars, s)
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
