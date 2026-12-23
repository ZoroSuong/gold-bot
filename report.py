"""Alert when a paper position opens or closes, and keep the trade journal (TRADES.md).

    python report.py          post new alerts to the GitHub issue (used by the cloud run)
    python report.py --dry    only print what would be posted
"""
import json
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

from bot import DAY_MS, ROOT, save_state
from fast_bot import levels

SEEN = ROOT / "report_state.json"
USER, LOCAL_HOURS = "ZoroSuong", 7
# name: (state file, share of trades won and $ won per $1 lost in the backtest)
BOTS = {"Fast bot": ("fast_paper_state.json", "49-50% won, $0.99-1.16 won per $1 lost"),
        "Slow bot": ("paper_state.json", "50% won, $1.76 won per $1 lost")}
ENOUGH_TRADES = 30
CLOSES = "03:00 your time"


def when(ms):
    local = datetime.fromtimestamp(ms / 1000, timezone.utc) + timedelta(hours=LOCAL_HOURS)
    return f"{local:%a %d %b %Y, %H:%M} your time"


def account(state):
    """One view of both bots' saved files: (closed trades, open position or None)."""
    if "accounts" in state:  # slow bot
        s = next(iter(state["accounts"].values()))
        trades = [{"side": "long", **t, "exit_time": t.get("closed_at", t["exit_time"])}
                  for t in s["trades"]]
        entry, stop, tp = s["entry_price"], s["stop"], None
    else:
        s, trades, entry = state, state["trades"], state["entry"]
        stop, tp = s.get("stop"), s.get("tp")
    position = {"side": "long" if s["qty"] > 0 else "short", "entry": entry, "stop": stop, "tp": tp,
                "entry_time": s["entry_time"], "qty": abs(s["qty"])} if s["qty"] else None
    return trades, position


def record(trades):
    won = [t["pnl"] for t in trades if t["pnl"] > 0]
    lost = -sum(t["pnl"] for t in trades if t["pnl"] <= 0)
    ratio = f"${sum(won) / lost:.2f} won per $1 lost" if lost else "no losses yet"
    return f"{len(won)} won, {len(trades) - len(won)} lost ({len(won) / len(trades):.0%} won), {ratio}"


def opened_text(name, p):
    text = (f"**{name} opened a position: {'BUY' if p['side'] == 'long' else 'SELL'}** "
            f"at {p['entry']:,.2f}, {when(p['entry_time'])} (fake money).")
    if p.get("stop"):
        text += (f"\n\n- **Entry:** {p['entry']:,.2f}\n- **SL:** {p['stop']:,.2f}\n- **TP:** "
                 + (f"{p['tp']:,.2f}" if p.get("tp") else "none, it follows the trend"))
        if name == "Fast bot":
            text += f"\n- **Closes:** {CLOSES} if neither is hit"
    return text


def signal_text(s):
    """The day's two possible trades. The real entry is a little different: the next hour's price."""
    def line(word, move, side, price):
        stop, tp = levels(side, price)
        return f"- **{word}** if an hour closes {move} **{price:,.2f}**: SL about {stop:,.2f}, TP about {tp:,.2f}"
    return ("**Today's gold signal is ready** (fake money, not proven to make money).\n\n"
            + line("BUY", "above", 1, s["high"]) + "\n" + line("SELL", "below", -1, s["low"])
            + f"\n\nWhichever comes first, before 22:00 your time. One trade at most. It closes at {CLOSES} "
              "if neither SL nor TP is hit.")


ENDS = {"SL": " It hit the SL.", "TP": " It hit the TP."}


def new_alerts(name, trades, position, seen):
    """Alerts not sent yet. Updates seen, so calling again gives nothing new."""
    alerts = []
    for i in range(seen["closed"], len(trades)):
        t = trades[i]
        if seen["open"] != t["entry_time"]:
            alerts.append(opened_text(name, t))
        total = sum(x["pnl"] for x in trades[:i + 1])
        alerts.append(f"**{name} closed its position: {'WON' if t['pnl'] > 0 else 'LOST'} "
                      f"${abs(t['pnl']):,.2f}** (fake money). In at {t['entry']:,.2f}, out at "
                      f"{t['exit']:,.2f}, {when(t['exit_time'])}.{ENDS.get(t.get('reason'), '')}\n\n"
                      f"So far: {record(trades[:i + 1])}. Total {total:+,.2f}.")
    seen["closed"] = len(trades)
    if position and seen["open"] != position["entry_time"]:
        alerts.append(opened_text(name, position))
    seen["open"] = position["entry_time"] if position else None
    return alerts


