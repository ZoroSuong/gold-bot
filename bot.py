"""Gold trend-following bot: backtest and paper trading only.

It uses public COMEX gold futures prices as a stand-in for XAUUSD, holds no API keys and cannot place real orders.

    python bot.py backtest   test the strategy on past prices
    python bot.py paper      trade live prices with fake money (Ctrl+C to stop)
    python bot.py status     show the paper account
"""
import argparse
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import namedtuple
from datetime import datetime, timezone
from pathlib import Path

if os.name == "nt":
    import msvcrt
else:
    import fcntl

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "paper_state.json"
API = "https://query1.finance.yahoo.com/v8/finance/chart/"
DAY_MS = 86_400_000
YEAR_MS = 365.25 * DAY_MS

Bar = namedtuple("Bar", "time open high low close")


def stamp(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M")


# ---------- price data ----------

def parse_bars(payload):
    """Daily bars from a Yahoo chart reply. Days with missing prices are skipped."""
    try:
        result = payload["chart"]["result"][0]
        quote = result["indicators"]["quote"][0]
        rows = zip(result["timestamp"], quote["open"], quote["high"], quote["low"], quote["close"])
    except (KeyError, IndexError, TypeError) as error:
        raise ValueError("price feed sent an unexpected reply") from error
    bars = {}
    for seconds, *prices in rows:
        if None not in prices:
            day = seconds * 1000 // DAY_MS * DAY_MS
            bars[day] = Bar(day, prices[0], max(prices), min(prices), prices[3])
    if len(bars) < 2:
        raise ValueError("price feed sent too few prices")
    return [bars[day] for day in sorted(bars)]


def fetch_bars(symbol, start_ms):
    """Daily bars from start_ms until now. The last one is still forming."""
    query = urllib.parse.urlencode({"period1": start_ms // 1000, "period2": int(time.time()) + 86400,
                                    "interval": "1d"})
    request = urllib.request.Request(f"{API}{urllib.parse.quote(symbol)}?{query}",
                                     headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return parse_bars(json.load(response))


def warmup_bars(cfg):
    return max(cfg["breakout_bars"], cfg["exit_bars"], cfg["trend_bars"], cfg["atr_bars"]) + 1


def warmup_ms(cfg):
    return 2 * warmup_bars(cfg) * DAY_MS  # double, because markets close at weekends


# ---------- strategy and simulated account ----------

class Account:
    """Simulated account for one symbol. Backtest and paper mode both use it.

    For each bar: on_open -> on_range (any number of times) -> on_close.
    A signal at one bar's close is filled at the next bar's open.
    """

    def __init__(self, cfg, cash, state=None):
        self.cfg = cfg
        self.s = state or {"cash": cash, "qty": 0.0, "stop": 0.0, "entry_time": None,
                           "entry_price": 0.0, "cost": 0.0, "pending": None,
                           "atr": 0.0, "opened": None, "closed": None, "trades": []}

    def equity(self, price):
        return self.s["cash"] + self.s["qty"] * price

    def on_open(self, bar):
        s = self.s
        if s["qty"]:  # overnight swap for every calendar day held
            swap = (s["qty"] * bar.open * self.cfg["swap_per_year"]
                    * (bar.time - s["opened"]) / YEAR_MS)
            s["cash"] -= swap
            s["cost"] += swap
        order, s["pending"], s["opened"] = s["pending"], None, bar.time
        if order == "buy" and not s["qty"]:
            self._buy(bar)
        elif order == "sell" and s["qty"]:
            self._sell(bar, bar.open, "trend exit")

    def on_range(self, bar):
        s = self.s
        if s["qty"] and bar.low <= s["stop"]:
            # If price gapped through the stop, the fill is the worse open price.
            self._sell(bar, min(s["stop"], bar.open), "stop")

    def on_close(self, history):
        """history ends with the bar that just closed."""
        s, cfg, bar = self.s, self.cfg, history[-1]
        s["closed"] = bar.time
        if len(history) < warmup_bars(cfg):
            return
        n = cfg["atr_bars"]
        atr = sum(max(b.high, p.close) - min(b.low, p.close)
                  for p, b in zip(history[-n - 1:-1], history[-n:])) / n
        s["atr"] = atr
        if s["qty"]:
            s["stop"] = max(s["stop"], bar.close - cfg["stop_atr"] * atr)
            if bar.close < min(b.low for b in history[-cfg["exit_bars"] - 1:-1]):
                s["pending"] = "sell"
        else:
            breakout = bar.close > max(b.high for b in history[-cfg["breakout_bars"] - 1:-1])
            trend = sum(b.close for b in history[-cfg["trend_bars"]:]) / cfg["trend_bars"]
            if breakout and bar.close > trend:
                s["pending"] = "buy"

    def _buy(self, bar):
        s, cfg = self.s, self.cfg
        price = bar.open * (1 + cfg["slippage"])
        distance = cfg["stop_atr"] * s["atr"]
        if distance <= 0:
            return
        by_risk = s["cash"] * cfg["risk_per_trade"] / distance
        affordable = s["cash"] / (price * (1 + cfg["fee"]))  # never borrows
        qty = min(by_risk, affordable)
        cost = qty * price * (1 + cfg["fee"])
        s.update(cash=s["cash"] - cost, qty=qty, cost=cost, stop=price - distance,
                 entry_price=price, entry_time=bar.time)

    def _sell(self, bar, raw_price, reason):
        s, cfg = self.s, self.cfg
        price = raw_price * (1 - cfg["slippage"])
        proceeds = s["qty"] * price * (1 - cfg["fee"])
        s["trades"].append({"entry_time": s["entry_time"], "exit_time": bar.time,
                            "entry": s["entry_price"], "exit": price, "qty": s["qty"],
                            "pnl": proceeds - s["cost"], "reason": reason})
        s.update(cash=s["cash"] + proceeds, qty=0.0, cost=0.0, stop=0.0,
                 entry_price=0.0, entry_time=None, pending=None)


# ---------- backtest ----------

def run_backtest(bars, cfg, cash, start_ms):
    """bars must all be closed. Returns the account and [(time, equity)]."""
    account, curve, window = Account(cfg, cash), [], warmup_bars(cfg)
    for i, bar in enumerate(bars):
        if bar.time < start_ms:
            continue
        account.on_open(bar)
        account.on_range(bar)
        account.on_close(bars[max(0, i + 1 - window):i + 1])
        curve.append((bar.time, account.equity(bar.close)))
    return account, curve


def combine(curves):
    """Add account curves together over the times they all share."""
    maps = [dict(c) for c in curves]
    times = sorted(set(maps[0]).intersection(*maps[1:]))
    return [(t, sum(m[t] for m in maps)) for t in times]


def curve_stats(curve):
    first, last = curve[0], curve[-1]
    peak, drawdown = first[1], 0.0
    for _, value in curve:
        peak = max(peak, value)
        drawdown = max(drawdown, 1 - value / peak)
    growth = last[1] / first[1]
    years = (last[0] - first[0]) / YEAR_MS
    return {"return": growth - 1, "yearly": growth ** (1 / years) - 1 if years > 0.1 else 0.0,
            "drawdown": drawdown}


def backtest(cfg):
    start = int(datetime.fromisoformat(cfg["backtest_start"])
                .replace(tzinfo=timezone.utc).timestamp() * 1000)
    share = cfg["starting_cash"] / len(cfg["symbols"])
    curves, holds, trades = [], [], []
    for symbol in cfg["symbols"]:
        print(f"Downloading {symbol}...")
        bars = fetch_bars(symbol, start - warmup_ms(cfg))[:-1]
        account, curve = run_backtest(bars, cfg, share, start)
        live = [b for b in bars if b.time >= start]
        coins = share / (live[0].open * (1 + cfg["slippage"]) * (1 + cfg["fee"]))
        curves.append(curve)
        holds.append([(b.time, coins * b.close) for b in live])
        trades += account.s["trades"]
    bot, hold = combine(curves), combine(holds)
    mid = len(bot) // 2
    print(f"\n{', '.join(cfg['symbols'])} daily  "
          f"{stamp(bot[0][0])} to {stamp(bot[-1][0])} UTC\nBot pays spread, slippage and overnight swap; buy & hold pays no swap\n")
    print(f"{'':<24}{'total':>10}{'per year':>10}{'worst drop':>12}")
    for label, part in (("Whole period", slice(None)), ("First half", slice(0, mid)),
                        ("Second half", slice(mid, None))):
        for name, curve in (("bot", bot), ("buy & hold", hold)):
            r = curve_stats(curve[part])
            print(f"{label + ' ' + name:<24}{r['return']:>10.1%}{r['yearly']:>10.1%}"
                  f"{r['drawdown']:>12.1%}")
    wins = sum(t["pnl"] for t in trades if t["pnl"] > 0)
    losses = -sum(t["pnl"] for t in trades if t["pnl"] <= 0)
    if trades:
        won = sum(t["pnl"] > 0 for t in trades)
        factor = f"{wins / losses:.2f}" if losses else "n/a"
        print(f"\n{len(trades)} closed trades, {won / len(trades):.0%} won, "
              f"${factor} won per $1 lost")
    print(f"${cfg['starting_cash']:,.0f} became ${bot[-1][1]:,.0f} "
          f"(buy & hold: ${hold[-1][1]:,.0f})")


# ---------- paper trading ----------

def advance(account, bars):
    """Feed fetched bars to the account; the last bar is still forming.

    Safe to call repeatedly, and catches up on bars missed while switched off.
    Returns messages describing what happened.
    """
    s, messages = account.s, []
    for i, bar in enumerate(bars):
        if s["closed"] is not None and bar.time <= s["closed"]:
            continue
        had, sold = s["qty"], len(s["trades"])
        if s["opened"] != bar.time:
            account.on_open(bar)
            if s["qty"] and not had:
                messages.append(f"BUY {s['qty']:.6f} at {s['entry_price']:,.2f}, "
                                f"stop {s['stop']:,.2f}")
        account.on_range(bar)
        for t in s["trades"][sold:]:
            messages.append(f"SELL {t['qty']:.6f} at {t['exit']:,.2f} ({t['reason']}), "
                            f"profit {t['pnl']:+,.2f}")
        if i < len(bars) - 1:
            account.on_close(bars[max(0, i + 1 - warmup_bars(account.cfg)):i + 1])
    return messages


def save_state(state, path=STATE_FILE):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.replace(temp, path)


def load_state():
    return json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else None


def poll(cfg, state):
    window = warmup_bars(cfg)
    messages = []
    for symbol in cfg["symbols"]:
        saved = state["accounts"].get(symbol)
        now = int(time.time() * 1000)
        since = saved["closed"] if saved else now
        bars = fetch_bars(symbol, since - warmup_ms(cfg))
        if saved:
            account = Account(cfg, 0, saved)
        else:  # new account: start from the latest closed bar, ignore older ones
            account = Account(cfg, cfg["starting_cash"] / len(cfg["symbols"]))
            account.on_close(bars[-1 - window:-1])
            account.s["pending"] = None  # today's open has passed; wait for the next signal
        done = len(account.s["trades"])
        messages += [f"{symbol}: {m}" for m in advance(account, bars)]
        for trade in account.s["trades"][done:]:
            if trade["reason"] == "stop" and trade["exit_time"] == bars[-1].time:
                trade["closed_at"] = now  # exit_time is only the day; the stop was hit just now
        state["accounts"][symbol] = account.s
        state["prices"][symbol] = bars[-1].close
        save_state(state)
    return messages


def summary(state):
    total, lines = 0.0, []
    for symbol, s in state["accounts"].items():
        price = state["prices"][symbol]
        total += s["cash"] + s["qty"] * price
        position = (f"holding {s['qty']:.6f} from {s['entry_price']:,.2f}, stop {s['stop']:,.2f}"
                    if s["qty"] else "no position")
        lines.append(f"  {symbol} at {price:,.2f}: {position}, {len(s['trades'])} closed trades")
    start = state["config"]["starting_cash"]
    return "\n".join([f"Paper account ${total:,.2f} ({total / start - 1:+.2%})"] + lines)


def lock_paper(name="paper.lock"):
    """Allow one copy of a paper bot at a time. The lock is freed when the bot stops."""
    lock = open(ROOT / name, "w")
    try:
        if os.name == "nt":
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise SystemExit("The paper bot is already running in another window.")
    return lock


def paper(cfg, once=False):
    lock = lock_paper()  # held until this function ends
    fixed = {k: v for k, v in cfg.items() if k not in ("poll_seconds", "backtest_start")}
    state = load_state() or {"config": fixed, "accounts": {}, "prices": {}}
    if state["config"] != fixed:
        raise SystemExit("config.json changed since this paper account started. Undo the change, "
                         f"or rename {STATE_FILE.name} to start a new account.")
    print("Paper trading with fake money. Ctrl+C to stop; progress is saved.")
    shown = None
    while True:
        try:
            messages = poll(cfg, state)
            for message in messages:
                print(f"[{datetime.now():%Y-%m-%d %H:%M}] {message}")
            bar = max(s["opened"] for s in state["accounts"].values())
            if messages or bar != shown:
                print(f"[{datetime.now():%Y-%m-%d %H:%M}] {summary(state)}", flush=True)
                shown = bar
        except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError) as error:
            if once:
                raise
            print(f"[{datetime.now():%Y-%m-%d %H:%M}] Price feed problem, will retry: {error}")
        if once:
            return
        time.sleep(cfg["poll_seconds"])


def main():
    parser = argparse.ArgumentParser(description="Gold backtest and paper trading bot")
    parser.add_argument("command", choices=["backtest", "paper", "status"])
    parser.add_argument("--once", action="store_true", help="paper: check the market once and exit")
    args = parser.parse_args()
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    if args.command == "backtest":
        backtest(cfg)
    elif args.command == "paper":
        try:
            paper(cfg, args.once)
        except KeyboardInterrupt:
            print("\nStopped. Progress is saved.")
    else:
        state = load_state()
        print(summary(state) if state and state["accounts"] else "No paper account yet.")


if __name__ == "__main__":
    main()
