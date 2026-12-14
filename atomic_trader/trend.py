"""Slow trend rule: follow each coin's 30-day direction, sized by its volatility.

Once a day, on the closed UTC daily candle, for each coin:

    direction = sign(close / close 30 days earlier - 1)
    weight    = direction * min(TARGET_VOL / annualised 30-day volatility, 1)

Each coin gets 1/N of equity times its weight: above 0 is a long, below 0 a
short. A position is changed only when the direction flips or the weight moves
by more than RESIZE_BAND, so the rule trades rarely and fees stay small.

The live trader (trend_trader.py) and scripts/analysis/trend_backtest.py both
use this module, so live follows the rule that was measured.
"""
from __future__ import annotations

import math
import statistics
from typing import Any, Sequence

LOOKBACK_DAYS = 30
TARGET_VOL = 0.20     # annualised; a coin moving 60% a year gets a third of its budget
RESIZE_BAND = 0.25    # ignore weight changes smaller than this, relative to the current one
DISASTER_STOP = 0.25  # exchange-side stop, for when the bot is offline; normal exits are daily
DAY_MS = 86_400_000


def closed_daily_closes(rows: list[list[Any]], now_ms: int) -> list[tuple[int, float]]:
    """Bybit daily kline rows (newest first, today's open candle included)
    -> (open time, close) of the finished days, oldest first."""
    return sorted({int(r[0]): float(r[4]) for r in rows if int(r[0]) + DAY_MS <= now_ms}.items())


def target_weight(closes: Sequence[float]) -> float | None:
    """Signed share of the coin's budget to hold, from daily closes (oldest first).

    None when there are too few closes to decide.
    """
    if len(closes) < LOOKBACK_DAYS + 1:
        return None
    window = closes[-(LOOKBACK_DAYS + 1):]
    change = window[-1] / window[0] - 1
    if change == 0:
        return 0.0
    returns = [b / a - 1 for a, b in zip(window, window[1:])]
    vol = statistics.stdev(returns) * math.sqrt(365)
    size = min(TARGET_VOL / vol, 1.0) if vol > 0 else 1.0
    return math.copysign(size, change)


def needs_change(applied: float, target: float) -> bool:
    """Whether a position at weight `applied` should be moved to `target`."""
    if (applied > 0) != (target > 0) or (applied < 0) != (target < 0):
        return True
    return abs(target - applied) > RESIZE_BAND * abs(applied)
