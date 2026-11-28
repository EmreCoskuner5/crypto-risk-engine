"""
Honest performance report for the Atomic Trader strategy.

What it does
  1. Downloads 12 months of real Bybit 1h klines (refuses synthetic data).
  2. Backtests BTC/ETH/SOL with the engine's defaults and with realistic
     Bybit costs (0.055% taker fee + 0.05% slippage per side).
  3. Computes win rate with a 95% Wilson interval, the break-even win rate,
     expectancy in R, profit factor, max drawdown, Sharpe, and a one-sided
     binomial p-value for "win rate > break-even".
  4. Compares the strategy with buy & hold and with a Monte Carlo of random
     entries that use the exact same execution, sizing and SL/TP rules.
  5. Splits the period in two halves to check stability.
  6. Summarises the live demo trade log (trade_history.csv) if present.

Writes docs/performance/report.json (consumed by make_charts.py).

Usage:  python scripts/analysis/performance_report.py [--months 12] [--sims 300]
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import sys
import urllib.request

import numpy as np
import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)

from atomic_trader.backtest.data_loader import HistoricalDataLoader  # noqa: E402
from atomic_trader.backtest.engine import BacktestEngine  # noqa: E402

SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
OUT_DIR = os.path.join(ROOT, "docs", "performance")
DEFAULT_COSTS = {"fee_rate": 0.0004, "slippage_rate": 0.0005}
REALISTIC_COSTS = {"fee_rate": 0.00055, "slippage_rate": 0.0005}  # Bybit non-VIP taker

logging.basicConfig(level=logging.WARNING)


# ── Statistics helpers ────────────────────────────────────────────────────────

def wilson_ci(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 0.0
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def binom_p_greater(k: int, n: int, p0: float) -> float:
    """P(X >= k) for X ~ Binomial(n, p0)."""
    return float(sum(math.comb(n, i) * p0 ** i * (1 - p0) ** (n - i) for i in range(k, n + 1)))


def bootstrap_ci(values: np.ndarray, n_boot: int = 5000, seed: int = 7) -> tuple[float, float]:
    if len(values) == 0:
        return 0.0, 0.0
    rng = np.random.default_rng(seed)
    sums = rng.choice(values, size=(n_boot, len(values)), replace=True).sum(axis=1)
    return float(np.percentile(sums, 2.5)), float(np.percentile(sums, 97.5))


# ── Data ─────────────────────────────────────────────────────────────────────

def live_price(symbol: str) -> float:
    url = f"https://api.bybit.com/v5/market/tickers?category=linear&symbol={symbol}"
    import ssl, certifi  # noqa: E401
    ctx = ssl.create_default_context(cafile=certifi.where())
    with urllib.request.urlopen(url, timeout=10, context=ctx) as r:
        return float(json.loads(r.read())["result"]["list"][0]["lastPrice"])


def load_real_klines(symbol: str, months: int) -> pd.DataFrame:
    loader = HistoricalDataLoader(cache_dir=os.path.join(ROOT, "data", "cache"))
    df = loader.fetch_ohlcv(symbol=symbol, timeframe="1h", months=months, use_cache=False)
    # The loader silently falls back to synthetic data on network errors — refuse that.
    last_close = float(df["close"].iloc[-1])
    ref = live_price(symbol)
    if abs(last_close / ref - 1) > 0.05:
        raise RuntimeError(f"{symbol}: last close {last_close} vs live {ref} — data looks synthetic")
    return df


# ── Backtests ────────────────────────────────────────────────────────────────

class RandomEntryEngine(BacktestEngine):
    """Same execution/sizing/exits as the strategy, but entries are coin flips
    fired with the same per-bar frequency as the real signal."""

    def __init__(self, *args, signal_prob: float, seed: int, **kwargs):
        super().__init__(*args, **kwargs)
        self._p = signal_prob
        self._rng = np.random.default_rng(seed)

    def prepare_indicators(self) -> pd.DataFrame:
        df = super().prepare_indicators()
        fire = self._rng.random(len(df)) < self._p
        side = np.where(self._rng.random(len(df)) < 0.5, 1, -1)
        df["vol_regime"] = 0
        df["trend_regime"] = np.where(fire, side, 0)
        df["obi"] = np.where(fire, side * 0.5, 0.0)
        return df


def signal_frequency(df: pd.DataFrame) -> float:
    ind = BacktestEngine(df).prepare_indicators()
    long_ = (ind.trend_regime > 0) & (ind.obi > 0.05)
    short = (ind.trend_regime < 0) & (ind.obi < -0.05)
    return float(((long_ | short) & (ind.vol_regime < 2)).mean())


def run_engine(df: pd.DataFrame, symbol: str, costs: dict) -> tuple[BacktestEngine, object]:
    eng = BacktestEngine(df, symbol=symbol, **costs)
    return eng, eng.run()


def trade_stats(eng: BacktestEngine, metrics, costs: dict) -> dict:
    trades = eng.trades
    pnls = np.array([t.pnl for t in trades])
    n = len(trades)
    wins = int((pnls > 0).sum())
    risk_per_trade = eng.initial_capital * 0.01
    r_multiples = pnls / risk_per_trade if n else np.array([])

    # Break-even win rate for a 2% SL / 5% TP bracket after round-trip costs.
    rt_cost = 2 * (costs["fee_rate"] + costs["slippage_rate"])
    win_r = (eng.take_profit_pct - rt_cost) / eng.stop_loss_pct
    loss_r = (eng.stop_loss_pct + rt_cost) / eng.stop_loss_pct
    breakeven = loss_r / (win_r + loss_r)

    lo, hi = wilson_ci(wins, n)
    boot_lo, boot_hi = bootstrap_ci(pnls)
    reasons = pd.Series([t.reason for t in trades]).value_counts().to_dict() if n else {}
    return {
        "trades": n,
        "wins": wins,
        "win_rate": wins / n if n else 0.0,
        "win_rate_ci95": [lo, hi],
        "breakeven_win_rate": breakeven,
        "p_value_beats_breakeven": binom_p_greater(wins, n, breakeven) if n else 1.0,
        "expectancy_R": float(r_multiples.mean()) if n else 0.0,
        "total_pnl": float(metrics.total_pnl),
        "total_pnl_ci95": [boot_lo, boot_hi],
        "return_pct": float(metrics.total_return_pct),
        "profit_factor": float(metrics.profit_factor),
        "max_drawdown_pct": float(metrics.max_drawdown_pct),
        "sharpe": float(metrics.sharpe_ratio),
        "fees_paid": float(sum(t.fee_cost for t in trades)),
        "exit_reasons": reasons,
        "avg_hold_hours": float(np.mean([(t.exit_time - t.entry_time).total_seconds() / 3600 for t in trades])) if n else 0.0,
    }


def equity_series(eng: BacktestEngine) -> list[list]:
    eq = pd.DataFrame(eng.equity_curve).set_index("timestamp")["capital"]
    eq = eq.resample("1D").last().dropna()
    return [[ts.strftime("%Y-%m-%d"), round(float(v), 2)] for ts, v in eq.items()]


def analyse_symbol(symbol: str, months: int, sims: int) -> dict:
    print(f"[*] {symbol}: downloading {months} months of Bybit 1h klines...")
    df = load_real_klines(symbol, months)
    start, end = df.index[0], df.index[-1]

    eng_def, m_def = run_engine(df, symbol, DEFAULT_COSTS)
    eng_real, m_real = run_engine(df, symbol, REALISTIC_COSTS)
    stats_def = trade_stats(eng_def, m_def, DEFAULT_COSTS)
    stats_real = trade_stats(eng_real, m_real, REALISTIC_COSTS)

    # Stability: first half vs second half (realistic costs)
    mid = len(df) // 2
    halves = {}
    for name, part in (("first_half", df.iloc[:mid]), ("second_half", df.iloc[mid:])):
        e, m = run_engine(part, symbol, REALISTIC_COSTS)
        halves[name] = {k: trade_stats(e, m, REALISTIC_COSTS)[k]
                        for k in ("trades", "win_rate", "return_pct", "max_drawdown_pct")}
        halves[name]["period"] = [part.index[0].strftime("%Y-%m-%d"), part.index[-1].strftime("%Y-%m-%d")]

    # Random-entry Monte Carlo (realistic costs)
    p = signal_frequency(df)
    print(f"    signal fires on {p:.1%} of bars — running {sims} random-entry simulations...")
    rand_returns = []
    for seed in range(sims):
        r = RandomEntryEngine(df, symbol=symbol, signal_prob=p, seed=seed, **REALISTIC_COSTS).run()
        rand_returns.append(float(r.total_return_pct))
    rand_returns = np.array(rand_returns)
    percentile = float((rand_returns < stats_real["return_pct"]).mean())

    buy_hold = float(df["close"].iloc[-1] / df["close"].iloc[0] - 1) * 100
    bh = (df["close"] / df["close"].iloc[0] * eng_real.initial_capital).resample("1D").last().dropna()

    return {
        "symbol": symbol,
        "period": [start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")],
        "bars": len(df),
        "signal_frequency": p,
        "default_costs": stats_def,
        "realistic_costs": stats_real,
        "halves": halves,
        "buy_hold_return_pct": buy_hold,
        "random_entry": {
            "sims": sims,
            "median_return_pct": float(np.median(rand_returns)),
            "p5_return_pct": float(np.percentile(rand_returns, 5)),
            "p95_return_pct": float(np.percentile(rand_returns, 95)),
            "strategy_percentile": percentile,
            "returns": [round(x, 3) for x in rand_returns.tolist()],
        },
        "equity": equity_series(eng_real),
        "buy_hold_equity": [[ts.strftime("%Y-%m-%d"), round(float(v), 2)] for ts, v in bh.items()],
    }


def analyse_live_log(path: str) -> dict | None:
    if not os.path.exists(path):
        return None
    d = pd.read_csv(path)
    if d.empty:
        return None
    pnls = d["PnL"].to_numpy(dtype=float)
    n, wins = len(pnls), int((pnls > 0).sum())
    first6 = pnls[:6]
    return {
        "source": "trade_history.csv (Bybit demo, software SL -2% / TP +5%, earlier bot version)",
        "period": [d["Timestamp"].min()[:10], d["Timestamp"].max()[:10]],
        "trades": n,
        "wins": wins,
        "win_rate": wins / n,
        "win_rate_ci95": list(wilson_ci(wins, n)),
        "avg_win": float(pnls[pnls > 0].mean()) if wins else 0.0,
        "avg_loss": float(pnls[pnls < 0].mean()) if wins < n else 0.0,
        "total_pnl": float(pnls.sum()),
        "total_pnl_ci95": list(bootstrap_ci(pnls)),
        "first_6_trades_pnl": float(first6.sum()),
        "first_6_trades_wins": int((first6 > 0).sum()),
        "by_symbol": d.groupby("Symbol")["PnL"].agg(["count", "sum"]).round(2).to_dict(orient="index"),
        "cumulative": [[str(t), round(float(c), 2)] for t, c in zip(d["Timestamp"], np.cumsum(pnls))],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--months", type=int, default=12)
    ap.add_argument("--sims", type=int, default=300)
    args = ap.parse_args()

    os.makedirs(OUT_DIR, exist_ok=True)
    report = {
        "generated": pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d %H:%M UTC"),
        "months": args.months,
        "costs": {"default": DEFAULT_COSTS, "realistic": REALISTIC_COSTS},
        "symbols": [analyse_symbol(s, args.months, args.sims) for s in SYMBOLS],
        "live_demo": analyse_live_log(os.path.join(ROOT, "trade_history.csv")),
    }
    out = os.path.join(OUT_DIR, "report.json")
    with open(out, "w") as f:
        json.dump(report, f, indent=1)

    print(f"\n[✓] Report written to {os.path.relpath(out, ROOT)}\n")
    for s in report["symbols"]:
        r = s["realistic_costs"]
        print(f"{s['symbol']}: trades={r['trades']} win={r['win_rate']:.1%} "
              f"CI=[{r['win_rate_ci95'][0]:.1%},{r['win_rate_ci95'][1]:.1%}] BE={r['breakeven_win_rate']:.1%} "
              f"p={r['p_value_beats_breakeven']:.3f} ret={r['return_pct']:+.2f}% PF={r['profit_factor']:.2f} "
              f"DD={r['max_drawdown_pct']:.2f}% sharpe={r['sharpe']:.2f} | B&H={s['buy_hold_return_pct']:+.1f}% "
              f"| random pct={s['random_entry']['strategy_percentile']:.0%}")


if __name__ == "__main__":
    main()
