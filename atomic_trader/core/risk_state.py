"""Persist risk-manager brakes across restarts.

Without this, restarting the bot silently lifts every brake: the
consecutive-loss / drawdown pause (halt_until), the loss streak counter, and
the daily 3% loss baseline (re-anchored to the post-loss balance). The state
is a small JSON file next to the repo; it is ignored by git.

Only state that is still meaningful is restored: a pause that has already
expired is dropped, and the daily baseline is kept only for the same UTC day.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_STATE_PATH = Path(__file__).resolve().parents[2] / ".risk_state.json"


class RiskStateStore:
    def __init__(self, path: str | os.PathLike | None = None):
        self.path = Path(path or os.getenv("RISK_STATE_PATH") or DEFAULT_STATE_PATH)
        self._last_saved: dict | None = None

    @staticmethod
    def snapshot(rm) -> dict:
        return {
            "halt_until": float(rm.halt_until or 0),
            "consecutive_losses": int(rm.consecutive_losses),
            "daily_start_capital": float(rm.daily_start_capital),
            "daily_date": rm.last_reset_date.isoformat(),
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
        now = time.time() if now is None else now
        today = today or datetime.now(timezone.utc).date()
        notes = []

        halt_until = float(state.get("halt_until") or 0)
        if halt_until > now:
            rm.halt_until = max(rm.halt_until, halt_until)
            notes.append(f"trading paused for another {int((halt_until - now) // 60)} min")

        rm.consecutive_losses = int(state.get("consecutive_losses") or 0)
        if rm.consecutive_losses:
            notes.append(f"loss streak {rm.consecutive_losses}")

        if state.get("daily_date") == today.isoformat() and state.get("daily_start_capital"):
            rm.daily_start_capital = float(state["daily_start_capital"])
            rm.last_reset_date = today
            notes.append(f"daily baseline ${rm.daily_start_capital:,.2f}")

        self._last_saved = self.snapshot(rm)
        return notes
