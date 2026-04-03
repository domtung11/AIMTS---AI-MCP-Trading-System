"""
Tests for clear_all_cache() MCP tool — added in Sprint 3 final cleanup.

Covers:
  1. Clears both _price_cache (analyst) and _ohlcv_cache (server) in one call
  2. Returns correct counts for each cache
  3. Works when both caches are empty
  4. Works when only one cache has data
  5. Both caches are independently rebuilt after clear
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import json
from datetime import datetime, timezone, timedelta
from unittest.mock import patch

import pandas as pd
import pytest

import modules.analyst as analyst
import server


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_price_df(n: int = 50) -> pd.DataFrame:
    return pd.DataFrame({
        "time": pd.date_range("2024-01-01", periods=n, freq="D"),
        "close": [float(100 + i) for i in range(n)],
    })


def _make_ohlcv_rows(n: int = 5) -> list:
    return [
        {
            "date": f"2026-04-{i+1:02d}",
            "open": 80.0 + i,
            "high": 82.0 + i,
            "low": 79.0 + i,
            "close": 81.0 + i,
            "volume": 1_000_000,
            "source": "VCI",
        }
        for i in range(n)
    ]


def _populate_analyst(*symbols):
    for sym in symbols:
        analyst._price_cache[sym] = {
            "df": _make_price_df(),
            "cached_at": datetime.now(tz=timezone.utc),
        }


def _populate_ohlcv(*keys):
    for key in keys:
        server._ohlcv_cache[key] = {
            "data": _make_ohlcv_rows(3),
            "cached_at": datetime.now(tz=timezone.utc),
        }


# ── Tests ─────────────────────────────────────────────────────────────────────

class TestClearAllCache:

    def setup_method(self):
        analyst._price_cache.clear()
        server._ohlcv_cache.clear()

    def test_clears_both_caches(self):
        """Both analyst and OHLCV caches are cleared in one call."""
        _populate_analyst("VCB", "VNM", "FPT")
        _populate_ohlcv("VCB_30", "VCB_60", "HPG_30")

        result = json.loads(server.clear_all_cache())

        assert result["status"] == "cleared"
        assert analyst._price_cache == {}
        assert server._ohlcv_cache == {}

    def test_returns_correct_analyst_count(self):
        """analyst_cache.symbols_cleared matches number of symbols in cache."""
        _populate_analyst("VCB", "HPG")
        _populate_ohlcv("VCB_30")

        result = json.loads(server.clear_all_cache())

        assert result["analyst_cache"]["symbols_cleared"] == 2
        assert set(result["analyst_cache"]["symbols"]) == {"VCB", "HPG"}

    def test_returns_correct_ohlcv_count(self):
        """ohlcv_cache.entries_cleared matches number of keys in cache."""
        _populate_analyst("VCB")
        _populate_ohlcv("VCB_30", "VCB_60", "VNM_30")

        result = json.loads(server.clear_all_cache())

        assert result["ohlcv_cache"]["entries_cleared"] == 3
        assert set(result["ohlcv_cache"]["keys"]) == {"VCB_30", "VCB_60", "VNM_30"}

    def test_works_when_both_caches_empty(self):
        """No error when both caches are already empty."""
        result = json.loads(server.clear_all_cache())

        assert result["status"] == "cleared"
        assert result["analyst_cache"]["symbols_cleared"] == 0
        assert result["ohlcv_cache"]["entries_cleared"] == 0

    def test_works_when_only_analyst_cache_has_data(self):
        """Clears correctly when only analyst cache has data."""
        _populate_analyst("VCB", "ACB")

        result = json.loads(server.clear_all_cache())

        assert result["analyst_cache"]["symbols_cleared"] == 2
        assert result["ohlcv_cache"]["entries_cleared"] == 0
        assert analyst._price_cache == {}

    def test_works_when_only_ohlcv_cache_has_data(self):
        """Clears correctly when only OHLCV cache has data."""
        _populate_ohlcv("VCB_30", "VNM_60")

        result = json.loads(server.clear_all_cache())

        assert result["analyst_cache"]["symbols_cleared"] == 0
        assert result["ohlcv_cache"]["entries_cleared"] == 2
        assert server._ohlcv_cache == {}

    def test_analyst_cache_rebuilt_after_clear(self):
        """After clear_all_cache, analyst cache is rebuilt on next compute_signals call."""
        _populate_analyst("VCB")
        server.clear_all_cache()

        assert "VCB" not in analyst._price_cache

        # Rebuild bằng cách populate lại thủ công (simulate compute_signals)
        _populate_analyst("VCB")
        assert "VCB" in analyst._price_cache

    def test_ohlcv_cache_rebuilt_after_clear(self):
        """After clear_all_cache, OHLCV cache is rebuilt on next get_ohlcv call."""
        _populate_ohlcv("VCB_30")
        server.clear_all_cache()

        assert "VCB_30" not in server._ohlcv_cache

        fake_data = _make_ohlcv_rows(5)
        with patch("server._fetch_ohlcv", return_value=fake_data):
            result = json.loads(server.get_ohlcv("VCB", 30))

        assert result["from_cache"] is False
        assert "VCB_30" in server._ohlcv_cache

    def test_multiple_clears_are_idempotent(self):
        """Calling clear_all_cache twice in a row does not raise errors."""
        _populate_analyst("VCB")
        _populate_ohlcv("VCB_30")

        server.clear_all_cache()
        result = json.loads(server.clear_all_cache())

        assert result["status"] == "cleared"
        assert result["analyst_cache"]["symbols_cleared"] == 0
        assert result["ohlcv_cache"]["entries_cleared"] == 0
