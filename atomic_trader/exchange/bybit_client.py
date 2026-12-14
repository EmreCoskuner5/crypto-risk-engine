"""
Minimal Bybit V5 REST client for USDT linear perpetuals.

Defaults to Bybit Demo Trading (https://api-demo.bybit.com). Override with
BYBIT_BASE_URL in .env, e.g. https://api-testnet.bybit.com for testnet or
https://api.bybit.com for mainnet.

Only the standard library is used for HTTP so the live trader keeps working
without extra dependencies. TLS certificates are verified using certifi's CA
bundle (python.org builds on macOS ship without system certificates).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

try:
    import certifi
    _SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:  # pragma: no cover - certifi ships with requests
    _SSL_CTX = ssl.create_default_context()

DEFAULT_BASE_URL = "https://api-demo.bybit.com"
RECV_WINDOW = "10000"
CATEGORY = "linear"

# Used only if instruments-info cannot be fetched.
FALLBACK_QTY_STEP = {"BTCUSDT": 0.001, "ETHUSDT": 0.01, "SOLUSDT": 0.1}
FALLBACK_MIN_QTY = {"BTCUSDT": 0.001, "ETHUSDT": 0.01, "SOLUSDT": 0.1}

# Bybit retCodes that are not real failures.
RET_LEVERAGE_NOT_MODIFIED = 110043
RET_TPSL_NOT_MODIFIED = 34040


class BybitAPIError(RuntimeError):
    def __init__(self, ret_code: int, ret_msg: str, path: str):
        super().__init__(f"Bybit API Error {ret_code} on {path}: {ret_msg}")
        self.ret_code = ret_code
        self.ret_msg = ret_msg


class BybitClient:
    def __init__(self, api_key: str | None = None, api_secret: str | None = None,
                 base_url: str | None = None, max_retries: int = 3):
        self.api_key = api_key if api_key is not None else os.getenv("BYBIT_API_KEY", "")
        self.api_secret = api_secret if api_secret is not None else os.getenv("BYBIT_API_SECRET", "")
        self.base_url = (base_url or os.getenv("BYBIT_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        self.max_retries = max_retries
        self._instrument_cache: dict[str, dict[str, float]] = {}

    @property
    def has_credentials(self) -> bool:
        return bool(self.api_key and self.api_secret)

    @property
    def environment(self) -> str:
        """Human-readable account type for the configured endpoint."""
        host = self.base_url.lower()
        if "api-demo" in host:
            return "DEMO"
        if "testnet" in host:
            return "TESTNET"
        if "api.bybit.com" in host or "api.bytick.com" in host:
            return "MAINNET - REAL MONEY"
        return "CUSTOM"

    # ── Low-level HTTP ────────────────────────────────────────────────────────

    def _sign(self, timestamp: str, payload: str) -> str:
        param_str = f"{timestamp}{self.api_key}{RECV_WINDOW}{payload}"
        return hmac.new(self.api_secret.encode(), param_str.encode(), hashlib.sha256).hexdigest()

    def _request(self, method: str, path: str, params: dict | None = None, signed: bool = True) -> dict:
        params = params or {}
        backoff = 1.0
        for attempt in range(self.max_retries + 1):
            timestamp = str(int(time.time() * 1000))
            headers: dict[str, str] = {}
            if method == "GET":
                payload = urllib.parse.urlencode(params)
                url = f"{self.base_url}{path}" + (f"?{payload}" if payload else "")
                data = None
            else:
                payload = json.dumps(params)
                url = f"{self.base_url}{path}"
                data = payload.encode()
                headers["Content-Type"] = "application/json"
            if signed:
                headers.update({
                    "X-BAPI-API-KEY": self.api_key,
                    "X-BAPI-SIGN": self._sign(timestamp, payload),
                    "X-BAPI-SIGN-TYPE": "2",
                    "X-BAPI-TIMESTAMP": timestamp,
                    "X-BAPI-RECV-WINDOW": RECV_WINDOW,
                })
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=10, context=_SSL_CTX) as r:
                    body = json.loads(r.read().decode())
            except urllib.error.HTTPError as e:
                if e.code in (408, 429, 500, 502, 503, 504) and attempt < self.max_retries:
                    time.sleep(backoff)
                    backoff *= 2
                    continue
                detail = e.read().decode() if hasattr(e, "read") else str(e)
                raise RuntimeError(f"Bybit HTTP {e.code} on {path}: {detail}") from e
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                if attempt < self.max_retries:
                    time.sleep(backoff)
                    backoff *= 2
                    continue
                raise

            ret_code = body.get("retCode", -1)
            if ret_code == 10006 and attempt < self.max_retries:  # rate limited
                time.sleep(backoff)
                backoff *= 2
                continue
            if ret_code != 0:
                raise BybitAPIError(ret_code, body.get("retMsg", ""), path)
            return body.get("result", {}) or {}
        raise RuntimeError(f"Bybit request to {path} failed after retries")

    def get(self, path: str, params: dict | None = None, signed: bool = True) -> dict:
        return self._request("GET", path, params, signed=signed)

    def post(self, path: str, params: dict | None = None) -> dict:
        return self._request("POST", path, params, signed=True)

    # ── Account ───────────────────────────────────────────────────────────────

    def get_usdt_balance(self) -> float | None:
        result = self.get("/v5/account/wallet-balance", {"accountType": "UNIFIED"})
        for account in result.get("list", []):
            for coin in account.get("coin", []):
                if coin.get("coin") == "USDT":
                    return float(coin.get("walletBalance") or 0)
        return None

    def get_closed_pnl(self, start_ms: int, end_ms: int, symbol: str | None = None) -> list[dict[str, Any]]:
        """Realised PnL records (net of trading fees) between two timestamps.

        Bybit limits each query to a 7-day window and 100 rows per page, so this
        walks the range in 7-day slices and follows the pagination cursor.
        """
        week = 7 * 24 * 3600 * 1000
        rows: list[dict[str, Any]] = []
        lo = start_ms
        while lo < end_ms:
            hi = min(lo + week - 1, end_ms)
            cursor = ""
            while True:
                params: dict[str, Any] = {"category": "linear", "startTime": lo, "endTime": hi, "limit": 100}
                if symbol:
                    params["symbol"] = symbol
                if cursor:
                    params["cursor"] = cursor
                result = self.get("/v5/position/closed-pnl", params)
                for r in result.get("list", []):
                    rows.append({
                        "symbol": r.get("symbol"),
                        "side": r.get("side"),  # side of the CLOSING order
                        "qty": float(r.get("closedSize") or 0),
                        "entry_price": float(r.get("avgEntryPrice") or 0),
                        "exit_price": float(r.get("avgExitPrice") or 0),
                        "closed_pnl": float(r.get("closedPnl") or 0),
                        "open_fee": float(r.get("openFee") or 0),
                        "close_fee": float(r.get("closeFee") or 0),
                        "order_id": r.get("orderId"),
                        "created_ms": int(r.get("createdTime") or 0),
                        "updated_ms": int(r.get("updatedTime") or 0),
                    })
                cursor = result.get("nextPageCursor") or ""
                if not cursor:
                    break
            lo = hi + 1
        rows.sort(key=lambda r: r["updated_ms"])
        return rows

    def get_positions(self, symbol: str | None = None) -> list[dict[str, Any]]:
        """Open linear positions, normalised to a common shape."""
        params = {"category": CATEGORY}
        if symbol:
            params["symbol"] = symbol
        else:
            params["settleCoin"] = "USDT"
        result = self.get("/v5/position/list", params)
        positions = []
        for p in result.get("list", []):
            qty = float(p.get("size") or 0)
            if qty == 0:
                continue
            positions.append({
                "symbol": p["symbol"],
                "qty": qty,
                "direction": "LONG" if p.get("side") == "Buy" else "SHORT",
                "entry_price": float(p.get("avgPrice") or 0),
                "unrealized_pnl": float(p.get("unrealisedPnl") or 0),
                "leverage": float(p.get("leverage") or 1),
                "liq_price": float(p.get("liqPrice") or 0),
                # SL/TP attached to the position on Bybit; 0 when there is none.
                "stop_loss": float(p.get("stopLoss") or 0),
                "take_profit": float(p.get("takeProfit") or 0),
            })
        return positions

    # ── Instruments / quantity rounding ───────────────────────────────────────

    def _instrument(self, symbol: str) -> dict[str, float]:
        if symbol not in self._instrument_cache:
            try:
                result = self.get("/v5/market/instruments-info",
                                  {"category": CATEGORY, "symbol": symbol}, signed=False)
                lot = result["list"][0]["lotSizeFilter"]
                self._instrument_cache[symbol] = {
                    "qty_step": float(lot["qtyStep"]),
                    "min_qty": float(lot["minOrderQty"]),
                }
            except Exception:
                self._instrument_cache[symbol] = {
                    "qty_step": FALLBACK_QTY_STEP.get(symbol, 0.001),
                    "min_qty": FALLBACK_MIN_QTY.get(symbol, 0.001),
                }
        return self._instrument_cache[symbol]

    def round_qty(self, symbol: str, qty: float) -> float:
        """Round DOWN to the symbol's qty step; returns 0 if below the minimum."""
        info = self._instrument(symbol)
        step = info["qty_step"]
        decimals = max(0, -int(math.floor(math.log10(step)))) if step < 1 else 0
        rounded = round(math.floor(qty / step + 1e-9) * step, decimals)
        return rounded if rounded >= info["min_qty"] else 0.0

    @staticmethod
    def fmt_qty(qty: float) -> str:
        return f"{qty:.8f}".rstrip("0").rstrip(".")

    # ── Trading ───────────────────────────────────────────────────────────────

    def set_leverage(self, symbol: str, leverage: int = 1) -> None:
        try:
            self.post("/v5/position/set-leverage", {
                "category": CATEGORY, "symbol": symbol,
                "buyLeverage": str(leverage), "sellLeverage": str(leverage),
            })
        except BybitAPIError as e:
            if e.ret_code != RET_LEVERAGE_NOT_MODIFIED:
                raise

    def market_order(self, symbol: str, direction: str, qty: float, reduce_only: bool = False) -> str:
        """Place a market order. `direction` is the side to trade: LONG=Buy, SHORT=Sell."""
        result = self.post("/v5/order/create", {
            "category": CATEGORY,
            "symbol": symbol,
            "side": "Buy" if direction == "LONG" else "Sell",
            "orderType": "Market",
            "qty": self.fmt_qty(qty),
            "reduceOnly": reduce_only,
            "positionIdx": 0,  # one-way mode
        })
        return result.get("orderId", "?")

    def set_trading_stop(self, symbol: str, stop_loss: float | None = None,
                         take_profit: float | None = None) -> None:
        """Attach exchange-side SL/TP to the whole position (backstop for software SL/TP).

        take_profit=0 removes a take-profit that is already set."""
        params: dict[str, Any] = {"category": CATEGORY, "symbol": symbol,
                                  "tpslMode": "Full", "positionIdx": 0}
        if stop_loss:
            params["stopLoss"] = f"{stop_loss:.2f}"
        if take_profit is not None:
            params["takeProfit"] = f"{take_profit:.2f}"
        try:
            self.post("/v5/position/trading-stop", params)
        except BybitAPIError as e:
            if e.ret_code != RET_TPSL_NOT_MODIFIED:
                raise
