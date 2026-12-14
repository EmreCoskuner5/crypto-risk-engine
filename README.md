<div align="center">

# ⚛️ crypto-risk-engine

**An async crypto trading engine with a risk manager built first, and an honest scorecard of what the strategy actually does.**

**At a glance:** Python · asyncio · Bybit V5 · Prometheus + Grafana · Docker Compose · 134 pytest tests · GitHub Actions CI

**What it shows:** fail-safe risk management (stale-data handling, circuit breakers, exchange-side SL/TP) and reproducible, honestly reported backtesting.

[![CI](https://github.com/EmreCoskuner5/crypto-risk-engine/actions/workflows/ci.yml/badge.svg)](https://github.com/EmreCoskuner5/crypto-risk-engine/actions)
![Python 3.10+](https://img.shields.io/badge/python-3.10+-3776AB?logo=python&logoColor=white)
![Exchange: Bybit V5](https://img.shields.io/badge/exchange-Bybit%20V5-F7A600)
![Tests: 134 passing](https://img.shields.io/badge/tests-134%20passing-2ea44f)
![Status: research](https://img.shields.io/badge/status-research%20%C2%B7%20not%20profitable-lightgrey)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

[Results](#-results-at-a-glance) · [Live test](#-live-real-test) · [How it works](#-how-it-works) · [Methodology](#-methodology--how-real-are-these-numbers) · [Quick start](#-quick-start) · [Reproduce](#-reproduce-the-analysis)

</div>

---

> [!IMPORTANT]
> **The engine works; the 1h signal measured below has no edge, and live trading has moved to a slow [daily trend rule](#-daily-trend-rule-the-default-since-the-strategy-review) that is not proven either.** Over 12 months of real Bybit data the strategy loses on BTC, ETH and SOL, and its win rate sits well below the break-even rate on every asset. The 20-trade live demo log and the first 14-trade live real test of the current bot lost money too. The numbers below are published as they are, not tuned to look good. Use this repo as a solid execution/risk framework to test *your own* signals, not as a money printer.

## 📊 Results at a glance

12-month backtest on Bybit 1h klines (2025-11-18 → 2026-11-28), $10,000 start, 1% risk per trade, **realistic costs** (0.055% taker fee + 0.05% slippage per side).

| | BTC | ETH | SOL | Live demo log | Live real test² |
|---|---:|---:|---:|---:|---:|
| Trades | 176 | 234 | 276 | 20 | 14 |
| Win rate | 22.7% | 22.6% | 24.6% | 20.0% | 21.4% |
| 95% CI of win rate | 17–30% | 18–28% | 20–30% | 8–42% | 8–48% |
| **Break-even win rate** | 31.6% | 31.6% | 31.6% | 28.6%¹ | 23.9%³ |
| p (win rate > break-even) | 0.996 | 0.999 | 0.995 | n/a | n/a |
| Expectancy per trade | −0.19 R | −0.19 R | −0.08 R | −0.31 R | +0.02 R³ |
| Profit factor | 0.69 | 0.69 | 0.86 | 0.62 | 0.87 |
| **Net return** | **−36.4%** | **−48.2%** | **−28.6%** | **−$631** | **−$152** |
| Max drawdown | 44.4% | 55.3% | 30.3% | n/a | −$1,172 |
| Sharpe (annualised) | −2.29 | −2.72 | −1.28 | n/a | n/a |
| Buy & hold, same period | −36.4% | −47.4% | −50.3% | n/a | n/a |
| Beats random entries | 57% | 61% | **98%** | n/a | n/a |

<sub>¹ Live demo trades were logged without fees. R = 1% of equity risked per trade. Full numbers: [`docs/performance/report.json`](docs/performance/report.json).<br>
² Current bot on Bybit Demo, 2026-12-10 20:18 → 2026-12-12 18:41 CET, net of fees from Bybit's own closed-PnL records. Details in [Live real test](#-live-real-test).<br>
³ From the actual average win and loss after fees. R is each trade's own risk (0.5–0.75% of equity). The later losses were sized larger than the early wins, so the result is slightly positive in R but negative in dollars.</sub>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/performance/equity-dark.png">
  <img alt="12-month equity curves of the strategy vs buy and hold for BTC, ETH and SOL" src="docs/performance/equity-light.png">
</picture>

### What the data says

- **The win rate is the problem.** A 2% stop / 5% target bracket needs about **31.6%** winners after costs. The strategy wins 22–25% of the time, and even the top of every 95% confidence interval stays at or below break-even. With 176–276 trades per asset, this is not bad luck (p ≥ 0.995).
- **Costs matter.** Fees and slippage cost $760–$1,260 per asset over the year, roughly 8–13% of starting capital.
- **Better than chance on SOL, not on BTC/ETH.** Compared with 300 random-entry runs that use the same sizing, exits, fees and trade frequency, the signal beats 98% of them on SOL but only 57–61% on BTC and ETH. One strong result out of three assets is a hint worth investigating, not proof.
- **Stable losses, not one bad month.** Both halves of the year are negative on every asset (BTC −24% / −16%, ETH −25% / −31%, SOL −23% / −10%).
- **The live real test agrees so far.** 14 trades of the current bot won 21.4%, close to the backtest, and ended at −$152 after $243 of fees. All 11 losses were early cuts by a live-only circuit breaker.
- **The old "33% win-rate, +$100" case study was the first 6 of 20 trades.** The complete live demo log ended at **−$631** with 4 wins and 16 losses.

<table>
<tr>
<td width="50%">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/performance/winrate-dark.png">
  <img alt="Win rate with 95% confidence intervals versus the 31.6% break-even line" src="docs/performance/winrate-light.png">
</picture>
</td>
<td width="50%">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/performance/live-dark.png">
  <img alt="Cumulative PnL of 20 live demo trades ending at minus 631 dollars" src="docs/performance/live-light.png">
</picture>
</td>
</tr>
</table>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/performance/montecarlo-dark.png">
  <img alt="Distribution of returns from 300 random-entry runs per asset, with the strategy's return marked" src="docs/performance/montecarlo-light.png">
</picture>

---

## 📡 Live real test

The current bot runs around the clock on a cloud VM against **Bybit Demo Trading** (simulated money, real market prices). A test window starts after each code change that affects trading, and only trades opened inside the window count. One trade is one entry; net PnL comes from Bybit's own closed-PnL records, fees included.

**Window 1: 2026-12-10 20:18 → 2026-12-12 18:41 CET (46 hours)**

| | |
|---|---|
| Completed trades | 14, all shorts on BTC, ETH and SOL perpetuals |
| Wins / losses | 3 / 11 |
| **Win rate** | **21.4%** (95% CI 8–48%) |
| Break-even win rate (actual avg win and loss) | 23.9% |
| **Net PnL after fees** | **−$151.97** (wins +$1,020.01, losses −$1,171.96) |
| Fees | $242.62 (before fees: +$90.65) |
| Average win / average loss | +$340.00 (+1.38 R) / −$106.54 (−0.36 R) |
| Profit factor | 0.87 |
| Largest drawdown (closed trades) | −$1,172, 11 losses in a row |
| By symbol | SOL 1/5 (−$9.92) · BTC 1/5 (−$34.27) · ETH 1/4 (−$107.78) |
| Risk per trade | 0.5% of equity in risk-off, 0.75% in mixed regime |

**What happened**
- **The 3 wins were one market move.** Three shorts opened within 6 hours. Each took half its profit at 1.5 R and closed the rest on the trailing stop, still in profit.
- **All 11 losses came from the worst-performer circuit breaker**, not from a stop. When 3 positions are losing at once, the bot closes the worst one if it is down at least 0.5%. The losses were −0.26 R to −0.59 R; none reached its own 2% stop or its first target. The backtest has no such rule.
- **4 of those 11 closes were triggered by the bot's own entry**, 11–21 seconds after it. A fresh position is a few dollars red from spread and fee alone, so it counted as the third losing position. [PR #18](https://github.com/EmreCoskuner5/crypto-risk-engine/pull/18) fixed this: a position younger than 10 minutes no longer counts.
- **The sample is small and correlated.** 14 trades in one direction, on three coins that move together, amount to about two market bets. The 21% win rate is in line with the backtest; it neither confirms nor rules out an edge.

**Window 2: 2026-12-12 18:41 → 2026-12-14 CET, after PR #18.** Ended when live trading moved to the [daily trend rule](#-daily-trend-rule-the-default-since-the-strategy-review). 4 entries, 2 completed, both losses (net −$580.36, fees $42.52). The 2 still open were handed to the new rule and are not counted.

Reproduce window 1 (needs the Demo API key): `python scripts/analysis/live_review.py --since 2026-12-10T19:20:00 --until 2026-12-12T17:41:38`. The times are UTC; the start is one minute late on purpose, to skip two older positions that closed at the start of the window.

---

## 🐢 Daily trend rule (the default since the strategy review)

The 1h signal below traded about 700 times a year across the three coins and did not predict direction well enough to pay the fees. `live-trade` now runs a much slower rule ([`atomic_trader/trend.py`](atomic_trader/trend.py)):

- Once a day, after the UTC daily candle closes: **long** if the coin is higher than 30 days ago, **short** if lower.
- Size shrinks as volatility grows (20% annualised target per coin, a third of equity each, never above 1x).
- A position changes only when the direction flips or the size is more than 25% off.
- No take-profit or trailing stop. A 3% daily loss closes everything until the next UTC day, and a 25% stop on Bybit covers the time the bot is offline.

Backtest 2021-05-01 → 2026-12-13, fees, slippage and funding included; the intraday 3% daily limit is not modelled (`python scripts/analysis/trend_backtest.py`):

| Total | Per year | Sharpe | Max drawdown | Orders per year | Fees per year |
|---:|---:|---:|---:|---:|---:|
| +127% | +15.7% | 0.91 | −21% | 105 | 2.3% |

| 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---:|---:|---:|---:|---:|---:|
| +4% | +10% | +44% | −1% | +12% | +24% |

**Do not read this as proof of an edge.** The rule was picked from 16 candidates after seeing all of this data, the best of 16 rules with no edge would look this good about 13% of the time, and it was not the winner of the in-sample period. Only new live data can test it, and that takes months. The earlier engine still runs with `live-trade --strategy=intraday`; `paper-trade` and `PAPER_MODE=true` still simulate the 1h signal.

---

## 🧠 How it works

> This section describes the 1h-signal engine (`--strategy=intraday`). The daily trend rule needs only Bybit's REST API: daily candles, positions and orders.

```mermaid
graph LR
    subgraph Market data
        B[Binance WS<br/>20-level order book]
        BY[Bybit WS<br/>tickers · klines]
        BH[Bybit REST<br/>1h klines]
        YF[Yahoo Finance]
    end

    subgraph Engine
        DA[Data Aggregator] --> FS[Feature Store]
        FS --> LT[Live / Paper Trader]
        LT <--> RM[Risk Manager]
    end

    subgraph Execution
        EX[Bybit V5 REST<br/>USDT perpetuals · 1x]
    end

    B --> DA
    BY --> DA
    BH --> DA
    YF --> DA
    LT --> EX
    LT --> OBS[Prometheus · Grafana · CSV log]
```

**Signal: three confirmations before any entry**
1. **Volatility:** Bollinger band width below 5% (no entries during volatility blow-ups).
2. **Trend:** EMA(20) above / below EMA(50).
   Trend and volatility both come from closed Bybit 1h candles, computed by the backtest's own code (`atomic_trader/regime.py`). Live opens nothing if that data is over 15 minutes old.
3. **Order-book imbalance:** Binance 20-level OBI above +0.05 for longs, below −0.05 for shorts.

**Risk manager: the part that held up**
- 1% of equity risked per trade, sized from the stop distance (live, paper and backtest alike), cut by 25% in mixed and 50% in risk-off regimes.
- 3% daily loss limit on mark-to-market equity, reset at UTC midnight.
- 1-hour pause after 3 consecutive losses. Max 5 open positions. Minimum R:R of 1.95.
- No new entry on a symbol for 1 hour after its position closes, as in the backtest, which can re-enter only on the next 1h bar. This survives restarts.
- When 3 positions are losing at once, the worst one is closed if it is down at least 0.5%, at most once an hour. A position opened in the last 10 minutes is left out, so a fresh entry, red only by spread and fee, cannot close an older position.
- A restart never closes a position or moves its stop: the bot takes over its saved SL/TP, else the ones on Bybit, else the default 2% / 5%.
- Software SL/TP that keeps running when the data feed goes stale, plus exchange-side SL/TP on Bybit as a backstop if the bot itself goes offline.
- Trailing stop and partial take-profit (50% at 1.5R, stop moved to break-even, rest at 3R). The trail is 1.5× the 1-minute ATR, at least 1%; ATR comes from one exchange's closed 1-minute candles.

**Execution**
- Bybit V5, USDT linear perpetuals, 1x leverage, one-way mode. Bybit Demo Trading by default.
- Order quantities rounded to each instrument's lot step; fills read back from the exchange.
- `PAPER_MODE=true` simulates everything with live prices and never sends an order.

---

## 🔬 Methodology & how real are these numbers?

**What was done to keep the backtest honest**
- Real Bybit klines only. The analysis checks the last candle against the live ticker and refuses to run on the loader's synthetic fallback data.
- When a candle touches both the stop and the target, the **stop wins**.
- Take-profit fills at the target price, never better. An earlier version filled at the candle close, which was optimistic; that is now fixed.
- Bybit's real non-VIP taker fee (0.055%) plus 0.05% slippage on every entry and exit.
- Win-rate uncertainty shown as a Wilson 95% interval; PnL uncertainty from a 5,000-sample bootstrap.
- A random-entry Monte Carlo with identical execution answers "is the signal better than a coin flip?".

**Where the backtest is still not the live bot (read before trusting any number)**

| Gap | Effect |
|---|---|
| Historical order-book data isn't available, so the backtest uses **candle-body momentum as an OBI proxy** | The backtest does not test the live signal 1:1 |
| Backtest exits use a fixed 5% target and move the stop to break-even at +1R; live uses partial TPs and trailing | Live trade distribution will differ |
| Live still trims positions on extreme funding, a BTC/SPY divergence or a position risking over 1.5% of equity; the backtest does not | Rare in practice, but live can exit earlier |
| Live sizes by a multi-factor market regime (25% smaller when mixed; 50% smaller in risk-off, where only BTC may go long); the backtest always uses full size | Live risks less per trade in weak markets |
| Entries fill at the signal candle's close (1h bars) | Slightly optimistic vs. next-bar entry |
| Funding payments are not modelled | Can add or subtract ~0.01%/8h per position |
| The live demo log is short (20 trades) and came from an earlier bot version | Its confidence interval (8–42%) is too wide to conclude anything alone |
| The live real test so far is 14 correlated shorts over 2 days, shaped by a live-only circuit breaker | Its confidence interval (8–48%) is too wide to conclude anything alone |

**Bottom line:** the risk layer behaved as designed (every loss capped near 1R, daily-loss breakers fired when needed), but 1% risk per trade still compounds into a 30–55% drawdown when the signal is wrong more often than break-even allows, and the entry signal does not predict direction well enough to pay for a 2:5 bracket plus costs. A live edge would need a win rate above ~32% sustained over a few hundred trades.

---

## 🚀 Quick start

```bash
git clone https://github.com/EmreCoskuner5/crypto-risk-engine.git
cd crypto-risk-engine
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

**1. Get Bybit Demo API keys** (free, no deposit, no ID check)
1. Log in to [bybit.com](https://www.bybit.com) and switch to **Demo Trading** (profile menu, or [bybit.com/en/demo-trading](https://www.bybit.com/en/demo-trading)). You should see the orange *Demo Trading* tag.
2. Profile → **API** → *Create New Key* → **System-generated** → *API Transaction*, **Read-Write**, tick **Unified Trading** (Contract: Orders + Positions).
3. Store them without the secret ever appearing on screen:
   ```bash
   python scripts/utils/set_bybit_keys.py   # prompts for key/secret, writes .env, tests the connection
   ```

> Keys created outside Demo Trading belong to your **real** account and return `401` / `10003` on the demo endpoint. Never point `BYBIT_BASE_URL` at `api.bybit.com` unless you intend to trade real money.

**2. Run it**
```bash
python -m atomic_trader.cli test-bybit                 # check keys and balance
python -m atomic_trader.cli paper-trade --interval=10  # simulation only
./run.sh                                               # demo trading (PAPER_MODE=false), keeps the Mac awake
python dashboard.py                                    # local dashboard on http://127.0.0.1:8080
```

**Optional infrastructure**: TimescaleDB, ClickHouse, Redis, Prometheus and Grafana, all bound to `127.0.0.1`:
```bash
docker-compose up -d    # Grafana on http://127.0.0.1:3000 (admin / admin)
```
Without Docker the bot still runs and logs trades to `trade_history.csv`.

| Variable | Default | Purpose |
|---|---|---|
| `BYBIT_API_KEY` / `BYBIT_API_SECRET` | none | Bybit V5 credentials |
| `BYBIT_BASE_URL` | `https://api-demo.bybit.com` | Demo · `api-testnet.bybit.com` · `api.bybit.com` (real money) |
| `PAPER_MODE` | `false` | `true` = never send orders |
| `COINGLASS_API_KEY` | none | Optional, paid API; source is skipped when unset (client still targets legacy v2) |

---

## 🔁 Reproduce the analysis

```bash
python scripts/analysis/performance_report.py --months 12 --sims 300   # ~2 min, writes docs/performance/report.json
pip install matplotlib && python scripts/analysis/make_charts.py       # regenerates the charts above
python -m atomic_trader.cli backtest --months=12 --symbol=SOLUSDT      # single-asset backtest (1h signal)
python scripts/analysis/trend_backtest.py                             # daily trend rule, public data
python scripts/analysis/live_review.py --since 2026-11-29             # live/demo review: Bybit net PnL + trade journal (read-only)
```

Want to test your own idea? Change the entry rules in `atomic_trader/backtest/engine.py` (and the matching block in `live_trader.py`), rerun the report, and check one thing first: **does the win-rate interval clear the break-even line?**

---

## 🧪 Tests

```bash
pytest -q tests/     # 134 passed
```
Covers risk sizing, daily resets, circuit breakers, signal confirmation, backtest mechanics and the Bybit client (request signing, payloads, quantity rounding, error codes).

<details>
<summary><b>Project layout</b></summary>

```
atomic_trader/
├── data/            # Binance, Bybit (WS + 1h klines), Yahoo, CoinGlass sources + aggregator
├── features/        # in-memory feature store (OBI, regimes, ATR)
├── exchange/        # Bybit V5 REST client
├── backtest/        # kline loader + bar-by-bar engine
├── risk_manager.py
├── trend.py         # the daily trend rule (shared with its backtest)
├── trend_trader.py  # live loop for the daily trend rule (default)
├── live_trader.py   # 1h-signal execution loop (--strategy=intraday)
├── paper_trader.py
└── cli.py
scripts/
├── analysis/        # performance_report.py, make_charts.py, live_review.py
└── utils/           # set_bybit_keys.py, check_pnl.py, close_ghosts.py
docs/performance/    # report.json + README charts
```
</details>

## 🗺️ What would make it real

- [ ] Record live Binance order-book snapshots so the backtest can use the real OBI signal
- [ ] Model partial TPs, trailing stops and funding in the backtester to match the live bot
- [ ] Walk-forward parameter search with a held-out test period
- [ ] Look into why SOL beats random entries while BTC/ETH do not
- [ ] Trade on demo until ≥ 200 trades before considering real capital

## 🛡️ Disclaimer

Educational and research software. Nothing here is financial advice. Crypto derivatives can lose more than you expect, quickly. The results above show this strategy losing money; do not trade real funds with it.

## 📄 License

[MIT](LICENSE). The software is provided "as is", without warranty of any kind.
