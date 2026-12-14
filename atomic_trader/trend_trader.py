"""Live trader for the slow trend rule in trend.py (Bybit Demo by default).

Once a day, after the UTC daily candle closes, each coin is moved to its target
position. In between, the bot only watches: there is no take-profit, trailing
stop or re-entry. Two brakes remain:

- a 3% daily loss closes everything until the next UTC day;
- a wide stop on Bybit itself covers the time the bot is offline. If it fires,
  the coin is looked at again at the next daily decision.

The exchange is the source of truth for what is open. The state file only
remembers what the bot decided, so a restart never trades twice in a day.
"""
from __future__ import annotations

import csv
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from colorama import Fore, Style

from atomic_trader.exchange.bybit_client import BybitClient
from atomic_trader.journal import TradeJournal, new_trade_id, update_excursion
from atomic_trader.trend import (DAY_MS, DISASTER_STOP, closed_daily_closes,
                                 needs_change, target_weight)

SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
DAILY_LOSS_LIMIT = 0.03
MARKET_URL = "https://api.bybit.com"  # public klines, the backtest's data; no key is sent
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATE_PATH = ROOT / ".trend_state.json"


def _sign(direction: str) -> int:
    return 1 if direction == "LONG" else -1


class TrendTrader:
    def __init__(self, interval: int = 60, exchange=None, market=None, journal=None,
                 state_path=None, csv_path="trade_history.csv", symbols=None, clock=time.time):
        self.interval = interval
        self.exchange = exchange or BybitClient()
        self.market = market or BybitClient(api_key="", api_secret="", base_url=MARKET_URL)
        self.journal = journal or TradeJournal()
        self.state_path = Path(state_path or os.getenv("TREND_STATE_PATH") or DEFAULT_STATE_PATH)
        self.csv_path = csv_path
        self.symbols = symbols or SYMBOLS
        self.clock = clock
        self.metrics = None
        self.state = {"day": None, "day_start_equity": 0.0, "halted": False,
                      "decided": {}, "positions": {}}
        try:
            self.state.update(json.loads(self.state_path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass

    # ── Loop ─────────────────────────────────────────────────────────────────

    def run(self) -> None:
        env = self.exchange.environment
        color = Fore.RED if env.startswith("MAINNET") else Fore.GREEN
        print(f"{color}[+] Daily trend trader started (Bybit {env}): {', '.join(self.symbols)}{Style.RESET_ALL}")
        self._start_metrics()
        while True:
            try:
                self.tick()
            except Exception as e:  # a bad response must not stop the bot
                print(f"{Fore.RED}[ERROR] tick failed: {e!r}{Style.RESET_ALL}")
            time.sleep(self.interval)

    def tick(self) -> None:
        now = self.clock()
        today = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
        print(f"\n{Fore.CYAN}--- LIVE TICK: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now))} ---{Style.RESET_ALL}")

        live = self._positions()
        balance = self.exchange.get_usdt_balance()
        if balance is None:
            print(f"{Fore.YELLOW}[!] No USDT balance from Bybit, skipping this tick{Style.RESET_ALL}")
            return
        equity = balance + sum(p["unrealized_pnl"] for p in live.values())

        if self.state["day"] != today:
            self.state.update(day=today, day_start_equity=equity, halted=False)
        self._sync(live)
        start = self.state["day_start_equity"]
        print(f"[EQUITY] ${equity:,.2f} | today {equity / start - 1:+.2%}")

        if not self.state["halted"] and equity <= start * (1 - DAILY_LOSS_LIMIT):
            self.state["halted"] = True
            print(f"{Fore.RED}[CRITICAL] Daily loss limit reached: closing everything until the next UTC day{Style.RESET_ALL}")

        if self.state["halted"]:
            for symbol, pos in live.items():
                price = pos["entry_price"] + _sign(pos["direction"]) * pos["unrealized_pnl"] / pos["qty"]
                self._close(symbol, pos, price, reason="DAILY_LOSS")
        else:
            for symbol in self.symbols:
                if self.state["decided"].get(symbol) != today:
                    try:
                        if self._decide(symbol, live.get(symbol), equity, now):
                            self.state["decided"][symbol] = today
                    except Exception as e:  # retried next tick; other coins still run
                        print(f"{Fore.RED}[ERROR] {symbol} daily decision failed: {e!r}{Style.RESET_ALL}")
                    self._save()

        self._protect(self._positions())
        self._save()
        self._update_metrics(equity)

    def _positions(self) -> dict:
        return {p["symbol"]: p for p in self.exchange.get_positions() if p["symbol"] in self.symbols}

    def _sync(self, live: dict) -> None:
        """Make the state agree with what is open on Bybit."""
        known = self.state["positions"]
        for symbol in list(known):
            if symbol not in live or live[symbol]["direction"] != known[symbol]["direction"]:
                gone = known.pop(symbol)
                print(f"{Fore.MAGENTA}[CLOSED] {symbol} {gone['direction']} was closed on the exchange{Style.RESET_ALL}")
                self._log_exit(symbol, gone, gone["size"], gone.get("pnl", 0.0), "EXCHANGE_CLOSED", None)
        for symbol, p in live.items():
            pos = known.get(symbol)
            if pos is None:
                print(f"{Fore.GREEN}[+] Took over {symbol} {p['direction']} qty={p['qty']} entry=${p['entry_price']:.2f}{Style.RESET_ALL}")
                pos = known[symbol] = {"direction": p["direction"], "weight": None,
                                       "trade_id": new_trade_id(symbol), "loaded_from_exchange": True}
            pos.update(size=p["qty"], entry_price=p["entry_price"], pnl=p["unrealized_pnl"])
            price = p["entry_price"] + _sign(p["direction"]) * p["unrealized_pnl"] / p["qty"]
            update_excursion(pos, price)
            print(f"{Fore.YELLOW}[POS]{Style.RESET_ALL} {symbol}: {p['direction']} qty {p['qty']} | "
                  f"entry ${p['entry_price']:.2f} | now ${price:.2f} | PnL ${p['unrealized_pnl']:+.2f}")

    # ── Daily decision ───────────────────────────────────────────────────────

    def _decide(self, symbol: str, live: dict | None, equity: float, now: float) -> bool:
        """Move one coin to today's target. False means: try again next tick."""
        rows = self.market.get("/v5/market/kline", {"category": "linear", "symbol": symbol,
                                                    "interval": "D", "limit": "40"}, signed=False)["list"]
        closed = closed_daily_closes(rows, int(now * 1000))
        yesterday = (int(now * 1000) // DAY_MS - 1) * DAY_MS
        if not closed or closed[-1][0] != yesterday:
            print(f"{Fore.YELLOW}[!] {symbol} yesterday's daily candle is not available yet{Style.RESET_ALL}")
            return False
        closes = [c for _, c in closed]
        target = target_weight(closes)
        if target is None:
            print(f"{Fore.YELLOW}[!] {symbol} not enough daily candles{Style.RESET_ALL}")
            return False

        price = float(rows[0][4])  # newest row is today's open candle: the last price
        budget = equity / len(self.symbols)
        have = _sign(live["direction"]) * live["qty"] if live else 0.0
        saved = self.state["positions"].get(symbol, {}).get("weight")
        applied = saved if live and saved is not None else have * price / budget
        change = closes[-1] / closes[-31] - 1
        print(f"[TREND] {symbol}: 30-day change {change:+.1%} | holding {applied:+.2f} | target {target:+.2f}")

        if not needs_change(applied, target):
            if live:
                self.state["positions"][symbol]["weight"] = applied
            return True
        return self._move_to(symbol, live, target, target * budget / price, price,
                             context={"strategy": "trend30", "weight": round(target, 4),
                                      "change_30d": round(change, 4), "signal_price": price})

    def _move_to(self, symbol: str, live: dict | None, weight: float, want: float,
                 price: float, context: dict) -> bool:
        have = _sign(live["direction"]) * live["qty"] if live else 0.0
        if have and have * want <= 0:
            if not self._close(symbol, live, price, reason="TREND_FLIP"):
                return False
            have, live = 0.0, None
        if not want:
            return True

        direction = "LONG" if want > 0 else "SHORT"
        delta = abs(want) - abs(have)
        qty = self.exchange.round_qty(symbol, abs(delta))
        if qty <= 0:
            if live:
                self.state["positions"][symbol]["weight"] = weight
            return True

        if delta < 0:
            opposite = "SHORT" if direction == "LONG" else "LONG"
            self.exchange.market_order(symbol, opposite, qty, True)
            pos = self.state["positions"][symbol]
            pnl = (price - live["entry_price"]) * qty * _sign(direction)
            pos.update(size=live["qty"] - qty, weight=weight)
            self._log_exit(symbol, pos, qty, pnl, "TREND_RESIZE", price, partial=True)
            print(f"{Fore.CYAN}[RESIZE] {symbol} {direction} reduced by {qty:g}{Style.RESET_ALL}")
            return True

        try:
            self.exchange.set_leverage(symbol, 1)
        except Exception as e:
            print(f"{Fore.RED}[!] Leverage set FAILED for {symbol}: {e}{Style.RESET_ALL}")
        order_id = self.exchange.market_order(symbol, direction, qty)
        print(f"{Fore.GREEN}[✓] {symbol} {'added to' if live else 'opened'} {direction}: "
              f"qty {qty:g} @ ~${price:.2f} (#{order_id}){Style.RESET_ALL}")
        if live:
            self.state["positions"][symbol].update(size=live["qty"] + qty, weight=weight)
            return True

        entry = price
        try:  # the order response has no fill price
            for p in self.exchange.get_positions(symbol):
                entry, qty = p["entry_price"] or price, p["qty"]
        except Exception as e:
            print(f"{Fore.YELLOW}[!] Could not verify fill for {symbol}: {e}{Style.RESET_ALL}")
        pos = self.state["positions"][symbol] = {
            "direction": direction, "weight": weight, "size": qty, "entry_price": entry, "pnl": 0.0,
            "trade_id": new_trade_id(symbol), "opened_at": self.clock(), "order_id": order_id,
            "stop_loss": self._stop_price(direction, entry),
        }
        self.journal.entry(pos["trade_id"], symbol, pos, {**context, "requested_size": abs(want)})
        return True

    def _close(self, symbol: str, live: dict, price: float, reason: str) -> bool:
        opposite = "SHORT" if live["direction"] == "LONG" else "LONG"
        try:
            self.exchange.market_order(symbol, opposite, live["qty"], True)
        except Exception as e:
            print(f"{Fore.RED}[ERROR] Failed to close {symbol}: {e}{Style.RESET_ALL}")
            return False
        pos = self.state["positions"].pop(symbol, {"direction": live["direction"]})
        pnl = (price - live["entry_price"]) * live["qty"] * _sign(live["direction"])
        print(f"{Fore.GREEN}[✓] Closed {symbol} {live['direction']} ({reason}), about ${pnl:+.2f}{Style.RESET_ALL}")
        self._log_exit(symbol, {**pos, "entry_price": live["entry_price"]}, live["qty"], pnl, reason, price)
        return True

    # ── Exchange-side stop ───────────────────────────────────────────────────

    @staticmethod
    def _stop_price(direction: str, entry: float) -> float:
        return round(entry * (1 - DISASTER_STOP * _sign(direction)), 2)

    def _protect(self, live: dict) -> None:
        """Every position carries the wide stop and no take-profit, including
        ones taken over with the old strategy's tight stop and target."""
        for symbol, p in live.items():
            stop = self._stop_price(p["direction"], p["entry_price"])
            if abs(p.get("stop_loss", 0) - stop) <= 0.001 * stop and not p.get("take_profit"):
                continue
            try:
                self.exchange.set_trading_stop(symbol, stop, 0)
                print(f"{Fore.GREEN}[✓] {symbol} exchange stop set at ${stop:.2f}{Style.RESET_ALL}")
            except Exception as e:
                print(f"{Fore.RED}[!] Exchange stop not set for {symbol}: {e}{Style.RESET_ALL}")

    # ── Records ──────────────────────────────────────────────────────────────

    def _log_exit(self, symbol: str, pos: dict, qty: float, pnl: float, reason: str,
                  price: float | None, partial: bool = False) -> None:
        self.journal.exit(symbol, pos, qty, pnl, reason, price, partial)
        if not self.csv_path:
            return
        try:
            new = not os.path.isfile(self.csv_path)
            with open(self.csv_path, "a", newline="") as f:
                writer = csv.writer(f)
                if new:
                    writer.writerow(["Timestamp", "Symbol", "Direction", "Size", "Entry_Price", "PnL", "Reason"])
                writer.writerow([datetime.now().strftime("%Y-%m-%d %H:%M:%S"), symbol, pos.get("direction"),
                                 qty, pos.get("entry_price", 0), round(pnl, 4), reason])
        except OSError as e:
            print(f"{Fore.RED}[!] Failed to write to CSV: {e}{Style.RESET_ALL}")

    def _save(self) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(self.state), encoding="utf-8")
            os.replace(tmp, self.state_path)
        except OSError as e:
            print(f"{Fore.RED}[!] State save failed: {e}{Style.RESET_ALL}")

    def _start_metrics(self) -> None:
        from prometheus_client import Gauge, start_http_server
        try:
            start_http_server(8000, addr="127.0.0.1")
        except OSError as e:
            print(f"{Fore.RED}[!] Could not start metrics server: {e}{Style.RESET_ALL}")
        self.metrics = {name: Gauge(f"atomic_live_{name}", name.replace("_", " "))
                        for name in ("capital", "open_positions", "total_pnl", "circuit_breaker_active")}

    def _update_metrics(self, equity: float) -> None:
        if not self.metrics:
            return
        positions = self.state["positions"].values()
        self.metrics["capital"].set(equity)
        self.metrics["open_positions"].set(len(positions))
        self.metrics["total_pnl"].set(sum(p.get("pnl", 0) for p in positions))
        self.metrics["circuit_breaker_active"].set(1 if self.state["halted"] else 0)
