import copy
import random
import unittest
from unittest import mock

from bot import Bar
from compare_fast import HOUR, day_breakout, market_open, simulate
from fast_bot import RULE, START_CASH, daily_signal, equity, new_account, step


def hourly(n, seed):
    rng, price, bars, t = random.Random(seed), 2000.0, [], 1_700_000_000_000 // HOUR * HOUR
    while len(bars) < n:
        t += HOUR
        if market_open(t):
            open_ = price * (1 + rng.gauss(0, 0.0003))
            close = open_ * (1 + rng.gauss(0, 0.003))
            bars.append(Bar(t, open_, max(open_, close) * 1.0005, min(open_, close) * 0.9995, close))
            price = close
    return bars


class FastBotTest(unittest.TestCase):
    def test_account_matches_comparison(self):
        # Buys must match closely. The comparison resizes shorts hourly and the bot does
        # not, so a rule with shorts may differ slightly.
        for rule, tolerance in ((lambda b: [max(x, 0) for x in RULE(b)], 0.00005), (RULE, 0.003)):
            bars = hourly(3000, 1)
            while rule(bars)[-2] != rule(bars)[-3]:
                bars.pop()  # the comparison leaves out a trade made in the final hour
            with mock.patch("fast_bot.RULE", rule), mock.patch("fast_bot.SL", 9), mock.patch("fast_bot.TP", 9):
                s = new_account(bars[0].time)
                step(s, bars)
            curve = simulate(bars, rule(bars))
            self.assertGreater(len(s["trades"]), 50)
            result = equity(s, bars[-1].open) / START_CASH
            self.assertAlmostEqual(result / curve[-1][1], 1, delta=tolerance)

    def test_live_polling_with_outages_matches_one_run(self):
        bars = hourly(2000, 2)
        whole = new_account(bars[0].time)
        step(whole, bars)
        live, rng = new_account(bars[0].time), random.Random(2)
        for i in range(1, len(bars)):
            if i < len(bars) - 1 and rng.random() < 0.3:
                continue
            b = bars[i]
            behind = next(j for j in range(i, -1, -1) if bars[j].time <= live["opened"])
            recent = bars[max(0, behind - 120):i]
            for forming in (Bar(b.time, b.open, b.open, b.open, b.open), b, b):
                step(live, recent + [forming])
        self.assertEqual(live, whole)

    def test_future_prices_do_not_change_past_signals(self):
        bars = hourly(600, 3)
        for cut in range(100, 600, 37):
            self.assertEqual(RULE(bars[:cut]), RULE(bars)[:cut])

    def test_one_breakout_a_day_closed_by_evening(self):
        start = 1_704_153_600_000  # Tuesday 2 January 2024, 00:00 UTC
        bars = [Bar(start + h * HOUR, 100, 101, 99, 100) for h in range(24)]
        bars[9] = Bar(bars[9].time, 100, 103, 100, 102)
        bars[12] = Bar(bars[12].time, 100, 100, 95, 96)
        wanted = day_breakout(0, 7, False)(bars)
        self.assertEqual(wanted, [0] * 9 + [1] * 3 + [1] * 7 + [0] * 5)

    def signal(self, bars):
        s = new_account(bars[0].time)
        step(s, bars)
        return daily_signal(bars, s)

    def test_daily_signal(self):
        flat = self.day()
        self.assertIn("WAIT", self.signal(flat[:7]))
        self.assertIn("BUY if an hour closes above 101.00, SELL if one closes below 99.00",
                      self.signal(flat[:8]))
        self.assertIn("NO TRADE", self.signal(flat[:16]))
        for close, word in ((102, "BUY at about 102.02"), (98, "SELL at about 97.98")):
            bars = self.day(close)
            self.assertIn("BUY if", self.signal(bars[:10]))  # hour 9 is not finished yet
            for end, ending in ((11, "Close it at"), (24, "Closed at")):
                text = self.signal(bars[:end])
                self.assertIn(f"{word}, triggered at 10:00 UTC", text)
                self.assertIn(ending, text)

    def day(self, close=None, start=1_704_153_600_000):
        bars = [Bar(start + h * HOUR, 100, 101, 99, 100) for h in range(24)]
        if close:
            bars[9] = Bar(bars[9].time, 100, 103, 97, close)
            bars[10] = Bar(bars[10].time, close, close, close, close)
        return bars

    @mock.patch("fast_bot.SL", 0.05)
    def test_revised_morning_does_not_close_an_open_trade(self):
        bars = self.day(102)
        s = new_account(bars[0].time)
        step(s, bars[:11])
        self.assertGreater(s["qty"], 0)
        bars[3] = Bar(bars[3].time, 100, 110, 99, 100)  # the breakout never happened, says the feed
        step(s, bars[:14])
        self.assertGreater(s["qty"], 0)
        self.assertIn("BUY at", daily_signal(bars[:14], s))
        step(s, bars)
        self.assertEqual((s["qty"], len(s["trades"])), (0, 1))

    def test_revised_morning_does_not_open_a_late_trade(self):
        bars = self.day(102)
        real, bars[3] = bars[3], Bar(bars[3].time, 100, 110, 99, 100)
        s = new_account(bars[0].time)
        step(s, bars[:12])
        bars[3] = real
        step(s, bars)
        self.assertEqual((s["qty"], s["trades"]), (0, []))
        self.assertIn("NO TRADE", daily_signal(bars, s))

    def test_no_trade_on_christmas_eve(self):
        bars = self.day(102, 1_798_070_400_000)
        s = new_account(bars[0].time)
        step(s, bars[:12])
        self.assertEqual(s["qty"], 0)
        self.assertIn("closes early", daily_signal(bars[:12], s))

    def trade(self, close, *hours):
        """The day's trade after a breakout at 09:00, with other prices from 10:00 on."""
        bars = self.day(close)
        for h, prices in enumerate(hours, 10):
            bars[h] = Bar(bars[h].time, *prices)
        s = new_account(bars[0].time)
        step(s, bars)
        self.assertEqual((s["qty"], s["stop"], len(s["trades"])), (0, None, 1))
        return s["trades"][0]

    def test_sl_and_tp(self):
        t = self.trade(102, (102, 102, 101, 102), (102, 102, 99, 100))
        self.assertEqual((t["reason"], t["exit_time"] // HOUR % 24), ("SL", 12))
        self.assertAlmostEqual(t["stop"], 102.0204 * 0.98)
        self.assertAlmostEqual(t["pnl"] / START_CASH, -0.0202, delta=0.0002)
        t = self.trade(102, (102, 107, 101, 106))  # in the very first hour
        self.assertEqual((t["reason"], t["exit_time"] // HOUR % 24), ("TP", 11))
        self.assertAlmostEqual(t["pnl"] / START_CASH, 0.0398, delta=0.0002)
        self.assertEqual(self.trade(98, (98, 98, 94, 95))["reason"], "TP")
        self.assertEqual(self.trade(98, (98, 100, 97, 99))["reason"], "SL")
        self.assertEqual(self.trade(102, (102, 107, 99, 106))["reason"], "SL")  # both: assume the worse
        self.assertAlmostEqual(self.trade(102, (102, 102, 101, 101), (95, 96, 94, 95))["exit"], 95 * 0.9998)
        quiet = [(102, 102.5, 101.5, 102)] * 14
        t = self.trade(102, *quiet)
        self.assertEqual((t["reason"], t["exit_time"] // HOUR % 24), ("time", 20))

    def test_short_profits_when_price_falls(self):
        s = new_account(0)
        before = copy.deepcopy(s)
        start = 1_704_153_600_000
        bars = [Bar(start + h * HOUR, 100, 101, 99, 100) for h in range(8)]
        bars += [Bar(start + 8 * HOUR, 99, 99, 97, 97), Bar(start + 9 * HOUR, 97, 97, 90, 90)]
        s["opened"] = start
        step(s, bars)
        self.assertLess(s["qty"], 0)
        self.assertGreater(equity(s, 90), before["cash"])


if __name__ == "__main__":
    unittest.main()
