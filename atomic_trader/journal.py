"""Structured trade journal (JSON lines) for post-hoc performance analysis.

trade_history.csv only records exits. The journal also records every entry with
the signal context that triggered it, and every exit with excursion stats, so a
later review can answer *why* trades win or lose:

  entry: trade_id, symbol, direction, qty, price, stop_loss, take_profit,
         regime, regime_score, obi, vol_regime, trend_regime, atr, order_id
  exit:  trade_id, symbol, direction, reason, qty, remaining_qty, entry_price,
         exit_price, pnl_est, partial, mae_pct, mfe_pct, holding_sec

mae_pct / mfe_pct are the worst / best unrealised move seen while the position
was open, as a fraction of entry price (positive = favourable for MFE,
negative = adverse for MAE). PnL here is the bot's estimate before fees; the
review script reconciles against Bybit's closed-PnL records, which include fees.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

DEFAULT_JOURNAL_PATH = Path(__file__).resolve().parents[1] / "data" / "journal" / "trades.jsonl"


def new_trade_id(symbol: str) -> str:
    return f"{symbol}-{int(time.time() * 1000)}"


def update_excursion(pos: dict, price: float) -> None:
    """Track best/worst move of an open position (call every tick)."""
    entry = pos.get("entry_price") or 0
    if entry <= 0 or not price:
        return
    move = (price - entry) / entry
    if pos.get("direction") == "SHORT":
        move = -move
    pos["mfe_pct"] = max(pos.get("mfe_pct", 0.0), move)
    pos["mae_pct"] = min(pos.get("mae_pct", 0.0), move)
    pos["last_price"] = price


class TradeJournal:
    def __init__(self, path: str | os.PathLike | None = None):
        self.path = Path(path or os.getenv("TRADE_JOURNAL_PATH") or DEFAULT_JOURNAL_PATH)

    def record(self, event: str, **fields) -> None:
        row = {"ts": time.time(), "event": event, **fields}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, default=str) + "\n")
        except OSError as e:  # never let journaling break trading
            print(f"[!] Trade journal write failed: {e}")

    def entry(self, trade_id: str, symbol: str, pos: dict, context: dict) -> None:
        self.record(
            "entry", trade_id=trade_id, symbol=symbol, direction=pos.get("direction"),
            qty=pos.get("size"), price=pos.get("entry_price"),
            stop_loss=pos.get("stop_loss"), take_profit=pos.get("take_profit"),
            order_id=pos.get("order_id"), **context,
        )

    def exit(self, symbol: str, pos: dict, qty: float, pnl: float, reason: str,
             exit_price: float | None, partial: bool) -> None:
        opened = pos.get("opened_at")
        self.record(
            "exit", trade_id=pos.get("trade_id"), symbol=symbol,
            direction=pos.get("direction"), reason=reason, qty=qty,
            remaining_qty=pos.get("size", 0) if partial else 0,
            entry_price=pos.get("entry_price"),
            exit_price=exit_price if exit_price else pos.get("last_price"),
            pnl_est=round(pnl, 6), partial=partial,
            mae_pct=round(pos.get("mae_pct", 0.0), 6), mfe_pct=round(pos.get("mfe_pct", 0.0), 6),
            holding_sec=round(time.time() - opened, 1) if opened else None,
            loaded_from_exchange=pos.get("loaded_from_exchange", False),
        )
