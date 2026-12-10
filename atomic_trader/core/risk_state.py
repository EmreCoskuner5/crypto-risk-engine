"""Persist risk-manager brakes across restarts.

Without this, restarting the bot silently lifts every brake: the
consecutive-loss / drawdown pause (halt_until), the loss streak counter, and
the daily 3% loss baseline (re-anchored to the post-loss balance). The state
is a small JSON file next to the repo; it is ignored by git.

It also keeps per-position management state (circuit-breaker reductions
already applied, partial take-profits, break-even / trailing stop, journal
trade id and excursions). Otherwise a restart re-applies one-shot reductions
and moves a break-even stop back to the initial stop.

It also keeps the time each symbol last closed, so a restart does not lift
the one-hour re-entry cooldown.

Only state that is still meaningful is restored: a pause or cooldown that has
already expired is dropped, the daily baseline is kept only for the same UTC day, and
position state only for a position with the same direction and entry price.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from atomic_trader.risk_manager import REENTRY_COOLDOWN_SEC

DEFAULT_STATE_PATH = Path(__file__).resolve().parents[2] / ".risk_state.json"

# Position fields that describe what the bot has already done to a position.
POSITION_FIELDS = (
    "reductions", "tp1_hit", "tp2_hit", "breakeven_moved", "partial_closed",
    "stop_loss", "take_profit", "trailing_stop", "initial_stop_loss", "initial_take_profit",
    "trade_id", "opened_at", "mfe_pct", "mae_pct",
)


class RiskStateStore:
    def __init__(self, path: str | os.PathLike | None = None):
        self.path = Path(path or os.getenv("RISK_STATE_PATH") or DEFAULT_STATE_PATH)
        self._last_saved: dict | None = None
        self._saved_positions: dict = {}

    @staticmethod
    def snapshot(rm) -> dict:
        return {
            "halt_until": float(rm.halt_until or 0),
            "consecutive_losses": int(rm.consecutive_losses),
            "daily_start_capital": float(rm.daily_start_capital),
            "daily_date": rm.last_reset_date.isoformat(),
            "last_exit_at": {sym: float(t) for sym, t in rm.last_exit_at.items()},
            "positions": {
                sym: {"direction": pos.get("direction"), "entry_price": pos.get("entry_price"),
                      **{k: pos[k] for k in POSITION_FIELDS if k in pos}}
                for sym, pos in rm.positions.items()
            },
        }

    def save(self, rm) -> None:
        state = self.snapshot(rm)
        if state == self._last_saved:
            return
        tmp = self.path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(state), encoding="utf-8")
            os.replace(tmp, self.path)
            self._last_saved = state
        except OSError as e:  # never let state persistence break trading
            print(f"[!] Risk state save failed: {e}")

    def restore(self, rm, now: float | None = None, today=None) -> list[str]:
        """Apply saved state to rm; returns human-readable notes of what was restored."""
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        self._saved_positions = state.get("positions") or {}
        now = time.time() if now is None else now
        today = today or datetime.now(timezone.utc).date()
        notes = []

        halt_until = float(state.get("halt_until") or 0)
        if halt_until > now:
            rm.halt_until = max(rm.halt_until, halt_until)
            notes.append(f"trading paused for another {int((halt_until - now) // 60)} min")

        for sym, t in (state.get("last_exit_at") or {}).items():
            if now - float(t) < REENTRY_COOLDOWN_SEC:
                rm.last_exit_at[sym] = max(rm.last_exit_at.get(sym, 0.0), float(t))
                notes.append(f"{sym} re-entry cooldown {int((REENTRY_COOLDOWN_SEC - (now - float(t))) // 60)} min")

        rm.consecutive_losses = int(state.get("consecutive_losses") or 0)
        if rm.consecutive_losses:
            notes.append(f"loss streak {rm.consecutive_losses}")

        if state.get("daily_date") == today.isoformat() and state.get("daily_start_capital"):
            rm.daily_start_capital = float(state["daily_start_capital"])
            rm.last_reset_date = today
            notes.append(f"daily baseline ${rm.daily_start_capital:,.2f}")

        self._last_saved = self.snapshot(rm)
        return notes

    def restore_position(self, symbol: str, pos: dict) -> bool:
        """Merge saved management state into a position loaded from the exchange.

        Applied only when direction and entry price match, i.e. it is the same
        position the bot was managing before the restart.
        """
        saved = self._saved_positions.get(symbol)
        if not saved or saved.get("direction") != pos.get("direction"):
            return False
        old, new = saved.get("entry_price") or 0, pos.get("entry_price") or 0
        if not old or abs(old - new) > 1e-9 * max(abs(old), abs(new)):
            return False
        for k in POSITION_FIELDS:
            if k in saved:
                pos[k] = list(saved[k]) if isinstance(saved[k], list) else saved[k]
        return True
