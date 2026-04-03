"""
Tests for cache layer in analyst.py — Sprint 3 Option A.

Covers:
  1. _is_price_cache_valid()     — TTL logic
  2. _load_price_history()       — RAM cache hit / miss / expired
  3. _get_cached_signals_from_db() — DB stale-check (hit / partial / miss)
  4. compute_signals()           — skips computation on DB cache hit,
                                   sets from_cache=False on fresh compute
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from datetime import date, datetime, timezone, timedelta
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

import modules.analyst as analyst
from modules.analyst import (
    _is_price_cache_valid,
    _load_price_history,
    _get_cached_signals_from_db,
    compute_signals,
    PRICE_CACHE_TTL_SECONDS,
)


# ── Fixtures ─────────────────────────────────────────────────────────────────

def _make_price_df(n: int = 50) -> pd.DataFrame:
    """Return a minimal price DataFrame with `n` rows."""
    return pd.DataFrame({
        "time": pd.date_range("2024-01-01", periods=n, freq="D"),
        "close": [float(100 + i) for i in range(n)],
    })


def _make_signal_row(indicator: str, value: float, label: str) -> MagicMock:
    """Return a mock DB row that behaves like a dict."""
    row = MagicMock()
    row.__getitem__ = lambda self, k: {
        "indicator": indicator,
        "value": value,
        "signal_label": label,
    }[k]
    row.keys = lambda: ["indicator", "value", "signal_label"]
    # Support dict(row) via psycopg2 RealDictRow-style
    row._asdict = lambda: {"indicator": indicator, "value": value, "signal_label": label}
    return row


def _make_db_signal_dict(indicator: str, value: float, label: str) -> dict:
    return {"indicator": indicator, "value": value, "signal_label": label}


# ── 1. _is_price_cache_valid() ────────────────────────────────────────────────

class TestIsPriceCacheValid:

    def setup_method(self):
        """Clear RAM cache before each test."""
        analyst._price_cache.clear()

    def test_returns_false_when_cache_empty(self):
        assert _is_price_cache_valid("VCB") is False

    def test_returns_true_when_cache_fresh(self):
        analyst._price_cache["VCB"] = {
            "df": _make_price_df(),
            "cached_at": datetime.now(tz=timezone.utc),
        }
        assert _is_price_cache_valid("VCB") is True

    def test_returns_false_when_cache_expired(self):
        expired_time = datetime.now(tz=timezone.utc) - timedelta(seconds=PRICE_CACHE_TTL_SECONDS + 1)
        analyst._price_cache["VCB"] = {
            "df": _make_price_df(),
            "cached_at": expired_time,
        }
        assert _is_price_cache_valid("VCB") is False

    def test_returns_true_at_exactly_ttl_boundary(self):
        """Cache is still valid if age == TTL - 1 second."""
        just_within = datetime.now(tz=timezone.utc) - timedelta(seconds=PRICE_CACHE_TTL_SECONDS - 1)
        analyst._price_cache["VCB"] = {
            "df": _make_price_df(),
            "cached_at": just_within,
        }
        assert _is_price_cache_valid("VCB") is True

    def test_case_insensitive_key(self):
        """Cache key is always uppercase — lowercase symbol should still hit."""
        analyst._price_cache["FPT"] = {
            "df": _make_price_df(),
            "cached_at": datetime.now(tz=timezone.utc),
        }
        assert _is_price_cache_valid("fpt") is True

    def test_different_symbols_are_independent(self):
        analyst._price_cache["VCB"] = {
            "df": _make_price_df(),
            "cached_at": datetime.now(tz=timezone.utc),
        }
        assert _is_price_cache_valid("FPT") is False


# ── 2. _load_price_history() — RAM cache ─────────────────────────────────────

class TestLoadPriceHistoryCache:

    def setup_method(self):
        analyst._price_cache.clear()

    def test_cache_miss_calls_db(self):
        """On first call, DB is queried and result is cached."""
        df = _make_price_df(50)
        mock_rows = [{"time": row["time"], "close": row["close"]} for _, row in df.iterrows()]

        mock_cur = MagicMock()
        mock_cur.fetchall.return_value = [MagicMock(**{"keys.return_value": ["time", "close"], "__getitem__": lambda s, k: r[k]}) for r in mock_rows]
        mock_conn = MagicMock()
        mock_conn.__enter__ = lambda s: s
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cur
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

        with patch("modules.analyst.get_db_connection", return_value=mock_conn):
            result = _load_price_history("VCB")

        assert result is not None
        assert "VCB" in analyst._price_cache

    def test_cache_hit_skips_db(self):
        """On second call, DB is NOT queried — returns cached DataFrame."""
        df = _make_price_df(50)
        analyst._price_cache["VCB"] = {
            "df": df,
            "cached_at": datetime.now(tz=timezone.utc),
        }

        with patch("modules.analyst.get_db_connection") as mock_db:
            result = _load_price_history("VCB")
            mock_db.assert_not_called()

        assert result is df

    def test_expired_cache_re_queries_db(self):
        """If cache is expired, DB is queried again and cache is refreshed."""
        old_df = _make_price_df(50)
        expired_time = datetime.now(tz=timezone.utc) - timedelta(seconds=PRICE_CACHE_TTL_SECONDS + 10)
        analyst._price_cache["VCB"] = {"df": old_df, "cached_at": expired_time}

        mock_rows = [
            {"time": pd.Timestamp("2024-03-01"), "close": 99.0},
        ]
        mock_cur = MagicMock()
        # Return 1 row (will result in None from _load_price_history since empty check)
        mock_cur.fetchall.return_value = []
        mock_conn = MagicMock()
        mock_conn.__enter__ = lambda s: s
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cur
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

        with patch("modules.analyst.get_db_connection", return_value=mock_conn):
            result = _load_price_history("VCB")

        # DB was called (cache miss after expiry)
        mock_conn.cursor.assert_called()

    def test_returns_none_when_db_empty(self):
        """Returns None when DB has no rows for symbol."""
        mock_cur = MagicMock()
        mock_cur.fetchall.return_value = []
        mock_conn = MagicMock()
        mock_conn.__enter__ = lambda s: s
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cur
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

        with patch("modules.analyst.get_db_connection", return_value=mock_conn):
            result = _load_price_history("UNKNOWN")

        assert result is None


# ── 3. _get_cached_signals_from_db() ─────────────────────────────────────────

class TestGetCachedSignalsFromDb:

    def _make_mock_conn(self, rows):
        mock_cur = MagicMock()
        mock_cur.fetchall.return_value = rows
        mock_conn = MagicMock()
        mock_conn.__enter__ = lambda s: s
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cur
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        return mock_conn

    def _make_row(self, indicator, value, label):
        r = MagicMock()
        r.__getitem__ = lambda self, k: {"indicator": indicator, "value": value, "signal_label": label}[k]
        return r

    def test_returns_none_when_no_rows(self):
        conn = self._make_mock_conn([])
        with patch("modules.analyst.get_db_connection", return_value=conn):
            result = _get_cached_signals_from_db("VCB", date.today())
        assert result is None

    def test_returns_none_when_only_one_indicator(self):
        """Partial cache (only RSI, no MACD) → must return None."""
        rsi_row = self._make_row("RSI", 65.0, "NEUTRAL")
        conn = self._make_mock_conn([rsi_row])
        with patch("modules.analyst.get_db_connection", return_value=conn):
            result = _get_cached_signals_from_db("VCB", date.today())
        assert result is None

    def test_returns_dict_when_both_indicators_exist(self):
        """Full cache hit → returns dict with from_cache=True."""
        rsi_row = self._make_row("RSI", 72.5, "OVERBOUGHT")
        macd_row = self._make_row("MACD", 0.0012, "BULLISH_CROSS")
        conn = self._make_mock_conn([rsi_row, macd_row])
        with patch("modules.analyst.get_db_connection", return_value=conn):
            result = _get_cached_signals_from_db("VCB", date.today())
        assert result is not None
        assert result["from_cache"] is True
        assert result["symbol"] == "VCB"
        assert result["rsi_label"] == "OVERBOUGHT"
        assert result["macd_label"] == "BULLISH_CROSS"

    def test_returns_none_on_db_error(self):
        """DB exception → returns None gracefully (does not raise)."""
        with patch("modules.analyst.get_db_connection", side_effect=Exception("DB down")):
            result = _get_cached_signals_from_db("VCB", date.today())
        assert result is None


# ── 4. compute_signals() — cache integration ──────────────────────────────────

class TestComputeSignalsCache:

    def setup_method(self):
        analyst._price_cache.clear()

    def test_returns_from_cache_true_when_db_hit(self):
        """If DB already has today's signals, compute_signals skips computation."""
        cached_result = {
            "symbol": "VCB",
            "signal_date": date.today().isoformat(),
            "rsi_value": 65.0,
            "rsi_label": "NEUTRAL",
            "macd_value": 0.001,
            "macd_label": "NEUTRAL",
            "summary": "RSI=65.0(NEUTRAL) MACD=0.0010(NEUTRAL)",
            "rows_used": None,
            "from_cache": True,
        }
        with patch("modules.analyst._get_cached_signals_from_db", return_value=cached_result):
            with patch("modules.analyst._load_price_history") as mock_load:
                result = compute_signals("VCB")
                mock_load.assert_not_called()

        assert result["from_cache"] is True
        assert result["rsi_value"] == 65.0

    def test_from_cache_false_on_fresh_compute(self):
        """If DB has no signals, computation runs and from_cache=False."""
        df = _make_price_df(50)

        with patch("modules.analyst._get_cached_signals_from_db", return_value=None):
            with patch("modules.analyst._load_price_history", return_value=df):
                with patch("modules.analyst._upsert_signal"):
                    result = compute_signals("VCB")

        assert result.get("from_cache") is False
        assert "rsi_value" in result
        assert "macd_value" in result

    def test_db_not_queried_for_price_when_ram_cache_hit(self):
        """compute_signals does not hit DB for price if RAM cache is warm."""
        df = _make_price_df(50)
        analyst._price_cache["VCB"] = {
            "df": df,
            "cached_at": datetime.now(tz=timezone.utc),
        }

        with patch("modules.analyst._get_cached_signals_from_db", return_value=None):
            with patch("modules.analyst.get_db_connection") as mock_db:
                with patch("modules.analyst._upsert_signal"):
                    # DB only called by _upsert_signal (which we patched)
                    compute_signals("VCB")
                    # get_db_connection should NOT have been called for price fetch
                    mock_db.assert_not_called()

    def test_insufficient_data_still_returns_error(self):
        """Cache miss + not enough price data → returns error dict (no crash)."""
        small_df = _make_price_df(10)   # below MIN_ROWS_REQUIRED

        with patch("modules.analyst._get_cached_signals_from_db", return_value=None):
            with patch("modules.analyst._load_price_history", return_value=small_df):
                result = compute_signals("VCB")

        assert "error" in result
        assert "from_cache" not in result
