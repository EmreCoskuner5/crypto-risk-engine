<div align="center">

# ⚛️ crypto-risk-engine

**An async crypto trading engine with a risk manager built first, and an honest scorecard of what the strategy actually does.**

**At a glance:** Python · asyncio · Bybit V5 · Prometheus + Grafana · Docker Compose · 120 pytest tests · GitHub Actions CI

**What it shows:** fail-safe risk management (stale-data handling, circuit breakers, exchange-side SL/TP) and reproducible, honestly reported backtesting.

[![CI](https://github.com/EmreCoskuner5/crypto-risk-engine/actions/workflows/ci.yml/badge.svg)](https://github.com/EmreCoskuner5/crypto-risk-engine/actions)
![Python 3.10+](https://img.shields.io/badge/python-3.10+-3776AB?logo=python&logoColor=white)
![Exchange: Bybit V5](https://img.shields.io/badge/exchange-Bybit%20V5-F7A600)
![Tests: 120 passing](https://img.shields.io/badge/tests-120%20passing-2ea44f)
![Status: research](https://img.shields.io/badge/status-research%20%C2%B7%20not%20profitable-lightgrey)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

[Results](#-results-at-a-glance) · [How it works](#-how-it-works) · [Methodology](#-methodology--how-real-are-these-numbers) · [Quick start](#-quick-start) · [Reproduce](#-reproduce-the-analysis)

</div>

---

> [!IMPORTANT]
> **The engine works; the current signal has no edge.** Over 12 months of real Bybit data the strategy loses on BTC, ETH and SOL, and its win rate sits well below the break-even rate on every asset. The 20-trade live demo record lost money too. The numbers below are published as they are, not tuned to look good. Use this repo as a solid execution/risk framework to test *your own* signals, not as a money printer.

## 📊 Results at a glance

12-month backtest on Bybit 1h klines (2025-11-18 → 2026-11-28), $10,000 start, 1% risk per trade, **realistic costs** (0.055% taker fee + 0.05% slippage per side).

| | BTC | ETH | SOL | Live demo log |
|---|---:|---:|---:|---:|
| Trades | 176 | 234 | 276 | 20 |
| Win rate | 22.7% | 22.6% | 24.6% | 20.0% |
| 95% CI of win rate | 17–30% | 18–28% | 20–30% | 8–42% |
| **Break-even win rate** | 31.6% | 31.6% | 31.6% | 28.6%¹ |
| p (win rate > break-even) | 0.996 | 0.999 | 0.995 | n/a |
| Expectancy per trade | −0.19 R | −0.19 R | −0.08 R | −0.31 R |
| Profit factor | 0.69 | 0.69 | 0.86 | 0.62 |
| **Net return** | **−36.4%** | **−48.2%** | **−28.6%** | **−$631** |
| Max drawdown | 44.4% | 55.3% | 30.3% | n/a |
| Sharpe (annualised) | −2.29 | −2.72 | −1.28 | n/a |
| Buy & hold, same period | −36.4% | −47.4% | −50.3% | n/a |
| Beats random entries | 57% | 61% | **98%** | n/a |

<sub>¹ Live demo trades were logged without fees. R = 1% of equity risked per trade. Full numbers: [`docs/performance/report.json`](docs/performance/report.json).</sub>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/performance/equity-dark.png">
  <img alt="12-month equity curves of the strategy vs buy and hold for BTC, ETH and SOL" src="docs/performance/equity-light.png">
</picture>

### What the data says

- **The win rate is the problem.** A 2% stop / 5% target bracket needs about **31.6%** winners after costs. The strategy wins 22–25% of the time, and even the top of every 95% confidence interval stays at or below break-even. With 176–276 trades per asset, this is not bad luck (p ≥ 0.995).
- **Costs matter.** Fees and slippage cost $760–$1,260 per asset over the year, roughly 8–13% of starting capital.
- **Better than chance on SOL, not on BTC/ETH.** Compared with 300 random-entry runs that use the same sizing, exits, fees and trade frequency, the signal beats 98% of them on SOL but only 57–61% on BTC and ETH. One strong result out of three assets is a hint worth investigating, not proof.
- **Stable losses, not one bad month.** Both halves of the year are negative on every asset (BTC −24% / −16%, ETH −25% / −31%, SOL −23% / −10%).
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

## 🧠 How it works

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
python -m atomic_trader.cli backtest --months=12 --symbol=SOLUSDT      # single-asset backtest
python scripts/analysis/live_review.py --since 2026-11-29             # live/demo review: Bybit net PnL + trade journal (read-only)
```

Want to test your own idea? Change the entry rules in `atomic_trader/backtest/engine.py` (and the matching block in `live_trader.py`), rerun the report, and check one thing first: **does the win-rate interval clear the break-even line?**

---

## 🧪 Tests

```bash
pytest -q tests/     # 120 passed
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
├── live_trader.py   # execution loop (Bybit)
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
