"""Backtest of the slow trend rule on Bybit daily candles (public data, no API key).

Uses the same atomic_trader/trend.py functions as the live trader, with taker
fee, slippage, real funding payments and the wide exchange stop. The 3% daily
loss limit needs intraday prices and is not modelled here.

Usage:  python scripts/analysis/trend_backtest.py [--start 2021-05-01]
"""
from __future__ import annotations

import argparse
import math
import os
import statistics
import sys
import time
from datetime import datetime, timezone

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)

from atomic_trader.exchange.bybit_client import BybitClient  # noqa: E402
from atomic_trader.trend import (DAY_MS, DISASTER_STOP, needs_change,  # noqa: E402
                                 target_weight)

SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
COST = 0.00055 + 0.0005  # Bybit non-VIP taker fee + slippage, on every notional change


def _pages(client, path, params, end_key, time_of, start_ms):
    """Walk a newest-first Bybit endpoint backwards to start_ms."""
    end, rows = int(time.time() * 1000), []
    while end > start_ms:
        page = client.get(path, {**params, end_key: end}, signed=False)["list"]
        if not page:
            break
        rows += page
        end = time_of(page[-1]) - 1
        time.sleep(0.1)
        if len(page) < int(params["limit"]):
            break
    return rows


def download(client, symbol, start_ms):
    """({day: (open, high, low, close)}, {day: funding rate}) for finished days."""
    warmup = start_ms - 60 * DAY_MS
    klines = _pages(client, "/v5/market/kline",
                    {"category": "linear", "symbol": symbol, "interval": "D", "limit": 1000},
                    "end", lambda r: int(r[0]), warmup)
    now = int(time.time() * 1000)
    candles = {int(r[0]): tuple(float(x) for x in r[1:5]) for r in klines if int(r[0]) + DAY_MS <= now}
    funding: dict[int, float] = {}
    for r in _pages(client, "/v5/market/funding/history",
                    {"category": "linear", "symbol": symbol, "limit": 200},
                    "endTime", lambda r: int(r["fundingRateTimestamp"]), start_ms):
        # the payment at 00:00 belongs to the day that just ended
        day = (int(r["fundingRateTimestamp"]) - 1) // DAY_MS * DAY_MS
        funding[day] = funding.get(day, 0.0) + float(r["fundingRate"])
    return candles, funding


def simulate(data, start_ms):
    """Daily equity of the portfolio, starting at 1.0."""
    cash = 1.0
    qty = {s: 0.0 for s in data}
    weight = {s: 0.0 for s in data}
    entry = {s: 0.0 for s in data}
    last = {s: 0.0 for s in data}
    closes = {s: [] for s in data}
    days = sorted(set().union(*(c for c, _ in data.values())))
    equity, orders, fees, stops = [], 0, 0.0, 0
    for day in days:
        if day >= start_ms:
            total = cash + sum(qty[s] * data[s][0].get(day, (last[s],))[0] for s in data)
            for s, (candles, funding) in data.items():
                if day not in candles:
                    continue
                open_, high, low, close = candles[day]
                target = target_weight(closes[s])  # closes up to yesterday
                if target is not None and needs_change(weight[s], target):
                    new = target * total / len(data) / open_
                    traded = new - qty[s]
                    cost = abs(traded) * open_ * COST
                    cash -= traded * open_ + cost
                    fees += cost / total
                    orders += 1
                    if new * qty[s] <= 0:
                        entry[s] = open_
                    elif abs(new) > abs(qty[s]):
                        entry[s] = (entry[s] * abs(qty[s]) + open_ * abs(traded)) / abs(new)
                    qty[s], weight[s] = new, target
                cash -= qty[s] * close * funding.get(day, 0.0)
                if qty[s]:
                    side = 1 if qty[s] > 0 else -1
                    stop = entry[s] * (1 - side * DISASTER_STOP)
                    if (low <= stop) if side > 0 else (high >= stop):
                        price = min(open_, stop) if side > 0 else max(open_, stop)
                        cash += qty[s] * price - abs(qty[s]) * price * COST
                        qty[s], weight[s] = 0.0, 0.0
                        stops += 1
        for s, (candles, _) in data.items():
            if day in candles:
                last[s] = candles[day][3]
                closes[s] = closes[s][-40:] + [last[s]]
        if day >= start_ms:
            equity.append((day, cash + sum(qty[s] * last[s] for s in data)))
    return equity, orders, fees, stops


def sharpe(returns):
    return statistics.mean(returns) / statistics.stdev(returns) * math.sqrt(365)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--start", default="2021-05-01", help="first trading day, YYYY-MM-DD (UTC)")
    args = parser.parse_args()
    start_ms = int(datetime.fromisoformat(args.start).replace(tzinfo=timezone.utc).timestamp() * 1000)

    client = BybitClient(api_key="", api_secret="", base_url="https://api.bybit.com")
    data = {s: download(client, s, start_ms) for s in SYMBOLS}
    equity, orders, fees, stops = simulate(data, start_ms)

    values = [v for _, v in equity]
    returns = [b / a - 1 for a, b in zip([1.0] + values, values)]
    years = len(values) / 365
    peak, drawdown = 1.0, 0.0
    for v in values:
        peak = max(peak, v)
        drawdown = min(drawdown, v / peak - 1)
    by_year: dict[int, float] = {}
    for (day, _), r in zip(equity, returns):
        year = datetime.fromtimestamp(day / 1000, timezone.utc).year
        by_year[year] = (1 + by_year.get(year, 0.0)) * (1 + r) - 1
    end = datetime.fromtimestamp(equity[-1][0] / 1000, timezone.utc).date()

    print(f"{args.start} -> {end}, {', '.join(SYMBOLS)}")
    print(f"total return {values[-1] - 1:+.0%} | per year {values[-1] ** (1 / years) - 1:+.1%} | "
          f"Sharpe {sharpe(returns):.2f} | max drawdown (daily closes) {drawdown:.1%}")
    print(f"orders {orders / years:.0f}/year | fees and slippage {fees / years:.1%}/year | wide stop hit {stops} times")
    print("by year: " + "  ".join(f"{y} {r:+.0%}" for y, r in by_year.items()))


if __name__ == "__main__":
    main()
