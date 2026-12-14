"""The slow trend rule and its live trader."""
import json
import math
from datetime import datetime, timezone

import pytest

from atomic_trader.trend import (DAY_MS, closed_daily_closes, needs_change,
                                 target_weight)
from atomic_trader.trend_trader import TrendTrader

NOW = datetime(2026, 12, 15, 0, 5, tzinfo=timezone.utc).timestamp()
DAY = 86_400


def _closes(end=100.0, step=0.01, n=40):
    """Daily closes ending at `end`, rising (or falling) with a little noise."""
    values = [(1 + step) ** i * (1 + 0.02 * (-1) ** i) for i in range(n)]
    return [end * v / values[-1] for v in values]


def test_weight_follows_the_30_day_direction_and_shrinks_with_volatility():
    up, down = target_weight(_closes(step=0.01)), target_weight(_closes(step=-0.01))
    assert 0 < up < 1 and -1 < down < 0
    calm = [100 * 1.001 ** i for i in range(40)]
    assert target_weight(calm) == 1.0  # never above the coin's budget
    assert target_weight(_closes(n=30)) is None


def test_weight_matches_the_formula():
    closes = _closes()
    window = closes[-31:]
    r = [b / a - 1 for a, b in zip(window, window[1:])]
    mean = sum(r) / len(r)
    vol = math.sqrt(sum((x - mean) ** 2 for x in r) / (len(r) - 1) * 365)
    assert target_weight(closes) == pytest.approx(0.20 / vol)


def test_small_weight_changes_are_ignored():
    assert not needs_change(0.40, 0.45)
    assert needs_change(0.40, 0.55)
    assert needs_change(0.40, -0.40)
    assert needs_change(0.0, 0.1)
    assert not needs_change(0.0, 0.0)


def test_the_open_day_is_not_a_close():
    day = DAY_MS * 100
    rows = [[str(day), 0, 0, 0, "3"], [str(day - DAY_MS), 0, 0, 0, "2"], [str(day - 2 * DAY_MS), 0, 0, 0, "1"]]
    assert closed_daily_closes(rows, day + 1) == [(day - 2 * DAY_MS, 1.0), (day - DAY_MS, 2.0)]


# ── Live trader ──────────────────────────────────────────────────────────────

class _Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self):
        return self.now