def price(p):
    return f"{p:,.2f}" if p else "none"


def journal(accounts):
    lines = ["# Trade journal (fake money)", ""]
    for name, (trades, position) in accounts.items():
        lines += [f"## {name}", ""]
        if position:
            lines += [opened_text(name, position), ""]
        if not trades:
            lines += ["No closed trades yet.", ""]
            continue
        lines += [f"- **Live:** {record(trades)}, total {sum(t['pnl'] for t in trades):+,.2f}",
                  f"- **Backtest:** {BOTS[name][1]}"]
        for side, word in (("long", "Buys"), ("short", "Sells")):
            part = [t for t in trades if t["side"] == side]
            if part:
                lines.append(f"- **{word}:** {record(part)}")
        if len(trades) < ENOUGH_TRADES:
            lines.append(f"- Only {len(trades)} trades: too few to judge. "
                         f"Look again at {ENOUGH_TRADES}.")
        lines += ["", "| Opened | Closed | Side | In | SL | TP | Out | Result |", "|---|---|---|---|---|---|---|---|"]
        lines += [f"| {when(t['entry_time'])[:-10]} | {when(t['exit_time'])[:-10]} | "
                  f"{'BUY' if t['side'] == 'long' else 'SELL'} | {t['entry']:,.2f} | "
                  f"{price(t.get('stop'))} | {price(t.get('tp'))} | {t['exit']:,.2f} | {t['pnl']:+,.2f} |" for t in reversed(trades)]
        lines.append("")
    return "\n".join(lines)


def gh(*args, text):
    done = subprocess.run(["gh", *args, "--body-file", "-"], input=text, text=True,
                          encoding="utf-8", capture_output=True)
    if done.returncode:
        raise SystemExit(f"Could not send the alert: {done.stderr}")
    return done.stdout.strip()


def main():
    dry = "--dry" in sys.argv
    seen = json.loads(SEEN.read_text(encoding="utf-8")) if SEEN.exists() else {"issue": None}
    accounts, alerts = {}, []
    for name, (file, _) in BOTS.items():
        if (ROOT / file).exists():
            accounts[name] = account(json.loads((ROOT / file).read_text(encoding="utf-8")))
            memory = seen.setdefault(name, {"closed": 0, "open": None})
            alerts += new_alerts(name, *accounts[name], memory)
    site = ROOT / "docs" / "data.json"
    signal = (json.loads(site.read_text(encoding="utf-8")).get("signal") if site.exists() else None) or {}
    if (signal.get("kind") == "plan" and signal["day"] != seen.get("signal")
            and signal["day"] // DAY_MS == time.time() * 1000 // DAY_MS):
        alerts.append(signal_text(signal))
        seen["signal"] = signal["day"]
    if dry:
        print("\n---\n".join(alerts) or "No new alerts.")
        print("\n" + journal(accounts))
        return
    if not seen["issue"]:
        url = gh("issue", "create", "--title", "Gold bot alerts", text=(
            f"@{USER} alerts are on. You get a message here when a paper position opens, and "
            "another with the result when it closes.\n\nFake money and practice only: these "
            "strategies are not proven to make money."))
        seen["issue"] = url.rsplit("/", 1)[1]
        save_state(seen, SEEN)
    if not seen.get("locked"):  # only the owner and the bot may comment
        done = subprocess.run(["gh", "issue", "lock", seen["issue"]], capture_output=True, text=True)
        seen["locked"] = done.returncode == 0
    if not seen.get("site"):
        alerts.append("Your website is online: https://zorosuong.github.io/gold-bot/")
        seen["site"] = True
    if alerts:
        gh("issue", "comment", seen["issue"], text=f"@{USER} " + "\n\n---\n\n".join(alerts))
    save_state(seen, SEEN)
    (ROOT / "TRADES.md").write_text(journal(accounts), encoding="utf-8", newline="\n")
    print(f"{len(alerts)} alerts sent")


if __name__ == "__main__":
    main()
