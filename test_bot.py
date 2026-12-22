import random
import unittest

from bot import DAY_MS, YEAR_MS, Account, Bar, advance, curve_stats, parse_bars, run_backtest, warmup_bars

CFG = {"fee": 0.001, "swap_per_year": 0.06, "slippage": 0.0005, "risk_per_trade": 0.02, "breakout_bars": 10,
       "exit_bars": 5, "trend_bars": 20, "atr_bars": 5, "stop_atr": 3.0}


def random_bars(n, seed):
    rng, price, bars = random.Random(seed), 100.0, []
    for i in range(n):
        open_ = price * (1 + rng.gauss(0, 0.003))
        close = open_ * (1 + rng.gauss(0.0003, 0.02))
        high = max(open_, close) * (1 + abs(rng.gauss(0, 0.005)))
        low = min(open_, close) * (1 - abs(rng.gauss(0, 0.005)))
        bars.append(Bar(i * DAY_MS, open_, high, low, close))
        price = close
    return bars


class BotTest(unittest.TestCase):
    def holding(self, stop=90.0):
        account = Account(CFG, 1000)
        account.s.update(cash=0.0, qty=10.0, cost=1000.0, stop=stop, entry_price=100.0, entry_time=0,
                         opened=0)
        return account

    def test_stop_fills_at_stop_after_costs(self):
        account = self.holding()
        account.on_range(Bar(1, 95, 96, 89, 94))
        self.assertAlmostEqual(account.s["cash"], 10 * 90 * 0.9995 * 0.999)
        self.assertEqual(account.s["qty"], 0)

    def test_gap_through_stop_fills_at_worse_open(self):
        account = self.holding()
        account.on_range(Bar(1, 80, 85, 78, 84))
        self.assertAlmostEqual(account.s["trades"][0]["exit"], 80 * 0.9995)

    def test_position_size_limits_loss_and_never_borrows(self):
        for atr in (5.0, 0.01):
            account = Account(CFG, 1000)
            account.s.update(pending="buy", atr=atr)
            account.on_open(Bar(1, 100, 101, 99, 100))
            self.assertGreaterEqual(account.s["cash"], -1e-9)
            risk = account.s["qty"] * (account.s["entry_price"] - account.s["stop"])
            self.assertLessEqual(risk, 20 + 1e-9)

    def test_money_adds_up(self):
        account, _ = run_backtest(random_bars(3000, 1), CFG, 1000, 0)
        self.assertGreater(len(account.s["trades"]), 20)
        total = 1000 + sum(t["pnl"] for t in account.s["trades"]) - account.s["cost"]
        self.assertAlmostEqual(account.s["cash"], total, places=6)

    def test_paper_matches_backtest(self):
        """Polling half-formed bars, with outages, must give the backtest's trades."""
        window = warmup_bars(CFG)
        for seed in range(5):
            bars, rng = random_bars(1200, seed), random.Random(seed)
            expected, _ = run_backtest(bars[:-1], CFG, 1000, 0)
            account = Account(CFG, 1000)
            for i, b in enumerate(bars):
                if i < len(bars) - 1 and rng.random() < 0.3:
                    continue  # bot was offline for this bar
                start = max(0, (account.s["closed"] or 0) // DAY_MS - window - 2)
                partial = Bar(b.time, b.open, max(b.open, b.close), min(b.open, b.close), b.close)
                just_opened = Bar(b.time, b.open, b.open, b.open, b.open)
                for forming in (just_opened, partial, b):
                    advance(account, bars[start:i] + [forming])
            done = [t for t in account.s["trades"] if t["exit_time"] < bars[-1].time]
            self.assertGreater(len(done), 5)
            self.assertEqual(done, expected.s["trades"])

    def test_swap_charged_for_calendar_days(self):
        account = self.holding()
        account.on_open(Bar(3 * DAY_MS, 100, 100, 100, 100))  # Friday to Monday
        swap = 10 * 100 * 0.06 * 3 * DAY_MS / YEAR_MS
        self.assertAlmostEqual(account.s["cash"], -swap)
        self.assertAlmostEqual(account.s["cost"], 1000 + swap)

    def test_bad_feed_rows(self):
        quote = {"open": [1, None, 3], "high": [2, 2, 3], "low": [1, 1, 2], "close": [2, 1, 4]}
        reply = {"chart": {"result": [{"timestamp": [18000, 104400, 190800],
                                       "indicators": {"quote": [quote]}}]}}
        self.assertEqual(parse_bars(reply), [Bar(0, 1, 2, 1, 2), Bar(2 * DAY_MS, 3, 4, 2, 4)])
        with self.assertRaises(ValueError):
            parse_bars({"chart": {"result": None}})

    def test_drawdown(self):
        self.assertAlmostEqual(curve_stats([(0, 100), (1, 200), (2, 150)])["drawdown"], 0.25)


if __name__ == "__main__":
    unittest.main()
