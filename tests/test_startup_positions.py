"""A restart must not change the outcome of an open trade.

On 2026-12-10 a deploy restarted the bot during RISK_OFF; the startup code gave
the open SOL and ETH longs a stop just above entry, so both closed at once.
"""
import asyncio
import json

import pytest

from atomic_trader.core.risk_state import RiskStateStore
from atomic_trader.live_trader import AsyncLiveTrader
from atomic_trader.risk_manager import RiskManager

ENTRY = 60.0


def _live(symbol="SOLUSDT", direction="LONG", **kw):
    """A position as BybitClient.get_positions returns it."""
    return {"symbol": symbol, "direction": direction, "qty": 10.0, "entry_price": ENTRY,
            "unrealized_pnl": -5.0, "leverage": 1.0, "liq_price": 0.0,
            "stop_loss": 0.0, "take_profit": 0.0, **kw}


class _Exchange:
    def __init__(self, positions):
        self.positions = positions
        self.orders = []
        self.fail_queries = 0

    def get_positions(self, symbol=None):
        if self.fail_queries:
            self.fail_queries -= 1
            raise RuntimeError("retCode 10006: Too many visits")
        return self.positions

    def market_order(self, *args):
        self.orders.append(args)
        return "order-1"


class _Store:
    def __init__(self, price):
        self.price = price

    def get_latest(self, symbol):
        return {"price": self.price}

    def get_atr(self, *args, **kw):
        return None


def _trader(tmp_path, positions, regime="RISK_OFF", saved=None, price=59.5):
    path = tmp_path / "state.json"
    if saved is not None:
        path.write_text(json.dumps({"positions": saved}))
    t = AsyncLiveTrader.__new__(AsyncLiveTrader)
    t.risk_manager = RiskManager()
    t.risk_manager.regime = regime
    t.risk_state = RiskStateStore(path)
    t.risk_state.restore(t.risk_manager)
    t.exchange = _Exchange(positions)
    t.aggregator = type("Agg", (), {"store": _Store(price)})()
    t._log_trade = lambda *a, **kw: None
    return t


def _start(t):
    """Startup plus the first look at each position."""
    asyncio.run(t._load_existing_positions())
    asyncio.run(t._reconcile_positions())
    for symbol in list(t.risk_manager.positions):
        asyncio.run(t._analyze_symbol(symbol))


@pytest.mark.parametrize("regime", ["RISK_ON", "MIXED", "RISK_OFF"])
@pytest.mark.parametrize("symbol, direction, price", [
    ("SOLUSDT", "LONG", 59.5), ("ETHUSDT", "LONG", 60.5), ("BTCUSDT", "LONG", 59.5), ("SOLUSDT", "SHORT", 60.5),
])
def test_restart_never_closes_a_position(tmp_path, regime, symbol, direction, price):
    t = _trader(tmp_path, [_live(symbol, direction)], regime=regime, price=price)
    _start(t)
    assert t.exchange.orders == []
    assert symbol in t.risk_manager.positions


def test_saved_levels_win_even_in_risk_off(tmp_path):
    saved = {"SOLUSDT": {"direction": "LONG", "entry_price": ENTRY, "stop_loss": 60.0, "trailing_stop": 60.0,
                         "take_profit": 63.2, "initial_stop_loss": 58.7, "initial_take_profit": 63.2,
                         "tp1_hit": True, "trade_id": "SOLUSDT-old"}}
    t = _trader(tmp_path, [_live(stop_loss=58.7, take_profit=63.2)], saved=saved, price=60.5)
    _start(t)
    pos = t.risk_manager.positions["SOLUSDT"]
    assert pos["stop_loss"] == pos["trailing_stop"] == 60.0  # break-even, not Bybit's original stop
    assert pos["take_profit"] == 63.2 and pos["initial_stop_loss"] == 58.7
    assert pos["tp1_hit"] and pos["trade_id"] == "SOLUSDT-old"
    assert t.exchange.orders == []


def test_bybit_levels_are_used_when_nothing_is_saved(tmp_path):
    t = _trader(tmp_path, [_live(stop_loss=58.5, take_profit=62.5)])
    _start(t)
    pos = t.risk_manager.positions["SOLUSDT"]
    assert pos["stop_loss"] == pos["trailing_stop"] == 58.5 and pos["take_profit"] == 62.5


@pytest.mark.parametrize("direction, sl, tp", [("LONG", 58.8, 63.0), ("SHORT", 61.2, 57.0)])
def test_defaults_when_nothing_is_saved_or_on_bybit(tmp_path, direction, sl, tp):
    t = _trader(tmp_path, [_live(direction=direction)])
    _start(t)
    pos = t.risk_manager.positions["SOLUSDT"]
    assert pos["stop_loss"] == pytest.approx(sl) and pos["take_profit"] == pytest.approx(tp)


def test_bybit_stop_at_break_even_keeps_a_meaningful_1r(tmp_path):
    t = _trader(tmp_path, [_live(stop_loss=ENTRY, take_profit=63.0)], price=60.5)
    _start(t)
    pos = t.risk_manager.positions["SOLUSDT"]
    assert pos["stop_loss"] == ENTRY
    assert pos["initial_stop_loss"] == pytest.approx(58.8)  # 1R stays 2%
    assert t.exchange.orders == []  # +0.8% is not yet 1.5R, so no partial TP


def test_stop_crossed_while_the_bot_was_down_still_closes(tmp_path):
    t = _trader(tmp_path, [_live(stop_loss=58.8, take_profit=63.0)], price=58.0)
    _start(t)
    assert t.exchange.orders == [("SOLUSDT", "SHORT", 10.0, True)]
    assert t.risk_manager.positions == {}


def test_failed_startup_query_still_restores_saved_levels(tmp_path):
    saved = {"SOLUSDT": {"direction": "LONG", "entry_price": ENTRY, "stop_loss": 59.0, "trailing_stop": 59.0,
                         "take_profit": 63.2, "trade_id": "SOLUSDT-old"}}
    t = _trader(tmp_path, [_live()], saved=saved)
    t.exchange.fail_queries = 1
    _start(t)
    pos = t.risk_manager.positions["SOLUSDT"]
    assert pos["stop_loss"] == 59.0 and pos["trade_id"] == "SOLUSDT-old"
