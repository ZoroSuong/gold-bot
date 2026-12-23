# Gold paper-trading bot

Trades gold with **fake money**. It has no broker connection and cannot place real orders.
Needs only Python 3, with nothing to install.

```powershell
python bot.py backtest   # test the strategy on past prices
python bot.py paper      # trade current prices with fake money, Ctrl+C to stop
python bot.py status     # show the paper account
python compare.py        # compare with other well-known strategies
python test_bot.py       # run the tests
```

## Strategy

It checks daily candles and only buys (no shorting, no leverage).

- **Buy** when price closes above its highest point of the last 55 days and above its 200-day average.
- **Sell** when price closes below its lowest point of the last 20 days, or hits a stop that trails 3x the average daily range (ATR) below price.
- **Size** each trade so that hitting the first stop loses about 2% of the account. Costs and price gaps can make it more.

Change any of this in `config.json`.

## Good to know

- Prices are COMEX gold futures (`GC=F`) from Yahoo, a close stand-in for XAUUSD. They can be delayed and differ from your broker's price by some dollars.
- Yahoo's older futures data has many days with no high/low range, so early backtest years are less reliable.
- Assumed costs: 0.05% per buy or sell for spread and slippage, and 6% a year for overnight swap. Check your broker's real numbers.
- Expect few trades: about three a year.
- After a break, `paper` replays missed days as if it had been on.
- Changing settings until the backtest looks great usually finds luck, not an edge.
- To start a new paper account, rename `paper_state.json`.

## Other strategies tested (December 2026)

`compare.py` ranks seven other common strategies on 2006-2015, then checks them on 2016 onwards,
using two price sources. The best one in the early years did not stay best on either source, so the bot
keeps its original strategy. It had the steadiest results for its risk after 2016, but low returns.
No strategy earned more than simply holding gold after 2016, even when holding pays overnight swap.

## Running in the cloud

GitHub runs both bots about once an hour, and more often on weekdays from 07:00 to 21:00 UTC (`.github/workflows/bots.yml`), whether or not the PC is on.
Each run catches up on missed prices and saves the accounts and `STATUS.md` in this repository.

- **Website (Evodia):** https://zorosuong.github.io/gold-bot/ (`docs/index.html`, drawn from `docs/data.json`).
- **See results:** open `STATUS.md` on GitHub, or double-click `check_bots.cmd` on the PC.
- **Alerts:** `report.py` comments on the "Gold bot alerts" issue with the day's signal, and when a position opens and closes.
- **Journal:** `TRADES.md` lists every trade and compares live results with the backtest.
- **Do not run `paper` on the PC too**, or there will be two different sets of results.
- **Stop it:** GitHub > Actions > Paper bots > menu > Disable workflow.

## Fast bot (experiment, unproven)

`fast_bot.py` is a separate bot with its own $10,000 of fake money. It averages 3 to 4 trades a week.
Commands: `python fast_bot.py backtest`, `paper` or `status`. Tests: `python test_fast_bot.py`.

- **Rule (London breakout):** note the high and low from 00:00 to 07:00 UTC. If an hour then closes above
  the high, buy; below the low, sell short. One trade a day, closed at 20:00 UTC. No trades on US holidays, when gold closes early. All-in, no leverage.
- **SL 2% and TP 4%** from the entry since 23 December 2026, for safety, not for more profit: `compare_sltp.py`
  found no setting that beat having none in every test. The first trade had neither.
- **Results (holidays included):** slightly lost money overall on PAXG (gold token) 2020-2026, with losing early years and a
  good 2026. Gained on the last two years of gold futures.
- **Why this rule:** `compare_fast.py` ranked nine rules on 2020-2023. The winner lost heavily afterwards,
  so this one was picked with hindsight, for its trade count and recent results. Expect worse than the
  recent numbers.
- **Daily signal:** `python fast_bot.py status` shows today's buy and sell levels, or the trade that triggered,
  or NO TRADE. For practice only.
- Prices arrive about 10 minutes late, so paper fills are a little better than real ones would be.
