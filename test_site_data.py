import json
import unittest

from bot import DAY_MS, Account, Bar
from compare_fast import HOUR
from fast_bot import new_account
from site_data import build, thin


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

    def test_old_history_is_thinned(self):
        history = [[self.now - h * HOUR, h, h] for h in range(24 * 40, -1, -1)]
        kept = thin(history, self.now)
        self.assertEqual(kept[-1], history[-1])
        self.assertLess(len(kept), 24 * 14 + 30)
        self.assertEqual(kept, sorted(kept))
        self.assertEqual(thin(kept, self.now), kept)


if __name__ == "__main__":
    unittest.main()
