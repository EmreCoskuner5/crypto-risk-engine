from atomic_trader.data.aggregator import build_default_aggregator


def _names(agg):
    return [s.name for s in agg._sources]


def test_coinglass_skipped_without_key(monkeypatch):
    monkeypatch.delenv("COINGLASS_API_KEY", raising=False)
    assert "coinglass" not in _names(build_default_aggregator())


def test_coinglass_added_with_key(monkeypatch):
    monkeypatch.setenv("COINGLASS_API_KEY", "x")
    assert "coinglass" in _names(build_default_aggregator())
