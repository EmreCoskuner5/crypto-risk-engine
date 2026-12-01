from datetime import date

from atomic_trader.core.risk_state import RiskStateStore
from atomic_trader.risk_manager import RiskManager


def _losing_streak(rm, now):
    for _ in range(3):
        rm.update_capital_after_trade(-10, current_time=now, silent=True)


def test_pause_survives_restart(tmp_path):
    path = tmp_path / "state.json"
    now = 1_000_000.0
    rm = RiskManager(initial_capital=10000.0)
    _losing_streak(rm, now)
    RiskStateStore(path).save(rm)

    fresh = RiskManager(initial_capital=10000.0)
    RiskStateStore(path).restore(fresh, now=now + 600, today=rm.last_reset_date)
    ok, reason = fresh.can_open_position("BTCUSDT", 2.5, current_time=now + 600, silent=True)
    assert not ok and "consecutive losses" in reason
    assert fresh.consecutive_losses == 3


def test_expired_pause_and_old_baseline_are_dropped(tmp_path):
    path = tmp_path / "state.json"
    now = 1_000_000.0
    rm = RiskManager(initial_capital=10000.0)
    _losing_streak(rm, now)
    rm.daily_start_capital = 12345.0
    rm.last_reset_date = date(2026, 1, 1)
    RiskStateStore(path).save(rm)

    fresh = RiskManager(initial_capital=10000.0)
    RiskStateStore(path).restore(fresh, now=now + 7200, today=date(2026, 1, 2))
    assert fresh.halt_until == 0
    assert fresh.daily_start_capital == 10000.0


def test_same_day_baseline_is_restored(tmp_path):
    path = tmp_path / "state.json"
    rm = RiskManager(initial_capital=10000.0)
    rm.daily_start_capital = 10500.0
    RiskStateStore(path).save(rm)

    fresh = RiskManager(initial_capital=10200.0)
    fresh.daily_start_capital = 10200.0
    RiskStateStore(path).restore(fresh, today=rm.last_reset_date)
    assert fresh.daily_start_capital == 10500.0


def test_missing_or_corrupt_file_is_ignored(tmp_path):
    rm = RiskManager(initial_capital=10000.0)
    assert RiskStateStore(tmp_path / "none.json").restore(rm) == []
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert RiskStateStore(bad).restore(rm) == []
    assert rm.halt_until == 0


def _loaded(entry=1665.17, direction="LONG"):
    """A position as _load_existing_positions builds it after a restart."""
    return {"direction": direction, "size": 1.49, "entry_price": entry,
            "stop_loss": entry * 0.98, "take_profit": entry * 1.05,
            "tp1_hit": False, "breakeven_moved": False, "trade_id": "ETHUSDT-new"}


def test_position_state_survives_restart(tmp_path):
    path = tmp_path / "state.json"
    rm = RiskManager(initial_capital=10000.0)
    rm.positions["ETHUSDT"] = {
        "direction": "LONG", "size": 2.97, "entry_price": 1665.17,
        "stop_loss": 1665.17, "take_profit": 1748.43, "trailing_stop": 1665.17,
        "tp1_hit": True, "breakeven_moved": True, "reductions": ["VOL_SPIKE_REDUCE"],
        "trade_id": "ETHUSDT-old", "mfe_pct": 0.03, "mae_pct": -0.001, "pnl": 50.0,
    }
    RiskStateStore(path).save(rm)

    store = RiskStateStore(path)
    store.restore(RiskManager(initial_capital=10000.0), today=rm.last_reset_date)
    pos = _loaded()
    assert store.restore_position("ETHUSDT", pos)
    assert pos["reductions"] == ["VOL_SPIKE_REDUCE"]
    assert pos["stop_loss"] == 1665.17 and pos["breakeven_moved"] and pos["tp1_hit"]
    assert pos["trade_id"] == "ETHUSDT-old" and pos["mfe_pct"] == 0.03
    assert pos["size"] == 1.49  # size always comes from the exchange


def test_position_state_not_applied_to_a_different_position(tmp_path):
    path = tmp_path / "state.json"
    rm = RiskManager(initial_capital=10000.0)
    rm.positions["ETHUSDT"] = {"direction": "LONG", "entry_price": 1665.17,
                               "reductions": ["VOL_SPIKE_REDUCE"]}
    RiskStateStore(path).save(rm)

    store = RiskStateStore(path)
    store.restore(RiskManager(initial_capital=10000.0), today=rm.last_reset_date)
    other_entry = _loaded(entry=1700.0)
    other_side = _loaded(direction="SHORT")
    assert not store.restore_position("ETHUSDT", other_entry)
    assert not store.restore_position("ETHUSDT", other_side)
    assert not store.restore_position("SOLUSDT", _loaded())
    assert "reductions" not in other_entry and "reductions" not in other_side