class _Market:
    """Public klines: `closes` are finished days, the last price is the newest of them."""

    def __init__(self, clock):
        self.clock = clock
        self.closes = _closes()
        self.stale = False

    def get(self, path, params, signed=True):
        assert path == "/v5/market/kline" and signed is False
        today = int(self.clock.now // DAY) * DAY_MS
        rows = [[str(today), 0, 0, 0, str(self.closes[-1])]]
        offset = 2 if self.stale else 1
        rows += [[str(today - (i + offset) * DAY_MS), 0, 0, 0, str(c)] for i, c in enumerate(reversed(self.closes))]
        return {"list": rows}


class _Exchange:
    environment = "DEMO"

    def __init__(self):
        self.balance = 30_000.0
        self.positions = {}
        self.orders = []
        self.stops = {}
        self.fail_orders = 0

    def get_usdt_balance(self):
        return self.balance

    def get_positions(self, symbol=None):
        return [dict(p) for s, p in self.positions.items() if symbol in (None, s)]

    def round_qty(self, symbol, qty):
        return math.floor(qty * 1000) / 1000

    def set_leverage(self, symbol, leverage=1):
        pass

    def set_trading_stop(self, symbol, stop_loss=None, take_profit=None):
        self.stops[symbol] = (stop_loss, take_profit)
        self.positions[symbol].update(stop_loss=stop_loss, take_profit=take_profit)

    def market_order(self, symbol, direction, qty, reduce_only=False):
        if self.fail_orders:
            self.fail_orders -= 1
            raise RuntimeError("retCode 10016")
        self.orders.append((symbol, direction, qty, reduce_only))
        pos = self.positions.get(symbol)
        if reduce_only:
            pos["qty"] = round(pos["qty"] - qty, 6)
            if pos["qty"] <= 0:
                del self.positions[symbol]
        elif pos:
            pos["qty"] += qty
        else:
            self.open(symbol, direction, qty, 100.0)
        return f"order-{len(self.orders)}"

    def open(self, symbol, direction, qty, entry, stop=0.0, tp=0.0):
        self.positions[symbol] = {"symbol": symbol, "direction": direction, "qty": qty, "entry_price": entry,
                                  "unrealized_pnl": 0.0, "stop_loss": stop, "take_profit": tp}


class _Journal:
    def __init__(self):
        self.entries, self.exits = [], []

    def entry(self, trade_id, symbol, pos, context):
        self.entries.append((symbol, pos["direction"], context))

    def exit(self, symbol, pos, qty, pnl, reason, exit_price, partial):
        self.exits.append((symbol, reason, qty, partial))


@pytest.fixture
def bot(tmp_path):
    clock = _Clock()

    def build(exchange=None):
        return TrendTrader(exchange=exchange or _Exchange(), market=_Market(clock), journal=_Journal(),
                           state_path=tmp_path / "state.json", csv_path=None, symbols=["BTCUSDT"], clock=clock)

    build.clock = clock
    return build


def _expected_qty(trader, equity=30_000.0):
    closes = trader.market.closes
    return math.floor(abs(target_weight(closes)) * equity / closes[-1] * 1000) / 1000


def test_opens_the_target_position_with_only_the_wide_stop(bot):
    t = bot()
    t.tick()
    assert t.exchange.orders == [("BTCUSDT", "LONG", _expected_qty(t), False)]
    assert t.exchange.stops["BTCUSDT"] == (75.0, 0)
    assert t.journal.entries[0][:2] == ("BTCUSDT", "LONG")


def test_trades_once_a_day_even_across_a_restart(bot):
    t = bot()
    t.tick()
    t.market.closes = _closes(step=-0.01)  # would flip, but not until tomorrow
    t.tick()
    again = bot(exchange=t.exchange)
    again.market.closes = t.market.closes
    again.tick()
    assert len(t.exchange.orders) == 1


def test_flips_on_the_next_day(bot):
    t = bot()
    t.tick()
    bot.clock.now += DAY
    t.market.closes = _closes(step=-0.01)
    t.tick()
    closed, opened = t.exchange.orders[1:]
    assert closed == ("BTCUSDT", "SHORT", t.exchange.orders[0][2], True)
    assert opened[1] == "SHORT" and opened[3] is False
    assert t.exchange.positions["BTCUSDT"]["direction"] == "SHORT"
    assert t.journal.exits[0][1] == "TREND_FLIP"
    assert t.exchange.stops["BTCUSDT"] == (125.0, 0)


def test_takes_over_the_old_strategys_position(bot):
    exchange = _Exchange()
    exchange.open("BTCUSDT", "SHORT", 3.0, 100.0, stop=102.0, tp=95.0)
    t = bot(exchange=exchange)
    t.tick()
    assert exchange.orders[0] == ("BTCUSDT", "LONG", 3.0, True)
    assert exchange.positions["BTCUSDT"]["direction"] == "LONG"
    assert exchange.stops["BTCUSDT"] == (75.0, 0)  # tight stop and take-profit replaced


def test_a_position_already_about_the_right_size_is_only_re_protected(bot):
    exchange = _Exchange()
    t = bot(exchange=exchange)
    exchange.open("BTCUSDT", "LONG", _expected_qty(t) * 1.1, 100.0, stop=98.0, tp=105.0)
    t.tick()
    assert exchange.orders == []
    assert exchange.stops["BTCUSDT"] == (75.0, 0)


def test_an_oversized_position_is_reduced(bot):
    exchange = _Exchange()
    t = bot(exchange=exchange)
    exchange.open("BTCUSDT", "LONG", _expected_qty(t) * 3, 100.0)
    t.tick()
    symbol, direction, qty, reduce_only = exchange.orders[0]
    assert (direction, reduce_only) == ("SHORT", True)
    assert exchange.positions["BTCUSDT"]["qty"] == pytest.approx(_expected_qty(t), abs=0.002)
    assert t.journal.exits[0][1:] == ("TREND_RESIZE", qty, True)


def test_a_failed_order_is_retried(bot):
    t = bot()
    t.exchange.fail_orders = 1
    t.tick()
    assert t.exchange.orders == []
    t.tick()
    assert len(t.exchange.orders) == 1


def test_no_decision_on_stale_candles(bot):
    t = bot()
    t.market.stale = True
    t.tick()
    assert t.exchange.orders == []
    t.market.stale = False
    t.tick()
    assert len(t.exchange.orders) == 1


def test_a_stop_out_is_logged_and_not_reentered_that_day(bot):
    t = bot()
    t.tick()
    t.exchange.positions.clear()
    t.tick()
    assert len(t.exchange.orders) == 1
    assert t.journal.exits[0][1] == "EXCHANGE_CLOSED"
    bot.clock.now += DAY
    t.tick()
    assert len(t.exchange.orders) == 2


def test_daily_loss_limit_closes_everything_until_tomorrow(bot, tmp_path):
    t = bot()
    t.tick()
    t.exchange.balance = 29_000.0  # -3.3%
    t.tick()
    t.tick()
    assert t.exchange.positions == {}
    assert len(t.exchange.orders) == 2 and t.journal.exits[0][1] == "DAILY_LOSS"
    assert json.loads((tmp_path / "state.json").read_text())["halted"] is True
    bot.clock.now += DAY
    t.tick()
    assert len(t.exchange.positions) == 1
