"""Compare short-term gold strategies on hourly prices, after costs.

    python compare_fast.py

Ranks on PAXG (gold-backed token) 2020-2023, then checks 2024 onwards and gold futures.
Signals use a finished hour and fill at the next hour's open. All-in, no leverage.
"""
import json
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from bot import DAY_MS, ROOT, YEAR_MS, Bar, curve_stats, stamp

HOUR = 3_600_000
CACHE = ROOT / "paxg_1h.json"
COST = 0.0002       # spread and slippage for each buy or sell, about $0.70 at $3,600
SWAP_LONG, SWAP_SHORT = 0.06, 0.01  # yearly, charged at 22:00 UTC if held
MIN_PER_WEEK = 3


def get(url):
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)


def market_open(ms):
    """Drop weekend hours, when forex gold is closed."""
    day, hour = (ms // DAY_MS + 3) % 7, ms // HOUR % 24  # Monday is 0
    return not (day == 5 or day == 4 and hour >= 22 or day == 6 and hour < 23)


def paxg_bars():
    saved = json.loads(CACHE.read_text()) if CACHE.exists() else []
    start = saved[-1][0] + HOUR if saved else 1_598_918_400_000
    url = "https://api.binance.com/api/v3/klines?symbol=PAXGUSDT&interval=1h&limit=1000&startTime="
    with ThreadPoolExecutor(3) as pool:
        pages = pool.map(lambda s: get(url + str(s)),
                         range(start, int(time.time() * 1000), 1000 * HOUR))
        rows = {r[0]: [r[0], *(float(x) for x in r[1:5])] for page in pages for r in page}
    now = time.time() * 1000
    saved += [rows[t] for t in sorted(rows) if t + HOUR <= now]
    CACHE.write_text(json.dumps(saved))
    return [Bar(*r) for r in saved if market_open(r[0])]


def futures_bars(days=725):
    """Hourly gold futures. The last bar may still be forming."""
    now = int(time.time())
    query = urllib.parse.urlencode({"period1": now - days * 86400, "period2": now, "interval": "1h"})
    result = get(f"https://query1.finance.yahoo.com/v8/finance/chart/GC=F?{query}")["chart"]["result"][0]
    q = result["indicators"]["quote"][0]
    bars = []
    for t, *p in zip(result["timestamp"], q["open"], q["high"], q["low"], q["close"]):
        if None not in p and t % 3600 == 0:
            bars.append(Bar(t * 1000, p[0], max(p), min(p), p[3]))
    return bars


# Each rule returns the position (1, 0, -1) wanted after each finished hour.

def channel(entry, leave):
    def rule(bars):
        out, pos = [0] * len(bars), 0
        for i in range(entry, len(bars)):
            close = bars[i].close
            before = bars[i - entry:i]
            if close > max(b.high for b in before):
                pos = 1
            elif close < min(b.low for b in before):
                pos = -1
            elif pos == 1 and close < min(b.low for b in bars[i - leave:i]):
                pos = 0
            elif pos == -1 and close > max(b.high for b in bars[i - leave:i]):
                pos = 0
            out[i] = pos
        return out
    return rule


def ema_cross(fast, slow):
    def rule(bars):
        a = b = bars[0].close
        out = []
        for i, bar in enumerate(bars):
            a += (bar.close - a) * 2 / (fast + 1)
            b += (bar.close - b) * 2 / (slow + 1)
            out.append(0 if i < slow else 1 if a > b else -1)
        return out
    return rule


def rsi2(bars):
    out, pos, total = [0] * len(bars), 0, sum(b.close for b in bars[:200])
    for i in range(200, len(bars)):
        c = [b.close for b in bars[i - 4:i + 1]]
        total += c[-1] - bars[i - 200].close
        moves = [c[-2] - c[-3], c[-1] - c[-2]]
        up, size = sum(m for m in moves if m > 0), sum(abs(m) for m in moves)
        rsi, mean5 = 100 * up / size if size else 50, sum(c) / 5
        if pos == 1 and c[-1] > mean5 or pos == -1 and c[-1] < mean5:
            pos = 0
        if pos == 0 and c[-1] > total / 200 and rsi < 10:
            pos = 1
        elif pos == 0 and c[-1] < total / 200 and rsi > 90:
            pos = -1
        out[i] = pos
    return out


def bollinger(bars):
    out, pos = [0] * len(bars), 0
    for i in range(20, len(bars)):
        c = [b.close for b in bars[i - 19:i + 1]]
        mean = sum(c) / 20
        band = 2 * (sum((x - mean) ** 2 for x in c) / 20) ** 0.5
        if pos == 1 and c[-1] >= mean or pos == -1 and c[-1] <= mean:
            pos = 0
        if pos == 0:
            pos = 1 if c[-1] < mean - band else -1 if c[-1] > mean + band else 0
        out[i] = pos
    return out


def day_breakout(range_from, range_to, use_previous_day):
    """One trade a day when price leaves a range between 07:00 and 15:00 UTC; out at 20:00."""
    def rule(bars):
        out, pos, traded, day = [], 0, False, None
        high = low = prev_high = prev_low = None
        for b in bars:
            hour = b.time // HOUR % 24
            if b.time // DAY_MS != day:
                day, traded, pos = b.time // DAY_MS, False, 0
                prev_high, prev_low, high, low = high, low, None, None
            if range_from <= hour < range_to:
                high = b.high if high is None else max(high, b.high)
                low = b.low if low is None else min(low, b.low)
            top, bottom = (prev_high, prev_low) if use_previous_day else (high, low)
            if hour >= 19:
                pos = 0
            elif 7 <= hour < 15 and not traded and top is not None:
                if b.close > top:
                    pos, traded = 1, True
                elif b.close < bottom:
                    pos, traded = -1, True
            out.append(pos)
        return out
    return rule


def asia_long(bars):
    """Hold from 23:00 to 07:00 UTC, the hours when gold has often drifted up."""
    return [int(b.time // HOUR % 24 >= 22 or b.time // HOUR % 24 < 6) for b in bars]


RULES = {
    "Breakout 24h/12h": channel(24, 12),
    "Breakout 48h/24h": channel(48, 24),
    "Average cross 10/50": ema_cross(10, 50),
    "Average cross 20/100": ema_cross(20, 100),
    "Buy/sell dips (RSI 2)": rsi2,
    "Buy/sell dips (Bollinger)": bollinger,
    "London breakout": day_breakout(0, 7, False),
    "Previous-day breakout": day_breakout(0, 24, True),
    "Asia session long": asia_long,
}


def simulate(bars, wanted, cost=COST):
    """Returns [(time, equity, entries so far)] at each hour's open."""
    equity, pos, entries = 1.0, 0, 0
    curve = [(bars[0].time, 1.0, 0)]
    for i in range(1, len(bars) - 1):
        now, after = bars[i], bars[i + 1]
        if wanted[i - 1] != pos:
            equity *= 1 - cost * abs(wanted[i - 1] - pos)
            pos = wanted[i - 1]
            entries += pos != 0
        nights = (after.time - 22 * HOUR) // DAY_MS - (now.time - 22 * HOUR) // DAY_MS
        swap = SWAP_LONG if pos > 0 else SWAP_SHORT if pos < 0 else 0
        equity *= 1 + pos * (after.open / now.open - 1) - swap * nights * DAY_MS / YEAR_MS
        curve.append((after.time, equity, entries))
    return curve


def measure(curve):
    stats = curve_stats([(t, e) for t, e, _ in curve])
    daily = [e for (t, e, _), (n, _, _) in zip(curve, curve[1:]) if n // DAY_MS != t // DAY_MS]
    moves = [b / a - 1 for a, b in zip(daily, daily[1:])]
    mean = sum(moves) / len(moves)
    spread = (sum((m - mean) ** 2 for m in moves) / len(moves)) ** 0.5
    years = (curve[-1][0] - curve[0][0]) / YEAR_MS
    return {**stats, "sharpe": mean / spread * (len(moves) / years) ** 0.5 if spread else 0.0,
            "weekly": (curve[-1][2] - curve[0][2]) / years / 52.18}


def main():
    paxg, futures = paxg_bars(), futures_bars()[:-1]
    cut = next(i for i, b in enumerate(paxg) if stamp(b.time) >= "2024")
    print(f"PAXG {len(paxg)} hours from {stamp(paxg[0].time)}, "
          f"futures {len(futures)} hours from {stamp(futures[0].time)}")
    table = {}
    for name, rule in {**RULES, "Just holding": lambda b: [1] * len(b)}.items():
        wanted, future_wanted = rule(paxg), rule(futures)
        curve = simulate(paxg, wanted)
        free = simulate(paxg, wanted, 0)
        table[name] = [measure(curve[:cut]), measure(curve[cut:]),
                       measure(simulate(futures, future_wanted)), measure(free[cut:])]
    order = sorted(RULES, key=lambda n: -table[n][0]["sharpe"])
    print(f"\n{'':<27}{'trades':>7}{'PAXG 2020-23':^22}{'PAXG 2024-now':^22}"
          f"{'Futures, 2 years':^22}{'2024- no':>9}\n{'':<27}{'/week':>7}"
          + f"{'yearly':>8}{'drop':>7}{'Shrp':>7}" * 3 + f"{'spread':>9}")
    for name in ["Just holding"] + order:
        train, test, future, free = table[name]
        cells = "".join(f"{m['yearly']:>8.1%}{m['drawdown']:>7.1%}{m['sharpe']:>7.2f}"
                        for m in (train, test, future))
        print(f"{name:<27}{train['weekly']:>7.1f}{cells}{free['yearly']:>9.1%}")
    best = next((n for n in order if table[n][0]["weekly"] >= MIN_PER_WEEK), None)
    print(f"\nBest on 2020-23 with at least {MIN_PER_WEEK} trades a week: {best}")


if __name__ == "__main__":
    main()
