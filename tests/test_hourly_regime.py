"""The live trend/volatility regime comes from Bybit's closed 1h candles,
computed with the backtest's own formulas."""
import asyncio
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from atomic_trader import live_trader
from atomic_trader.data.aggregator import SILENT_AFTER, build_default_aggregator, status_icon
from atomic_trader.data.sources import bybit_hourly
from atomic_trader.data.sources.bybit_hourly import (
    HOUR_MS,
    BybitHourlyRegimeSource,
    closed_candles,
    regime_from_candles,
)
from atomic_trader.live_trader import AsyncLiveTrader
from atomic_trader.regime import add_regime_columns

NOW_MS = 1_800_000_000_000 // HOUR_MS * HOUR_MS + 10 * 60_000  # 10 minutes into an hour


def _rows(closes, now_ms=NOW_MS):
    """Bybit kline rows, newest first; the first one is the candle still open."""
    start = now_ms // HOUR_MS * HOUR_MS
    rows = []
    for i, c in enumerate(reversed(closes)):
        t = start - i * HOUR_MS
        rows.append([str(t), str(c), str(c), str(c), str(c), "1", "1"])
    return rows


def _walk(n, seed=1, step=0.008):
    rng = np.random.default_rng(seed)
    return list(30_000 * np.exp(np.cumsum(rng.normal(0, step, n))))


def test_open_candle_is_dropped_and_order_is_oldest_first():
    closes = [100.0, 101.0, 102.0, 999.0]  # 999 is the candle still forming
    df = closed_candles(_rows(closes), NOW_MS)
    assert list(df["close"]) == [100.0, 101.0, 102.0]
    assert df["open_time"].is_monotonic_increasing


def test_rising_and_falling_markets():
    up = regime_from_candles(closed_candles(_rows([100 + i for i in range(300)] + [0]), NOW_MS))
    down = regime_from_candles(closed_candles(_rows([400 - i for i in range(300)] + [0]), NOW_MS))
    assert up["trend_regime"] == 1 and down["trend_regime"] == -1


def test_volatility_levels():
    calm = [100 + 0.01 * (i % 2) for i in range(300)]
    wild = [100 * (1.1 if i % 2 else 0.9) for i in range(300)]
    assert regime_from_candles(closed_candles(_rows(calm + [0]), NOW_MS))["vol_regime"] == 0
    assert regime_from_candles(closed_candles(_rows(wild + [0]), NOW_MS))["vol_regime"] == 2


def test_too_few_candles_gives_no_regime():
    assert regime_from_candles(closed_candles(_rows(_walk(50) + [0]), NOW_MS)) is None


def test_500_candles_match_the_backtest_on_full_history():
    """Live sees the last 500 candles; the backtest sees months. Same answer."""
    closes = _walk(5000, seed=3)
    full = add_regime_columns(pd.DataFrame({"close": closes}))
    for end in range(600, 5000, 97):
        live = regime_from_candles(closed_candles(_rows(closes[end - 500:end] + [0]), NOW_MS))
        bt = full.iloc[end - 1]
        assert live["trend_regime"] == bt["trend_regime"]
        assert live["vol_regime"] == bt["vol_regime"]
        assert abs(live["ema_50"] / bt["ema_50"] - 1) < 1e-6


def test_backtest_regime_columns_are_unchanged():
    """add_regime_columns is the formula the backtest always used."""
    close = pd.Series(_walk(400, seed=5))
    got = add_regime_columns(pd.DataFrame({"close": close}))
    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()
    basis, std = close.rolling(20).mean(), close.rolling(20).std()
    width = ((basis + std * 2) - (basis - std * 2)) / basis
    assert (got["trend_regime"] == np.sign(ema20 - ema50).astype(int)).all()
    expected_vol = np.where(width > 0.05, 2, np.where(width > 0.025, 1, 0))
    assert (got["vol_regime"].to_numpy() == expected_vol).all()


class _Bus:
    def __init__(self):
        self.events = []

    async def publish(self, event):
        self.events.append(event)


def _source(result):
    src = BybitHourlyRegimeSource(symbols=["BTCUSDT"])

    async def fetch(symbol):
        if isinstance(result, Exception):
            raise result
        return result

    src._fetch_klines = fetch
    return src


def test_source_publishes_a_regime_event(monkeypatch):
    monkeypatch.setattr(bybit_hourly.time, "time", lambda: NOW_MS / 1000)
    bus = _Bus()
    asyncio.run(_source(_rows([100 + i for i in range(300)] + [0]))._publish_regime(bus, "BTCUSDT"))
    (event,) = bus.events
    assert (event.source, event.event_type, event.symbol) == ("bybit_1h", "regime", "BTCUSDT")
    assert event.data["trend_regime"] == 1
    assert "close" not in event.data  # must not mix into the 1m close history


def test_fetch_error_publishes_nothing():
    bus = _Bus()
    asyncio.run(_source(RuntimeError("HTTP 503"))._publish_regime(bus, "BTCUSDT"))
    assert bus.events == []


def test_aggregator_uses_bybit_hourly_not_tradingview():
    names = [s.name for s in build_default_aggregator()._sources]
    assert "bybit_1h" in names and "tradingview" not in names


def test_heartbeat_flags_silent_sources():
    assert status_icon(False, 1.0, 10.0) == "🔴"
    assert status_icon(True, 5.0, 99_999.0) == "🟢"
    assert status_icon(True, SILENT_AFTER + 1, 99_999.0) == "🟡"
    assert status_icon(True, None, 60.0) == "🟢"            # just started
    assert status_icon(True, None, SILENT_AFTER + 1) == "🟡"  # never sent anything


# ── live trader: no entries on a missing or old trend ─────────────────────────

class _Store:
    def __init__(self, latest):
        self.latest = latest

    def get_latest(self, symbol):
        return dict(self.latest)

    def get_atr(self, symbol, period=14):
        return None


class _Risk:
    regime = "RISK_ON"

    def __init__(self):
        self.positions = {}
        self.asked = []

    def can_open_position(self, symbol, rr, direction=None):
        self.asked.append((symbol, direction))
        return False, "test"


def _asked_to_open(trend_age):
    now = datetime.now(timezone.utc)
    latest = {"price": 100.0, "_price_ts": now, "obi": 0.5, "trend_regime": 1, "vol_regime": 1}
    if trend_age is not None:
        latest["_trend_regime_ts"] = now - timedelta(seconds=trend_age)
    t = AsyncLiveTrader.__new__(AsyncLiveTrader)
    t.aggregator = type("Agg", (), {"store": _Store(latest)})()
    t.risk_manager = _Risk()
    asyncio.run(t._analyze_symbol("BTCUSDT"))
    return t.risk_manager.asked


def test_fresh_trend_reaches_the_entry_check():
    assert _asked_to_open(30) == [("BTCUSDT", "LONG")]


def test_no_entry_without_trend_data():
    assert _asked_to_open(None) == []


def test_no_entry_on_old_trend_data():
    assert _asked_to_open(live_trader.MAX_REGIME_AGE_SEC + 60) == []
