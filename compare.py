"""Compare well-known gold strategies: rank on 2006-2015, then check on 2016 onwards.

    python compare.py

Signals use closing prices and are filled at the next day's open. Position is all-in,
flat or (for long/short rules) fully short, never leveraged.
"""
import json
import random
import statistics

from bot import ROOT, YEAR_MS, curve_stats, fetch_bars, run_backtest, stamp

SPLIT, START, WARMUP = "2016", "2006", 253
SHORT_SWAP = 0.01  # assumed yearly cost of holding a short


def average(values):
    return sum(values) / len(values)


def rsi(closes, n):
    moves = [b - a for a, b in zip(closes[-n - 1:-1], closes[-n:])]
    up, down = sum(m for m in moves if m > 0), -sum(m for m in moves if m < 0)
    return 100 * up / (up + down) if up + down else 50


# Each rule gets the bars up to today's close, today's position and whether the month
# ends today. It returns the position to hold from tomorrow's open: 1, 0 or -1.

def hold(bars, pos, month_end):
    return 1


def momentum_12m(bars, pos, month_end):
    return int(bars[-1].close > bars[-253].close) if month_end else pos


def momentum_12m_short(bars, pos, month_end):
    return (1 if bars[-1].close > bars[-253].close else -1) if month_end else pos


def above_200_day(bars, pos, month_end):
    return int(bars[-1].close > average([b.close for b in bars[-200:]])) if month_end else pos


def cross_50_200(bars, pos, month_end):
    closes = [b.close for b in bars[-200:]]
    return int(average(closes[-50:]) > average(closes))


def breakout_short(bars, pos, month_end):
    close = bars[-1].close
    if close > max(b.high for b in bars[-56:-1]):
        return 1
    if close < min(b.low for b in bars[-56:-1]):
        return -1
    if pos == 1 and close < min(b.low for b in bars[-21:-1]):
        return 0
    if pos == -1 and close > max(b.high for b in bars[-21:-1]):
        return 0
    return pos


def dip_rsi2(bars, pos, month_end):
    closes = [b.close for b in bars[-200:]]
    if pos:
        return int(closes[-1] <= average(closes[-5:]))
    return int(closes[-1] > average(closes) and rsi(closes, 2) < 10)


def dip_bollinger(bars, pos, month_end):
    closes = [b.close for b in bars[-20:]]
    middle = average(closes)
    if pos:
        return int(closes[-1] < middle)
    return int(closes[-1] < middle - 2 * statistics.pstdev(closes))


RULES = {
    "12-month momentum": momentum_12m,
    "12-month momentum + short": momentum_12m_short,
    "Above 200-day average": above_200_day,
    "50/200-day cross": cross_50_200,
    "55-day breakout + short": breakout_short,
    "Buy dips (RSI 2)": dip_rsi2,
    "Buy dips (Bollinger)": dip_bollinger,
}


def simulate(bars, rule, cost, swap):
    """Returns [(time, equity)] from the first open of START, and the position changes."""
    pos = target = changes = 0
    equity, curve = 1.0, []
    for i in range(WARMUP, len(bars) - 1):
        today, tomorrow = bars[i], bars[i + 1]
        month_end = stamp(today.time)[:7] != stamp(tomorrow.time)[:7]
        target = rule(bars[i - WARMUP + 1:i + 1], pos, month_end)
        if curve:  # position held from today's open to tomorrow's open
            years = (tomorrow.time - today.time) / YEAR_MS
            carry = swap if pos > 0 else SHORT_SWAP if pos < 0 else 0
            equity *= 1 + pos * (tomorrow.open / today.open - 1) - carry * years
        if target != pos:
            equity *= 1 - cost * abs(target - pos)
            changes += bool(curve)
            pos = target
        if stamp(tomorrow.time)[:4] >= START:
            curve.append((tomorrow.time, equity))
    return curve, changes


def split(curve):
    cut = next(i for i, (t, _) in enumerate(curve) if stamp(t)[:4] >= SPLIT)
    return curve[:cut + 1], curve[cut:]


def daily_returns(curve):
    return [b[1] / a[1] - 1 for a, b in zip(curve, curve[1:])]


def sharpe(curve):
    r = daily_returns(curve)
    spread = statistics.pstdev(r)
    return average(r) / spread * 252 ** 0.5 if spread else 0.0


def yearly_range(curve, runs=1000, block=60):
    """90% range of yearly return from reshuffling 60-day blocks of the real returns."""
    r, rng, results = daily_returns(curve), random.Random(1), []
    years = (curve[-1][0] - curve[0][0]) / YEAR_MS
    prefix = [1.0]
    for x in r:
        prefix.append(prefix[-1] * (1 + x))
    for _ in range(runs):
        growth = 1.0
        for _ in range(len(r) // block):
            i = rng.randrange(len(r) - block)
            growth *= prefix[i + block] / prefix[i]
        results.append(growth ** (1 / years) - 1)
    results.sort()
    return results[int(runs * 0.05)], results[int(runs * 0.95)]


def main():
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    cost, swap = cfg["slippage"] + cfg["fee"], cfg["swap_per_year"]
    for symbol, since in (("GLD", 1_099_000_000_000), ("GC=F", 1_041_400_000_000)):
        bars = fetch_bars(symbol, since)[:-1]
        curves = {"Hold, no swap": simulate(bars, hold, cost, 0),
                  "Hold, paying swap": simulate(bars, hold, cost, swap)}
        first = next(b.time for b in bars if stamp(b.time)[:4] >= START)
        account, curve = run_backtest(bars, cfg, 1.0, first)
        curves["Current bot"] = curve, 2 * len(account.s["trades"])
        for name, rule in RULES.items():
            curves[name] = simulate(bars, rule, cost, swap)
        ranked = sorted(list(RULES) + ["Current bot"],
                        key=lambda n: -sharpe(split(curves[n][0])[0]))
        print(f"\n{symbol}, {stamp(first)[:10]} to {stamp(bars[-1].time)[:10]}, "
              f"ranked by 2006-2015 Sharpe")
        print(f"{'':<27}{'2006-2015':^24}{'2016-now':^24}\n{'':<27}"
              + f"{'yearly':>8}{'drop':>8}{'Sharpe':>8}" * 2 + f"{'orders':>8}")
        for name in ["Hold, no swap", "Hold, paying swap"] + ranked:
            curve, orders = curves[name]
            cells = ""
            for part in split(curve):
                r = curve_stats(part)
                cells += f"{r['yearly']:>8.1%}{r['drawdown']:>8.1%}{sharpe(part):>8.2f}"
            print(f"{name:<27}{cells}{orders:>8}")
        for name in (ranked[0], "Hold, paying swap"):
            low, high = yearly_range(split(curves[name][0])[1])
            print(f"{name}, 2016-now: likely yearly range {low:.1%} to {high:.1%}")


if __name__ == "__main__":
    main()
