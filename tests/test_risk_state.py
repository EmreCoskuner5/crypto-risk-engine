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
