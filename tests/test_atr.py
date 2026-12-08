"""ATR must come from whole candles of one exchange feed.

Live once built true range from high/low/close series written by different
sources (Binance and Bybit 1m candles, plus TradingView's hourly close, which
can be 0) and paired them by position. BTC's ATR came out at 83% of price,
which switched off the trailing stop and fired the volatility breaker on noise.
"""
import asyncio
from datetime import datetime, timezone

import numpy as np
import pytest

from atomic_trader.data.base import DataEvent
from atomic_trader.features.store import FeatureStore

T0 = 1_796_700_000_000  # ms


def _candle(source, i, high, low, close):
    return DataEvent(source=source, event_type="kline", symbol="BTCUSDT",
                     timestamp=datetime.now(timezone.utc),
                     data={"open_time": T0 + i * 60_000, "open": close, "high": high,
                           "low": low, "close": close, "volume": 1.0, "kline_closed": True})


def _tv_close(close):
    return DataEvent(source="tradingview", event_type="regime", symbol="BTCUSDT",
                     timestamp=datetime.now(timezone.utc), data={"close": close, "rsi": 50.0})


def _feed(store, events):
    async def run():
        for e in events:
            await store.handle(e)
    asyncio.run(run())


def _candles(n, price=46_800.0, seed=1):
    rng = np.random.default_rng(seed)
    out, close = [], price
    for _ in range(n):
        new = close * (1 + rng.normal(0, 0.0008))
        high = max(close, new) * (1 + abs(rng.normal(0, 0.0004)))
        low = min(close, new) * (1 - abs(rng.normal(0, 0.0004)))
        out.append((high, low, new))
        close = new
    return out


def _reference_atr(candles, period=14):
    c = np.array(candles[-(period + 1):])
    high, low, prev_close = c[1:, 0], c[1:, 1], c[:-1, 2]
    return np.maximum(high - low, np.maximum(abs(high - prev_close), abs(low - prev_close))).mean()


def test_atr_ignores_other_feeds_and_tradingview_close():
    binance = _candles(40, seed=1)
    bybit = _candles(40, price=46_900.0, seed=2)
    events = []
    for i in range(40):
        events.append(_candle("binance", i, *binance[i]))
        events.append(_candle("bybit", i, *bybit[i]))
        if i % 5 == 0:
            events.append(_tv_close(0.0))        # TradingView sometimes sends no close
        elif i % 5 == 2:
            events.append(_tv_close(46_000.0))   # hourly close, unrelated to this minute
    store = FeatureStore()
    _feed(store, events)

    atr = store.get_atr("BTCUSDT", period=14)
    assert atr == pytest.approx(_reference_atr(binance))
    assert atr / 46_800 < 0.01


def test_atr_waits_for_enough_candles():
    candles = _candles(15)
    store = FeatureStore()
    _feed(store, [_candle("binance", i, *c) for i, c in enumerate(candles[:14])])
    assert store.get_atr("BTCUSDT", period=14) is None
    _feed(store, [_candle("binance", 14, *candles[14])])
    assert store.get_atr("BTCUSDT", period=14) == pytest.approx(_reference_atr(candles))


def test_repeated_candle_counts_once():
    candles = _candles(20)
    events = [_candle("binance", i, *c) for i, c in enumerate(candles)]
    events.insert(10, events[9])  # feed resends a candle after a reconnect
    store = FeatureStore()
    _feed(store, events)
    assert store.get_atr("BTCUSDT", period=14) == pytest.approx(_reference_atr(candles))


def test_falls_back_to_bybit_when_binance_has_no_candles():
    candles = _candles(20, seed=3)
    store = FeatureStore()
    _feed(store, [_candle("bybit", i, *c) for i, c in enumerate(candles)])
    assert store.get_atr("BTCUSDT", period=14) == pytest.approx(_reference_atr(candles))


def test_atr_percentile_flags_a_real_spike_only():
    calm = _candles(80, seed=4)
    store = FeatureStore()
    _feed(store, [_candle("binance", i, *c) for i, c in enumerate(calm)])
    before = store.get_atr_percentile("BTCUSDT")
    _feed(store, [_tv_close(0.0)] * 20)  # used to read as a range of 100% of price
    assert store.get_atr_percentile("BTCUSDT") == before

    close = calm[-1][2]
    spike = [(close * 1.01, close * 0.99, close * (1.005 if i % 2 else 0.995)) for i in range(5)]
    _feed(store, [_candle("binance", 80 + i, *c) for i, c in enumerate(spike)])
    assert store.get_atr_percentile("BTCUSDT") > 0.95


def test_atr_percentile_needs_twenty_values():
    candles = _candles(30)
    store = FeatureStore()
    _feed(store, [_candle("binance", i, *c) for i, c in enumerate(candles)])
    assert store.get_atr_percentile("BTCUSDT") is None
