import json

from atomic_trader.journal import TradeJournal, update_excursion


def test_excursion_tracks_best_and_worst_for_short():
    pos = {"direction": "SHORT", "entry_price": 100.0}
    for price in (101.0, 97.0, 99.0):
        update_excursion(pos, price)
    assert round(pos["mae_pct"], 4) == -0.01   # price went against the short by 1%
    assert round(pos["mfe_pct"], 4) == 0.03    # best: 3% in favour
    assert pos["last_price"] == 99.0


def test_entry_and_exit_rows(tmp_path):
    j = TradeJournal(tmp_path / "t.jsonl")
    pos = {"direction": "LONG", "size": 0.5, "entry_price": 100.0, "stop_loss": 98.0,
           "take_profit": 105.0, "order_id": "o1", "trade_id": "BTCUSDT-1", "opened_at": 0}
    j.entry("BTCUSDT-1", "BTCUSDT", pos, {"regime": "RISK_ON", "obi": 0.3})
    update_excursion(pos, 104.0)
    j.exit("BTCUSDT", pos, qty=0.5, pnl=2.0, reason="TAKE PROFIT", exit_price=104.0, partial=False)
    rows = [json.loads(line) for line in (tmp_path / "t.jsonl").read_text().splitlines()]
    assert [r["event"] for r in rows] == ["entry", "exit"]
    assert rows[0]["regime"] == "RISK_ON" and rows[0]["stop_loss"] == 98.0
    assert rows[1]["trade_id"] == "BTCUSDT-1" and rows[1]["mfe_pct"] == 0.04 and rows[1]["remaining_qty"] == 0


def test_journal_write_failure_does_not_raise(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    TradeJournal(blocker / "sub" / "t.jsonl").record("entry")  # parent is a file: must not raise
