import copy
import unittest

from bot import Account
from fast_bot import new_account
from report import account, journal, new_alerts, signal_text

HOUR = 3_600_000


def trade(n, pnl, side="long"):
    return {"side": side, "entry_time": n * 24 * HOUR, "exit_time": (n * 24 + 5) * HOUR,
            "entry": 3600.0, "exit": 3610.0, "pnl": pnl}


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.seen = {"closed": 0, "open": None}

    def alerts(self, trades, position=None):
        return new_alerts("Fast bot", trades, position, self.seen)

    def test_open_then_close_alerts_once_each(self):
        t = trade(1, 25.0, "short")
        position = {**t, "stop": 3672.0, "tp": 3456.0}
        self.assertEqual(self.alerts([]), [])
        first = self.alerts([], position)
        self.assertEqual(len(first), 1)
        self.assertIn("**SL:** 3,672.00\n- **TP:** 3,456.00", first[0])
        self.assertIn("SELL** at 3,600.00", first[0])
        self.assertEqual(self.alerts([], position), [])
        second = self.alerts([t])
        self.assertEqual(len(second), 1)
        self.assertIn("WON $25.00", second[0])
        self.assertEqual(self.alerts([t]), [])

    def test_missed_runs_still_report_everything(self):
        alerts = self.alerts([trade(1, 25.0), trade(2, -10.0)], {**trade(3, 0), "stop": None})
        self.assertEqual(["opened" in a for a in alerts], [True, False, True, False, True])
        self.assertIn("LOST $10.00", alerts[3])
        self.assertIn("1 won, 1 lost (50% won), $2.50 won per $1 lost. Total +15.00", alerts[3])

    def test_reads_both_bots_real_formats(self):
        fast = new_account(0)
        self.assertEqual(account(fast), ([], None))
        fast.update(qty=-2.0, entry=3600.0, entry_time=HOUR)
        self.assertEqual(account(fast)[1]["side"], "short")
        slow = Account({}, 10000).s
        self.assertEqual(account({"accounts": {"GC=F": slow}}), ([], None))
        slow = copy.deepcopy(slow)
        slow.update(qty=1.0, entry_price=3600.0, entry_time=HOUR, stop=3500.0)
        self.assertIn("**SL:** 3,500.00\n- **TP:** none", self.alerts(*account({"accounts": {"GC=F": slow}}))[0])

    def test_signal(self):
        text = signal_text({"high": 3600.0, "low": 3500.0})
        self.assertIn("above **3,600.00**: SL about 3,528.00, TP about 3,744.00", text)
        self.assertIn("below **3,500.00**: SL about 3,570.00, TP about 3,360.00", text)

    def test_journal(self):
        text = journal({"Fast bot": ([trade(1, 25.0), trade(2, -10.0, "short")], None),
                        "Slow bot": ([], None)})
        self.assertIn("Only 2 trades: too few to judge", text)
        self.assertIn("| BUY | 3,600.00 | none | none | 3,610.00 | +25.00 |", text)
        self.assertIn("No closed trades yet.", text)


if __name__ == "__main__":
    unittest.main()
