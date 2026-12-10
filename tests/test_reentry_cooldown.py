"""After a position closes, the same symbol may not be entered again for an hour.

The backtest can re-enter at the earliest on the next 1h bar; live used to
re-enter 11 seconds after a stop-out.
"""
import asyncio

from atomic_trader.core.risk_state import RiskStateStore
from atomic_trader.live_trader import AsyncLiveTrader
from atomic_trader.risk_manager import REENTRY_COOLDOWN_SEC, RiskManager

NOW = 1_000_000.0


def _can_open(rm, symbol, at):
    return rm.can_open_position(symbol, 2.5, current_time=at, silent=True)


def test_same_symbol_waits_an_hour_other_symbols_do_not():
    rm = RiskManager()
    rm.record_exit("SOLUSDT", current_time=NOW)

    ok, reason = _can_open(rm, "SOLUSDT", NOW + 12)
    assert not ok and "cooldown" in reason and "60 min left" in reason
    assert not _can_open(rm, "SOLUSDT", NOW + REENTRY_COOLDOWN_SEC - 1)[0]
    assert _can_open(rm, "SOLUSDT", NOW + REENTRY_COOLDOWN_SEC)[0]
    assert _can_open(rm, "ETHUSDT", NOW + 12)[0]


def test_backtest_is_unaffected_without_exits():
    rm = RiskManager()
    assert rm.last_exit_at == {}
    assert _can_open(rm, "BTCUSDT", NOW)[0]


def test_cooldown_survives_restart(tmp_path):
    path = tmp_path / "state.json"
    rm = RiskManager()
    rm.record_exit("ETHUSDT", current_time=NOW)
    rm.record_exit("SOLUSDT", current_time=NOW - 2 * REENTRY_COOLDOWN_SEC)  # long expired
    RiskStateStore(path).save(rm)

    fresh = RiskManager()
    notes = RiskStateStore(path).restore(fresh, now=NOW + 600, today=rm.last_reset_date)
    assert fresh.last_exit_at == {"ETHUSDT": NOW}
    assert any("ETHUSDT re-entry cooldown 50 min" in n for n in notes)
    assert not _can_open(fresh, "ETHUSDT", NOW + 600)[0]
    assert _can_open(fresh, "SOLUSDT", NOW + 600)[0]


# ── live trader: every full close starts the cooldown ─────────────────────────

class _Exchange:
    def __init__(self, positions=()):
        self.positions = list(positions)

    def market_order(self, *args):
        return "order-1"

    def get_positions(self):
        return self.positions


def _trader(positions, exchange):
    t = AsyncLiveTrader.__new__(AsyncLiveTrader)
    t.risk_manager = RiskManager()
    t.risk_manager.positions = positions
    t.exchange = exchange
    t.logged = []
    t._log_trade = lambda symbol, pos, pnl, **kw: t.logged.append((symbol, kw.get("reason")))
    return t


def _pos(size=10.0):
    return {"direction": "LONG", "size": size, "entry_price": 100.0, "pnl": -20.0}


def test_bot_close_starts_cooldown():
    t = _trader({"SOLUSDT": _pos()}, _Exchange())
    asyncio.run(t._close_position("SOLUSDT", t.risk_manager.positions["SOLUSDT"], 98.0, reason="STOP LOSS"))
    assert "SOLUSDT" in t.risk_manager.last_exit_at
    assert not _can_open(t.risk_manager, "SOLUSDT", t.risk_manager.last_exit_at["SOLUSDT"] + 12)[0]


def test_exchange_stop_starts_cooldown():
    t = _trader({"ETHUSDT": _pos()}, _Exchange(positions=[]))  # exchange SL already closed it
    asyncio.run(t._reconcile_positions())
    assert t.logged == [("ETHUSDT", "EXCHANGE_CLOSED")]
    assert "ETHUSDT" in t.risk_manager.last_exit_at


def test_failed_close_does_not_start_cooldown():
    class Failing(_Exchange):
        def market_order(self, *args):
            raise RuntimeError("rejected")

    t = _trader({"SOLUSDT": _pos()}, Failing())
    asyncio.run(t._close_position("SOLUSDT", t.risk_manager.positions["SOLUSDT"], 98.0))
    assert t.risk_manager.last_exit_at == {}
    assert "SOLUSDT" in t.risk_manager.positions


def test_last_partial_take_profit_starts_cooldown():
    pos = {**_pos(), "stop_loss": 98.0, "take_profit": 105.0}
    t = _trader({"BTCUSDT": pos}, _Exchange())
    t.aggregator = type("Agg", (), {"store": type("S", (), {"get_latest": lambda self, s: {"price": 103.0}})()})()

    async def final_tp(symbol, p, price, direction):
        p["size"] = 0  # TP2 closed the rest

    t._manage_trailing_and_partial_tp = final_tp
    asyncio.run(t._analyze_symbol("BTCUSDT"))
    assert "BTCUSDT" not in t.risk_manager.positions
    assert "BTCUSDT" in t.risk_manager.last_exit_at
