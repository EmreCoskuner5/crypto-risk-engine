import time
from datetime import datetime, timezone
from colorama import Fore, Style

# After a position on a symbol closes, no new entry on that symbol for this long.
# The backtest can re-enter at the earliest on the next 1h bar; without this,
# live re-entered 11 seconds after a stop-out.
REENTRY_COOLDOWN_SEC = 3600


class RiskManager:
    def __init__(self, initial_capital=10000.0):
        self.capital = initial_capital
        self.daily_start_capital = initial_capital
        self.daily_realized_pnl = 0.0  # Track realized PnL for daily loss limit
        self.last_reset_date = datetime.now(timezone.utc).date()
        self.positions = {} # symbol -> {size, entry_price, adds, pnl}
        self.consecutive_losses = 0
        self.halt_until = 0 # timestamp
        self.last_exit_at = {}  # symbol -> time its last position fully closed
        self.regime = "RISK_ON" # RISK_ON, RISK_OFF, MIXED

    def get_mark_to_market_capital(self):
        floating_pnl = sum(p.get('pnl', 0) for p in self.positions.values())
        return self.capital + floating_pnl

    def _maybe_reset_daily(self, current_date=None, silent=False):
        """Reset daily baseline at UTC midnight."""
        today = current_date or datetime.now(timezone.utc).date()
        if today > self.last_reset_date:
            mtm_capital = self.get_mark_to_market_capital()
            if not silent:
                print(f"{Fore.CYAN}[RISK MANAGER] New day ({today}) detected. Resetting daily baseline to ${mtm_capital:.2f} (prev: ${self.daily_start_capital:.2f}).{Style.RESET_ALL}")
            self.daily_start_capital = mtm_capital
            self.daily_realized_pnl = 0.0
            self.last_reset_date = today

    def check_daily_loss(self, current_date=None, silent=False):
        """3% daily loss = HALT all trading - based on MARK-TO-MARKET (Realized + Floating PnL)"""
        self._maybe_reset_daily(current_date=current_date, silent=silent)
        mtm_capital = self.get_mark_to_market_capital()
        loss_pct = (self.daily_start_capital - mtm_capital) / self.daily_start_capital
        if loss_pct >= 0.03:
            if not silent:
                floating_pnl = sum(p.get('pnl', 0) for p in self.positions.values())
                print(f"{Fore.RED}[RISK MANAGER] HALT! Daily 3% loss limit reached (MTM PnL: ${floating_pnl:.2f} | Realized: ${self.daily_realized_pnl:.2f}).{Style.RESET_ALL}")
            return True
        return False

    def update_capital_after_trade(self, pnl, current_time=None, silent=False):
        self.capital += pnl
        self.daily_realized_pnl += pnl  # Track realized PnL separately
        if pnl < 0:
            self.consecutive_losses += 1
            if self.consecutive_losses >= 3:
                if not silent:
                    print(f"{Fore.RED}[RISK MANAGER] 3 Consecutive Losses! Pausing for 1 hour.{Style.RESET_ALL}")
                now_ts = current_time if current_time is not None else time.time()
                self.halt_until = now_ts + 3600
                # DON'T reset - keep the count to track pause state
        else:
            self.consecutive_losses = 0

    def record_exit(self, symbol, current_time=None):
        """Start the re-entry cooldown for a symbol whose position just fully closed."""
        self.last_exit_at[symbol] = current_time if current_time is not None else time.time()

    def can_open_position(self, symbol, expected_rr, direction="LONG", current_time=None, current_date=None, silent=False):
        """Check all risk rules before opening a trade"""
        now_ts = current_time if current_time is not None else time.time()
        if now_ts < self.halt_until:
            return False, "Paused due to consecutive losses"

        last_exit = self.last_exit_at.get(symbol)
        if last_exit is not None and now_ts - last_exit < REENTRY_COOLDOWN_SEC:
            left = (REENTRY_COOLDOWN_SEC - (now_ts - last_exit)) / 60
            return False, f"{symbol} closed recently, re-entry cooldown ({left:.0f} min left)"

        if self.check_daily_loss(current_date=current_date, silent=silent):
            return False, "Daily loss limit reached"

        if len(self.positions) >= 5:
            return False, "Max 5 positions reached"

        if expected_rr < 1.95:
            return False, f"R:R ({expected_rr:.2f}) < 1.95 minimum"

        if self.regime == "RISK_OFF" and symbol != "BTCUSDT":
            if direction == "LONG":
                return False, "Regime is RISK_OFF, blocking longs (except BTCUSDT)"

        return True, "Approved"

    def calculate_position_size(self, symbol, current_price, stop_loss_price):
        """
        Size so that hitting the stop loses 1% of equity (less in weaker regimes).

        Live, paper and backtest all use this, so live results stay comparable
        with the backtest.
        """
        risk_amount = self.capital * 0.01

        if self.regime == "MIXED":
            risk_amount *= 0.75  # reduce sizing 25%
        elif self.regime == "RISK_OFF":
            risk_amount *= 0.5   # reduce sizing 50%

        risk_per_share = abs(current_price - stop_loss_price)
        if risk_per_share == 0:
            return 0

        size = risk_amount / risk_per_share
        return size

    def can_pyramid(self, symbol):
        """Pyramiding: Add to winners only (50% size, max 2 adds)"""
        if symbol in self.positions:
            pos = self.positions[symbol]
            if pos.get('pnl', 0) > 0 and pos.get('adds', 0) < 2:
                return True
        return False