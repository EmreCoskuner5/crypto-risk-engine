"""Trend and volatility regime from Bybit's closed 1-hour candles.

The backtest runs on Bybit USDT-perpetual 1h klines and computes its trend and
volatility regime with atomic_trader.regime. This source fetches the same
candles and runs the same function, so live entries follow the signal the
backtest measured. It replaces the TradingView feed: TradingView answered the
server with HTTP 429, so the trend stayed at 0 and no trade could open.
"""
from __future__ import annotations

import asyncio
import ssl
import time
from datetime import datetime, timezone
from typing import Any

import aiohttp
import certifi
import pandas as pd

from atomic_trader.data.base import DataEvent, DataSourceBase
from atomic_trader.data.bus import DataBus
from atomic_trader.regime import add_regime_columns

BYBIT_REST = "https://api.bybit.com"  # public market data, no API key
POLL_INTERVAL = 60   # seconds
CANDLE_LIMIT = 500   # after 500 candles the EMA(50) start value no longer matters
MIN_CANDLES = 100    # fewer closed candles than this: no regime
HOUR_MS = 3_600_000


def closed_candles(rows: list[list[Any]], now_ms: int) -> pd.DataFrame:
    """Bybit kline rows (newest first, still-open candle included) -> closed candles, oldest first."""
    candles = sorted(
        (int(r[0]), float(r[4])) for r in rows if int(r[0]) + HOUR_MS <= now_ms
    )
    df = pd.DataFrame(candles, columns=["open_time", "close"])
    return df.drop_duplicates("open_time", keep="last").reset_index(drop=True)


def regime_from_candles(candles: pd.DataFrame) -> dict[str, float] | None:
    """Regime of the last closed candle, or None if there are too few candles."""
    if len(candles) < MIN_CANDLES:
        return None
    last = add_regime_columns(candles.copy()).iloc[-1]
    return {
        "trend_regime": int(last["trend_regime"]),
        "vol_regime": int(last["vol_regime"]),
        "ema_20": float(last["ema_20"]),
        "ema_50": float(last["ema_50"]),
        "bb_width": float(last["bb_width"]),
        "regime_candle_open_ms": int(last["open_time"]),
    }


class BybitHourlyRegimeSource(DataSourceBase):
    """Polls Bybit 1h klines every minute and publishes a "regime" event per symbol."""

    def __init__(self, symbols: list[str] | None = None) -> None:
        super().__init__("bybit_1h")
        self.symbols = symbols or ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
        self._session: aiohttp.ClientSession | None = None

    async def connect(self) -> None:
        ssl_context = ssl.create_default_context(cafile=certifi.where())
        self._session = aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ssl_context))

    async def _run_internal(self, bus: DataBus) -> None:
        while True:
            for symbol in self.symbols:
                await self._publish_regime(bus, symbol)
            await asyncio.sleep(POLL_INTERVAL)

    async def _publish_regime(self, bus: DataBus, symbol: str) -> None:
        try:
            rows = await self._fetch_klines(symbol)
        except Exception as exc:
            self.logger.warning(f"{symbol} 1h klines unavailable: {exc!r}")
            return
        regime = regime_from_candles(closed_candles(rows, int(time.time() * 1000)))
        if regime is None:
            self.logger.warning(f"{symbol}: fewer than {MIN_CANDLES} closed 1h candles, no regime")
            return
        await bus.publish(DataEvent(
            source=self.name,
            event_type="regime",
            symbol=symbol,
            timestamp=datetime.now(timezone.utc),
            data=regime,
        ))

    async def _fetch_klines(self, symbol: str) -> list[list[Any]]:
        params = {"category": "linear", "symbol": symbol, "interval": "60", "limit": str(CANDLE_LIMIT)}
        async with self._session.get(
            f"{BYBIT_REST}/v5/market/kline",
            params=params,
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            if resp.status != 200:
                raise RuntimeError(f"HTTP {resp.status}")
            body = await resp.json()
        if body.get("retCode") != 0:
            raise RuntimeError(f"Bybit retCode {body.get('retCode')}: {body.get('retMsg')}")
        return body["result"]["list"]

    async def disconnect(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
        self._session = None
