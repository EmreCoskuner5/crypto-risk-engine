import hashlib
import hmac
import json
from unittest.mock import patch

import pytest

from atomic_trader.exchange.bybit_client import BybitAPIError, BybitClient


class _FakeResponse:
    def __init__(self, body):
        self._body = json.dumps(body).encode()

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _client():
    return BybitClient(api_key="key", api_secret="secret", base_url="https://example.test")


def test_signature_matches_bybit_v5_spec():
    c = _client()
    expected = hmac.new(b"secret", b"1700000000000key10000category=linear", hashlib.sha256).hexdigest()
    assert c._sign("1700000000000", "category=linear") == expected


def test_post_sends_signed_json_and_returns_result():
    c = _client()
    captured = {}

    def fake_urlopen(req, timeout, context):
        captured["url"] = req.full_url
        captured["body"] = json.loads(req.data.decode())
        captured["headers"] = dict(req.header_items())
        return _FakeResponse({"retCode": 0, "result": {"orderId": "abc"}})

    with patch("urllib.request.urlopen", fake_urlopen):
        order_id = c.market_order("BTCUSDT", "SHORT", 0.015, reduce_only=True)

    assert order_id == "abc"
    assert captured["url"] == "https://example.test/v5/order/create"
    assert captured["body"] == {
        "category": "linear", "symbol": "BTCUSDT", "side": "Sell", "orderType": "Market",
        "qty": "0.015", "reduceOnly": True, "positionIdx": 0,
    }
    assert captured["headers"]["X-bapi-api-key"] == "key"


def test_non_zero_retcode_raises():
    c = _client()
    with patch("urllib.request.urlopen",
               lambda *a, **k: _FakeResponse({"retCode": 10003, "retMsg": "API key is invalid."})):
        with pytest.raises(BybitAPIError) as exc:
            c.get_usdt_balance()
    assert exc.value.ret_code == 10003


def test_leverage_not_modified_is_ignored():
    c = _client()
    with patch("urllib.request.urlopen",
               lambda *a, **k: _FakeResponse({"retCode": 110043, "retMsg": "leverage not modified"})):
        c.set_leverage("BTCUSDT", 1)  # must not raise


def test_get_positions_normalises_and_skips_empty():
    c = _client()
    body = {"retCode": 0, "result": {"list": [
        {"symbol": "BTCUSDT", "side": "Buy", "size": "0.02", "avgPrice": "60000",
         "unrealisedPnl": "12.5", "leverage": "1", "liqPrice": ""},
        {"symbol": "ETHUSDT", "side": "", "size": "0", "avgPrice": "0", "unrealisedPnl": "0"},
        {"symbol": "SOLUSDT", "side": "Sell", "size": "3.1", "avgPrice": "150",
         "unrealisedPnl": "-2", "leverage": "1", "liqPrice": "300"},
    ]}}
    with patch("urllib.request.urlopen", lambda *a, **k: _FakeResponse(body)):
        positions = c.get_positions()

    assert [p["symbol"] for p in positions] == ["BTCUSDT", "SOLUSDT"]
    assert positions[0]["direction"] == "LONG" and positions[0]["qty"] == 0.02
    assert positions[0]["liq_price"] == 0
    assert positions[1]["direction"] == "SHORT" and positions[1]["unrealized_pnl"] == -2


@pytest.mark.parametrize("symbol,qty,expected", [
    ("BTCUSDT", 0.01567, 0.015),
    ("ETHUSDT", 0.3789, 0.37),
    ("SOLUSDT", 12.37, 12.3),
    ("BTCUSDT", 0.0004, 0.0),   # below minimum
])
def test_round_qty_uses_step_and_minimum(symbol, qty, expected):
    c = _client()
    with patch.object(c, "get", side_effect=RuntimeError("offline")):  # use fallback steps
        assert c.round_qty(symbol, qty) == expected


@pytest.mark.parametrize("url,env", [
    ("https://api-demo.bybit.com", "DEMO"),
    ("https://api-testnet.bybit.com", "TESTNET"),
    ("https://api.bybit.com", "MAINNET - REAL MONEY"),
    ("https://example.test", "CUSTOM"),
])
def test_environment_label(url, env):
    assert BybitClient(api_key="k", api_secret="s", base_url=url).environment == env
