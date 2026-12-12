"""Circuit breakers run every tick; their reductions must not compound."""
import asyncio
import time

import pytest

from atomic_trader import live_trader
from atomic_trader.live_trader import AsyncLiveTrader


class _Store:
    def __init__(self, atr_pct=0.0, prices=None, funding=None):
        self.atr_pct = atr_pct
        self.prices = prices or {}
        self.funding = funding or {}

    def get_atr(self, symbol, period=14):
        return 1.0

    def get_atr_percentile(self, symbol, lookback=100, period=14):
        return self.atr_pct

    def get(self, symbol, key, default=0):
        if key == "price":
            return self.prices.get(symbol, default)
        if key == "funding_rate":
            return self.funding.get(symbol, default)
        return default


class _Risk:
    def __init__(self, positions):
        self.positions = positions
        self.halt_until = 0

    def get_mark_to_market_capital(self):
        return 10_000.0


def _trader(positions, store):
    t = AsyncLiveTrader.__new__(AsyncLiveTrader)
    t.aggregator = type("Agg", (), {"store": store})()
    t.risk_manager = _Risk(positions)
    t.symbols_to_track = list(positions)
    t.partial_calls, t.close_calls = [], []

    async def partial(symbol, pos, qty, price, reason):
        t.partial_calls.append((symbol, round(qty, 6), reason))
        pos["size"] -= qty
        return True

    async def close(symbol, pos, price, reason):
        t.close_calls.append((symbol, reason))
        del t.risk_manager.positions[symbol]

    t._partial_close_position = partial
    t._close_position = close
    return t


def _pos(size, entry=100.0, pnl=0.0, sl=0.0, direction="SHORT", **extra):
    return {"direction": direction, "size": size, "entry_price": entry, "pnl": pnl, "stop_loss": sl, **extra}


def _ticks(t, n):
    for _ in range(n):
        asyncio.run(t._check_circuit_breakers())


def test_vol_spike_only_warns():
    # A 1m ATR in the top 5% of the last 100 minutes happens ~7% of the time;
    # cutting on it halved nearly every trade, and the backtest has no such cut.
    positions = {"SOLUSDT": _pos(70.0)}
    t = _trader(positions, _Store(atr_pct=0.99, prices={"SOLUSDT": 100.0}))
    _ticks(t, 10)
    assert t.partial_calls == [] and t.close_calls == []
    assert positions["SOLUSDT"]["size"] == 70.0


def _long_with_high_funding(size):
    positions = {"ETHUSDT": _pos(size, direction="LONG")}
    return positions, _Store(prices={"ETHUSDT": 100.0}, funding={"ETHUSDT": 0.002})


def test_reduction_happens_only_once():
    positions, store = _long_with_high_funding(70.0)
    t = _trader(positions, store)
    _ticks(t, 10)
    assert t.partial_calls == [("ETHUSDT", 21.0, "HIGH_FUNDING_REDUCE")]
    assert positions["ETHUSDT"]["size"] == pytest.approx(49.0)


def test_reduction_below_exchange_minimum_is_not_retried():
    positions, store = _long_with_high_funding(0.01)
    t = _trader(positions, store)
    calls = []

    async def too_small(symbol, pos, qty, price, reason):
        calls.append(reason)
        return None

    t._partial_close_position = too_small
    _ticks(t, 5)
    assert calls == ["HIGH_FUNDING_REDUCE"]


def test_failed_reduction_is_retried_next_tick():
    positions, store = _long_with_high_funding(1.0)
    t = _trader(positions, store)
    calls = []

    async def failing(symbol, pos, qty, price, reason):
        calls.append(reason)
        return False

    t._partial_close_position = failing
    _ticks(t, 3)
    assert len(calls) == 3


def test_worst_performer_ignores_noise_losses():
    # three positions each down a few cents (<0.5% of notional)
    positions = {s: _pos(1.0, entry=100.0, pnl=-0.05) for s in ("A", "B", "C")}
    t = _trader(positions, _Store(prices={s: 100.0 for s in positions}))
    _ticks(t, 5)
    assert t.close_calls == []


def test_worst_performer_closes_once_per_cooldown(monkeypatch):
    positions = {s: _pos(1.0, entry=100.0, pnl=-1.0 * (i + 1)) for i, s in enumerate(("A", "B", "C", "D"))}
    t = _trader(positions, _Store(prices={s: 100.0 for s in positions}))
    _ticks(t, 5)
    assert t.close_calls == [("D", "WORST_PERFORMER")]

    now = time.time()
    monkeypatch.setattr(live_trader.time, "time", lambda: now + live_trader.WORST_PERFORMER_COOLDOWN + 1)
    _ticks(t, 1)
    assert t.close_calls[-1] == ("C", "WORST_PERFORMER")


def _positions_at_0204(now):
    # The live book on 2026-12-12 02:04:53, 11 s after the BTC entry. Before
    # the grace period the fresh BTC short made three losers and SOL was closed.
    return {
        "BTCUSDT": _pos(0.258, entry=47266.40, pnl=-6.04, opened_at=now - 11),
        "ETHUSDT": _pos(8.49, entry=1443.71, pnl=-88.30, opened_at=now - 9 * 3600),
        "SOLUSDT": _pos(214.1, entry=57.15, pnl=-107.05, opened_at=now - 74 * 60),
    }


def test_fresh_entry_does_not_count_as_a_losing_position():
    now = time.time()
    positions = _positions_at_0204(now)
    t = _trader(positions, _Store(prices={s: 1.0 for s in positions}))
    _ticks(t, 5)
    assert t.close_calls == []
    assert set(positions) == {"BTCUSDT", "ETHUSDT", "SOLUSDT"}


def test_position_counts_once_the_grace_period_is_over(monkeypatch):
    now = time.time()
    positions = _positions_at_0204(now)
    t = _trader(positions, _Store(prices={s: 1.0 for s in positions}))
    monkeypatch.setattr(live_trader.time, "time", lambda: now + live_trader.WORST_PERFORMER_GRACE + 1)
    _ticks(t, 1)
    assert t.close_calls == [("SOLUSDT", "WORST_PERFORMER")]


def test_fresh_position_is_never_the_one_closed():
    now = time.time()
    positions = {
        "A": _pos(1.0, pnl=-0.6, opened_at=now - 7200),
        "B": _pos(1.0, pnl=-0.7, opened_at=now - 7200),
        "C": _pos(1.0, pnl=-0.8),            # taken over from Bybit: no open time, counts
        "D": _pos(1.0, pnl=-2.0, opened_at=now - 60),
    }
    t = _trader(positions, _Store(prices={s: 100.0 for s in positions}))
    _ticks(t, 1)
    assert t.close_calls == [("C", "WORST_PERFORMER")]
