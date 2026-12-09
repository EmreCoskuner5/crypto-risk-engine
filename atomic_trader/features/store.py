"""In-memory feature store backed by pandas."""
from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict, deque
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

from atomic_trader.data.base import DataEvent

logger = logging.getLogger(__name__)

_NUMERIC = (int, float)
MAX_HISTORY = 500  # max events stored per (symbol, feature)
CANDLE_SOURCES = ("binance", "bybit")  # feeds used for ATR, in order of preference


class FeatureStore:
    """
    Receives DataEvents from the DataBus and maintains rolling windows
    of feature values per symbol.

    Usage:
        store = FeatureStore()
        bus.subscribe(store.handle)

        # Later:
        latest = store.get_latest("BTCUSDT")
        obi_series = store.get_history("BTCUSDT", "obi", n=50)
    """

    def __init__(self, max_history: int = MAX_HISTORY) -> None:
        self._max_history = max_history
        self._lock = asyncio.Lock()

        # _history[symbol][feature] → deque of (timestamp, value)
        self._history: dict[str, dict[str, deque[tuple[datetime, float]]]] = (
            defaultdict(lambda: defaultdict(lambda: deque(maxlen=max_history)))
        )

        # _latest[symbol] → {feature: latest_value}
        self._latest: dict[str, dict[str, Any]] = defaultdict(dict)

        # Event counter and time of the last event (monotonic) per source, for health monitoring
        self._event_counts: dict[str, int] = defaultdict(int)
        self._last_event_at: dict[str, float] = {}

        # _candles[symbol][source] → deque of closed candles (open_time, high, low, close).
        # Kept per exchange feed so ATR never mixes one exchange's high with
        # another's close, or with an hourly feed's numbers.
        self._candles: dict[str, dict[str, deque[tuple[Any, float, float, float]]]] = (
            defaultdict(lambda: defaultdict(lambda: deque(maxlen=max_history)))
        )

    async def handle(self, event: DataEvent) -> None:
        """DataBus subscriber — called for every incoming event."""
        async with self._lock:
            sym = event.symbol
            ts = event.timestamp

            for key, value in event.data.items():
                if isinstance(value, _NUMERIC):
                    self._history[sym][key].append((ts, float(value)))
                    self._latest[sym][key] = value
                    self._latest[sym][f"_{key}_ts"] = ts

            if event.event_type == "kline":
                self._add_candle(sym, event.source, event.data)

            # Track metadata
            self._latest[sym]["_source"] = event.source
            self._latest[sym]["_event_type"] = event.event_type
            self._latest[sym]["_updated_at"] = ts
            self._event_counts[event.source] += 1
            self._last_event_at[event.source] = time.monotonic()

    # ── Read API ──────────────────────────────────────────────────────────────

    def get_latest(self, symbol: str) -> dict[str, Any]:
        """Return the most recent feature snapshot for a symbol."""
        return dict(self._latest.get(symbol, {}))

    def get(self, symbol: str, feature: str, default: Any = None) -> Any:
        """Get the latest value of a single feature for a symbol."""
        return self._latest.get(symbol, {}).get(feature, default)

    def get_history(self, symbol: str, feature: str, n: int = 100) -> pd.Series:
        """Return the last N values of a feature as a time-indexed pandas Series."""
        data = list(self._history.get(symbol, {}).get(feature, []))[-n:]
        if not data:
            return pd.Series(dtype=float, name=feature)
        timestamps, values = zip(*data)
        return pd.Series(
            list(values),
            index=pd.DatetimeIndex(list(timestamps)),
            name=feature,
        )

    def get_symbols(self) -> list[str]:
        """Return all tracked symbols."""
        return list(self._latest.keys())

    def summary(self) -> pd.DataFrame:
        """
        Return a DataFrame with the latest numeric feature values per symbol.
        Useful for debugging and dashboards.
        """
        rows = []
        for sym, features in self._latest.items():
            row = {"symbol": sym}
            for k, v in features.items():
                if not k.startswith("_") and isinstance(v, _NUMERIC):
                    row[k] = v
            rows.append(row)
        if not rows:
            return pd.DataFrame()
        df = pd.DataFrame(rows).set_index("symbol")
        return df.sort_index()

    def source_health(self) -> dict[str, int]:
        """Return total events received per source."""
        return dict(self._event_counts)

    def seconds_since_last_event(self, source: str) -> float | None:
        """Seconds since the source's last event, or None if it never sent one."""
        last = self._last_event_at.get(source)
        return None if last is None else time.monotonic() - last

    def __repr__(self) -> str:
        syms = len(self._latest)
        total = sum(self._event_counts.values())
        return f"FeatureStore(symbols={syms}, total_events={total})"

    # ── Derived Metrics ──────────────────────────────────────────────────────────

    def _add_candle(self, symbol: str, source: str, data: dict[str, Any]) -> None:
        try:
            high, low, close = float(data["high"]), float(data["low"]), float(data["close"])
        except (KeyError, TypeError, ValueError):
            return
        if not 0 < low <= close <= high:
            return  # malformed candle
        open_time = data.get("open_time")
        candles = self._candles[symbol][source]
        if open_time is not None and candles and candles[-1][0] == open_time:
            candles[-1] = (open_time, high, low, close)  # same candle sent twice
        else:
            candles.append((open_time, high, low, close))

    def _true_ranges(self, symbol: str, n: int) -> np.ndarray:
        """
        True range of up to the last n closed 1-minute candles, all from one feed.

        Binance is preferred because it streams candles for every tracked symbol,
        so all symbols are measured the same way. Bybit is the fallback.
        """
        feeds = self._candles.get(symbol, {})
        candles: list[tuple[Any, float, float, float]] = []
        for source in CANDLE_SOURCES:
            feed = list(feeds.get(source, ()))
            if len(feed) > len(candles):
                candles = feed
            if len(candles) > n:
                break
        candles = candles[-(n + 1):]
        if len(candles) < 2:
            return np.array([])
        arr = np.array([c[1:] for c in candles], dtype=float)
        high, low, close = arr[1:, 0], arr[1:, 1], arr[1:, 2]
        prev_close = arr[:-1, 2]
        return np.maximum(high - low, np.maximum(np.abs(high - prev_close), np.abs(low - prev_close)))

    def get_atr(self, symbol: str, period: int = 14) -> float | None:
        """
        Average True Range over the last `period` closed 1-minute candles.

        ATR = mean(TR) where TR = max(H - L, |H - C_prev|, |L - C_prev|).
        Returns None until period + 1 candles have arrived (about 15 minutes
        after a restart).
        """
        tr = self._true_ranges(symbol, period)
        if len(tr) < period:
            return None
        return float(tr.mean())

    def get_atr_percentile(self, symbol: str, lookback: int = 100, period: int = 14) -> float | None:
        """
        Where the current ATR sits among the last `lookback` ATR values (0-1).
        Returns None until at least 20 ATR values exist.
        """
        tr = self._true_ranges(symbol, lookback + period - 1)
        atr_series = pd.Series(tr).rolling(window=period).mean().dropna()
        if len(atr_series) < 20:
            return None
        current_atr = atr_series.iloc[-1]
        percentile = (atr_series < current_atr).mean()
        return float(percentile)
