import json
import unittest

from bot import DAY_MS, Account, Bar
from compare_fast import HOUR
from fast_bot import new_account
from site_data import build, thin, trade_path


class SiteDataTest(unittest.TestCase):
    def setUp(self):
        self.now = 1_800_000_000_000
        start = 1_704_153_600_000
        self.bars = [Bar(start + h * HOUR, 100, 101, 99, 100) for h in range(9)]
        self.fast = {**new_account(0), "price": 100.0}
        self.slow = {"config": {"starting_cash": 10000}, "accounts": {"GC=F": Account({}, 10000).s},
                     "prices": {"GC=F": 100.0}}

    def test_first_run(self):
        data = build(self.fast, self.slow, self.bars, {}, self.now, True)
        json.dumps(data)
        self.assertEqual(data["equity"], [[self.now, 10000, 10000]])
        self.assertEqual((data["signal"]["kind"], data["signal"]["high"]), ("plan", 101))

    def test_price_outage_keeps_old_prices(self):
        old = build(self.fast, self.slow, self.bars, {}, self.now, True)
        data = build(self.fast, self.slow, [], old, self.now + HOUR, False)
        self.assertEqual((data["bars"], data["signal"]), (old["bars"], old["signal"]))
        self.assertEqual(len(data["equity"]), 2)
        self.assertFalse(data["ok"])

    def test_trade_path_from_start_to_finish(self):
        t0 = 1_704_153_600_000
        prices = [100, 99, 98, 97, 101, 96, 95]
        bars = [Bar(t0 + h * HOUR, p, p, p, p) for h, p in enumerate(prices)]
        trade = {"side": "short", "entry": 100.0, "qty": 2.0, "entry_time": t0 + HOUR}
        live = trade_path(trade, [], bars[:4], t0 + 3 * HOUR + 600_000, 97)
        self.assertEqual(live, [[t0 + HOUR, 100, 0], [t0 + 2 * HOUR, 99, 2],
                                [t0 + 3 * HOUR, 98, 4], [t0 + 3 * HOUR + 600_000, 97, 6]])
        closed = {**trade, "exit_time": t0 + 6 * HOUR, "exit": 96.0, "pnl": 7.5}
        # The early hours are no longer in the fetched prices and come from the saved path.
        path = trade_path(closed, live, bars[3:], t0 + 9 * HOUR)
        self.assertEqual([p[2] for p in path], [0, 1.9, 3.8, 5.7, -2.4, 7.5])  # 0.50 of fees over 5 hours
        self.assertEqual(path[-1][0], t0 + 6 * HOUR)

    def test_open_fast_trade_reaches_the_website(self):
        self.fast.update(qty=-2.0, entry=101.0, entry_time=self.bars[5].time, cash=10202.0, before=10000.0)
        data = build(self.fast, self.slow, self.bars, {}, self.bars[-1].time + 60_000, True)
        json.dumps(data)
        path = data["accounts"][0]["position"]["path"]
        self.assertEqual((path[0][2], path[-1][2]), (0, 2))

    def test_open_profit_includes_overnight_fees(self):
        s = self.slow["accounts"]["GC=F"]
        s.update(qty=2.0, entry_price=90.0, entry_time=self.bars[0].time, stop=80.0,
                 cash=9815.0, cost=185.0)  # 180 to buy and 5 of fees since
        data = build(self.fast, self.slow, self.bars, {}, self.bars[-1].time + 60_000, True)
        slow = data["accounts"][1]
        self.assertAlmostEqual(slow["position"]["path"][-1][2], slow["equity"] - slow["start"])

    def test_trade_shows_when_prices_are_missing(self):
        old = build(self.fast, self.slow, self.bars, {}, self.now, True)
        self.fast.update(qty=-2.0, entry=101.0, entry_time=self.bars[8].time, cash=10202.0,
                         before=10000.0, price=99.0)
        data = build(self.fast, self.slow, [], old, self.now + HOUR, False)
        self.assertEqual((data["signal"]["kind"], data["signal"]["side"]), ("trade", "short"))
        self.assertEqual(data["accounts"][0]["position"]["path"][-1][1:], [99.0, 4.0])

    def test_old_history_is_thinned(self):
        history = [[self.now - h * HOUR, h, h] for h in range(24 * 40, -1, -1)]
        kept = thin(history, self.now)
        self.assertEqual(kept[-1], history[-1])
        self.assertLess(len(kept), 24 * 14 + 30)
        self.assertEqual(kept, sorted(kept))
        self.assertEqual(thin(kept, self.now), kept)


if __name__ == "__main__":
    unittest.main()
