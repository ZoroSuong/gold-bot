"""Would a stop loss (SL) or take profit (TP) help the fast bot? Tests past hourly prices.

    python compare_sltp.py

Settings are ranked on PAXG 2020-2023 only, then checked on 2024 onwards and on gold futures.
When one hour touches both SL and TP, the SL counts, because hourly prices hide the order.
"""
import random

from bot import DAY_MS, YEAR_MS, stamp
from compare_fast import COST, HOUR, RULES, SWAP_LONG, SWAP_SHORT, futures_bars, paxg_bars, simulate

# SL distance: x% of the price, or a multiple of the 00:00-07:00 range. TP: a multiple of the SL
# distance, or x% of the price when there is no SL.
SETTINGS = [(None, None)] + [(None, ("%", p)) for p in (0.5, 1, 1.5, 2)] + [
    (sl, tp and ("R", tp)) for sl in (("%", 0.3), ("%", 0.5), ("%", 1), ("%", 1.5), ("%", 2),
                                      ("range", 0.5), ("range", 1), ("range", 1.5))
    for tp in (None, 1, 1.5, 2, 3)]


def find_trades(bars):
    """[(side, bars held, exit bar, range size)] for every London breakout trade."""
    wanted, trades, i = RULES["London breakout"](bars), [], 1
    while i < len(bars) - 1:
        side = wanted[i - 1]
        if not side:
            i += 1
            continue
        end = i
        while end < len(bars) - 1 and wanted[end - 1] == side:
            end += 1
        day = bars[i - 1].time // DAY_MS
        night = [b for b in bars[max(0, i - 24):i] if b.time // DAY_MS == day and b.time // HOUR % 24 < 7]
        trades.append((side, bars[i:end], bars[end], max(b.high for b in night) - min(b.low for b in night)))
        i = end
    return trades


def result(trade, sl, tp):
    """(profit as a share of the account, how it ended)"""
    side, held, last, size = trade
    entry = held[0].open
    risk = None if sl is None else entry * sl[1] / 100 if sl[0] == "%" else size * sl[1]
    gain = None if tp is None else entry * tp[1] / 100 if tp[0] == "%" else risk * tp[1]
    price, how, out = last.open, "time", last.time
    for b in held:
        worst, best = (b.low, b.high) if side > 0 else (b.high, b.low)
        if risk and (worst - entry) * side <= -risk:
            stop = entry - side * risk
            price = min(stop, b.open) if side > 0 else max(stop, b.open)  # a jump past the SL fills worse
            how, out = "SL", b.time
            break
        if gain and (best - entry) * side >= gain:
            price, how, out = entry + side * gain, "TP", b.time
            break
    nights = (out - 22 * HOUR) // DAY_MS - (held[0].time - 22 * HOUR) // DAY_MS
    swap = (SWAP_LONG if side > 0 else SWAP_SHORT) * nights * DAY_MS / YEAR_MS
    return (1 - COST) ** 2 * (1 + side * (price / entry - 1) - swap) - 1, how


def stats(trades, sl, tp):
    results = [result(t, sl, tp) for t in trades]
    equity = peak = 1.0
    drop = 0.0
    for r, _ in results:
        equity *= 1 + r
        peak = max(peak, equity)
        drop = max(drop, 1 - equity / peak)
    moves = [r for r, _ in results]
    mean = sum(moves) / len(moves)
    spread = (sum((m - mean) ** 2 for m in moves) / len(moves)) ** 0.5
    years = (trades[-1][2].time - trades[0][2].time) / YEAR_MS
    return {"total": equity - 1, "yearly": equity ** (1 / years) - 1, "drop": drop,
            "sharpe": mean / spread * (len(moves) / years) ** 0.5, "won": sum(m > 0 for m in moves) / len(moves),
            "worst": min(moves), "sl": sum(h == "SL" for _, h in results) / len(moves),
            "tp": sum(h == "TP" for _, h in results) / len(moves), "moves": moves}


def name(sl, tp):
    a = "no SL" if sl is None else f"SL {sl[1]}%" if sl[0] == "%" else f"SL {sl[1]}x range"
    return a + (", no TP" if tp is None else f", TP {tp[1]}%" if tp[0] == "%" else f", TP {tp[1]}x SL")


def main():
    paxg, futures = paxg_bars(), futures_bars()[:-1]
    trades = find_trades(paxg)
    old = [t for t in trades if stamp(t[1][0].time) < "2024"]
    sets = [old, trades[len(old):], find_trades(futures)]
    for label, bars, part in (("PAXG", paxg, trades), ("Futures", futures, sets[2])):
        same = simulate(bars, RULES["London breakout"](bars))[-1][1] - 1
        print(f"Check {label}: this test {stats(part, None, None)['total']:+.2%}, original test {same:+.2%}, "
              f"{len(part)} trades from {stamp(bars[0].time)[:10]} to {stamp(bars[-1].time)[:10]}")
    rows = {s: [stats(part, *s) for part in sets] for s in SETTINGS}
    order = sorted(SETTINGS, key=lambda s: -rows[s][0]["sharpe"])
    print(f"\n{'':<27}{'PAXG 2020-23':^29}{'PAXG 2024-now':^29}{'Futures, 2 years':^29}\n{'':<27}"
          + f"{'total':>8}{'drop':>7}{'Shrp':>6}{'worst':>7} " * 3 + f"{'won':>5}{'SL':>5}{'TP':>5}")
    for s in order:
        print(f"{name(*s):<27}" + "".join(f"{m['total']:>8.1%}{m['drop']:>7.1%}{m['sharpe']:>6.2f}{m['worst']:>7.1%} "
                                          for m in rows[s])
              + f"{rows[s][2]['won']:>5.0%}{rows[s][2]['sl']:>5.0%}{rows[s][2]['tp']:>5.0%}")
    base = rows[None, None]
    print("\nBetter than no SL/TP (by Sharpe):",
          ", ".join(f"{sum(rows[s][k]['sharpe'] > base[k]['sharpe'] for s in SETTINGS[1:])}/{len(SETTINGS) - 1}"
                    for k in range(3)), "| in all three:",
          [name(*s) for s in order if all(rows[s][k]["sharpe"] > base[k]["sharpe"] for k in range(3))])
    random.seed(1)
    for s in order[:3]:
        for k, label in ((1, "PAXG 2024-now"), (2, "Futures")):
            gap = [a - b for a, b in zip(rows[s][k]["moves"], base[k]["moves"])]
            means = sorted(sum(random.choices(gap, k=len(gap))) / len(gap) for _ in range(2000))
            print(f"{name(*s)} on {label}: {sum(gap) / len(gap):+.3%} a trade versus no SL/TP "
                  f"(95% range {means[50]:+.3%} to {means[1949]:+.3%})")


if __name__ == "__main__":
    main()
