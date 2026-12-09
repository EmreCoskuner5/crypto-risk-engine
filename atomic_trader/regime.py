"""Trend and volatility regime from hourly closes.

Used by both the backtest and the live hourly-candle feed, so live trades on
exactly the signal the backtest measured.
"""
from __future__ import annotations

import pandas as pd

BB_WIDTH_MEDIUM = 0.025  # Bollinger band width above this is medium volatility
BB_WIDTH_HIGH = 0.05     # and above this, high volatility (no new entries)


def add_regime_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Add ema_20, ema_50, trend_regime, bb_width and vol_regime from df["close"].

    trend_regime: 1 when EMA(20) is above EMA(50), -1 when below, else 0.
    vol_regime:   Bollinger(20, 2) width as a share of the basis:
                  0 low, 1 above 2.5%, 2 above 5%.
    bb_width is NaN for the first 19 rows.
    """
    close = df["close"]
    df["ema_20"] = close.ewm(span=20, adjust=False).mean()
    df["ema_50"] = close.ewm(span=50, adjust=False).mean()
    df["trend_regime"] = 0
    df.loc[df["ema_20"] > df["ema_50"], "trend_regime"] = 1
    df.loc[df["ema_20"] < df["ema_50"], "trend_regime"] = -1

    bb_basis = close.rolling(window=20).mean()
    bb_std = close.rolling(window=20).std()
    bb_upper = bb_basis + (bb_std * 2)
    bb_lower = bb_basis - (bb_std * 2)
    df["bb_width"] = (bb_upper - bb_lower) / bb_basis
    df["vol_regime"] = 0
    df.loc[df["bb_width"] > BB_WIDTH_MEDIUM, "vol_regime"] = 1
    df.loc[df["bb_width"] > BB_WIDTH_HIGH, "vol_regime"] = 2
    return df
