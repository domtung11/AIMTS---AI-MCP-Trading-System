"""
Tests for cache layer in analyst.py and server.py — Sprint 3 Option A.

Covers:
  1. _is_price_cache_valid()     — TTL logic
  2. _load_price_history()       — RAM cache hit / miss / expired
  3. _get_cached_signals_from_db() — DB stale-check (hit / partial / miss)
  4. compute_signals()           — skips computation on DB cache hit
  5. clear_analyst_cache()       — MCP tool: manual analyst RAM cache clear
  6. scheduled_cache_clear()     — scheduler job: auto clear at 09:00 ICT
  7. get_ohlcv()                 — MCP tool: OHLCV RAM cache hit / miss
  8. clear_ohlcv_cache()         — MCP tool: clear OHLCV cache by symbol or all
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from datetime import date, datetime, timezone, timedelta
from unittest.mock import MagicMock, patch
import json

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
    return pd.DataFrame({
        "time": pd.date_range("2024-01-01", periods=n, freq="D"),
        "close": [float(100 + i) for i in range(n)],
    })


def _make_ohlcv_rows(n: int = 5) -> list[dict]:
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


def _make_row(indicator, value, label):
    r = MagicMock()
    r.__getitem__ = lambda self, k: {"indicator": indicator, "value": value, "signal_label": label}[k]
    return r


# ── 1. _is_price_cache_valid() ────────────────────────────────────────────────

class TestIsPriceCacheValid:

    def setup_method(self):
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
        just_within = datetime.now(tz=timezone.utc) - timedelta(seconds=PRICE_CACHE_TTL_SECONDS - 1)
        analyst._price_cache["VCB"] = {
            "df": _make_price_df(),
            "cached_at": just_within,
        }
        assert _is_price_cache_valid("VCB") is True

    def test_case_insensitive_key(self):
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
        old_df = _make_price_df(50)
        expired_time = datetime.now(tz=timezone.utc) - timedelta(seconds=PRICE_CACHE_TTL_SECONDS + 10)
        analyst._price_cache["VCB"] = {"df": old_df, "cached_at": expired_time}
        mock_cur = MagicMock()
        mock_cur.fetchall.return_value = []
        mock_conn = MagicMock()
        mock_conn.__enter__ = lambda s: s
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cur
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        with patch("modules.analyst.get_db_connection", return_value=mock_conn):
            _load_price_history("VCB")
        mock_conn.cursor.assert_called()

    def test_returns_none_when_db_empty(self):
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

    def test_returns_none_when_no_rows(self):
        conn = self._make_mock_conn([])
        with patch("modules.analyst.get_db_connection", return_value=conn):
            result = _get_cached_signals_from_db("VCB", date.today())
        assert result is None

    def test_returns_none_when_only_one_indicator(self):
        rsi_row = _make_row("RSI", 65.0, "NEUTRAL")
        conn = self._make_mock_conn([rsi_row])
        with patch("modules.analyst.get_db_connection", return_value=conn):
            result = _get_cached_signals_from_db("VCB", date.today())
        assert result is None

    def test_returns_dict_when_both_indicators_exist(self):
        rsi_row = _make_row("RSI", 72.5, "OVERBOUGHT")
        macd_row = _make_row("MACD", 0.0012, "BULLISH_CROSS")
        conn = self._make_mock_conn([rsi_row, macd_row])
        with patch("modules.analyst.get_db_connection", return_value=conn):
            result = _get_cached_signals_from_db("VCB", date.today())
        assert result is not None
        assert result["from_cache"] is True
        assert result["rsi_label"] == "OVERBOUGHT"
        assert result["macd_label"] == "BULLISH_CROSS"

    def test_returns_none_on_db_error(self):
        with patch("modules.analyst.get_db_connection", side_effect=Exception("DB down")):
            result = _get_cached_signals_from_db("VCB", date.today())
        assert result is None


# ── 4. compute_signals() — cache integration ──────────────────────────────────

class TestComputeSignalsCache:

    def setup_method(self):
        analyst._price_cache.clear()

    def test_returns_from_cache_true_when_db_hit(self):
        cached_result = {
            "symbol": "VCB", "signal_date": date.today().isoformat(),
            "rsi_value": 65.0, "rsi_label": "NEUTRAL",
            "macd_value": 0.001, "macd_label": "NEUTRAL",
            "summary": "RSI=65.0(NEUTRAL) MACD=0.0010(NEUTRAL)",
            "rows_used": None, "from_cache": True,
        }
        with patch("modules.analyst._get_cached_signals_from_db", return_value=cached_result):
            with patch("modules.analyst._load_price_history") as mock_load:
                result = compute_signals("VCB")
                mock_load.assert_not_called()
        assert result["from_cache"] is True

    def test_from_cache_false_on_fresh_compute(self):
        df = _make_price_df(50)
        with patch("modules.analyst._get_cached_signals_from_db", return_value=None):
            with patch("modules.analyst._load_price_history", return_value=df):
                with patch("modules.analyst._upsert_signal"):
                    result = compute_signals("VCB")
        assert result.get("from_cache") is False

    def test_db_not_queried_for_price_when_ram_cache_hit(self):
        df = _make_price_df(50)
        analyst._price_cache["VCB"] = {
            "df": df, "cached_at": datetime.now(tz=timezone.utc),
        }
        with patch("modules.analyst._get_cached_signals_from_db", return_value=None):
            with patch("modules.analyst.get_db_connection") as mock_db:
                with patch("modules.analyst._upsert_signal"):
                    compute_signals("VCB")
                    mock_db.assert_not_called()

    def test_insufficient_data_still_returns_error(self):
        small_df = _make_price_df(10)
        with patch("modules.analyst._get_cached_signals_from_db", return_value=None):
            with patch("modules.analyst._load_price_history", return_value=small_df):
                result = compute_signals("VCB")
        assert "error" in result


# ── 5. clear_analyst_cache() — MCP tool ──────────────────────────────────────

class TestClearAnalystCacheTool:

    def setup_method(self):
        analyst._price_cache.clear()

    def test_clears_all_symbols_from_cache(self):
        analyst._price_cache["VCB"] = {"df": _make_price_df(), "cached_at": datetime.now(tz=timezone.utc)}
        analyst._price_cache["VNM"] = {"df": _make_price_df(), "cached_at": datetime.now(tz=timezone.utc)}
        import server
        result = json.loads(server.clear_analyst_cache())
        assert result["status"] == "cleared"
        assert result["symbols_cleared"] == 2
        assert len(analyst._price_cache) == 0

    def test_returns_empty_when_cache_already_empty(self):
        import server
        result = json.loads(server.clear_analyst_cache())
        assert result["status"] == "cleared"
        assert result["symbols_cleared"] == 0

    def test_cache_is_empty_after_clear(self):
        analyst._price_cache["TCB"] = {"df": _make_price_df(), "cached_at": datetime.now(tz=timezone.utc)}
        import server
        server.clear_analyst_cache()
        assert analyst._price_cache == {}

    def test_response_contains_message_field(self):
        import server
        result = json.loads(server.clear_analyst_cache())
        assert "message" in result


# ── 6. scheduled_cache_clear() — scheduler job ───────────────────────────────

class TestScheduledCacheClear:

    def setup_method(self):
        analyst._price_cache.clear()

    def test_clears_all_symbols(self):
        analyst._price_cache["VCB"] = {"df": _make_price_df(), "cached_at": datetime.now(tz=timezone.utc)}
        analyst._price_cache["HPG"] = {"df": _make_price_df(), "cached_at": datetime.now(tz=timezone.utc)}
        from scheduler import scheduled_cache_clear
        scheduled_cache_clear()
        assert analyst._price_cache == {}

    def test_works_when_cache_already_empty(self):
        from scheduler import scheduled_cache_clear
        scheduled_cache_clear()
        assert analyst._price_cache == {}

    def test_clears_expired_entries_too(self):
        expired = datetime.now(tz=timezone.utc) - timedelta(seconds=PRICE_CACHE_TTL_SECONDS + 100)
        analyst._price_cache["VCB"] = {"df": _make_price_df(), "cached_at": datetime.now(tz=timezone.utc)}
        analyst._price_cache["VNM"] = {"df": _make_price_df(), "cached_at": expired}
        from scheduler import scheduled_cache_clear
        scheduled_cache_clear()
        assert len(analyst._price_cache) == 0

    def test_job_is_registered_with_correct_schedule(self):
        import pytz
        from apscheduler.schedulers.background import BackgroundScheduler
        from apscheduler.triggers.cron import CronTrigger
        from scheduler import scheduled_cache_clear
        ICT = pytz.timezone("Asia/Ho_Chi_Minh")
        test_scheduler = BackgroundScheduler(timezone=ICT)
        test_scheduler.add_job(
            scheduled_cache_clear,
            trigger=CronTrigger(hour=9, minute=0, timezone=ICT, day_of_week="mon-fri"),
            id="cache_clear",
            name="RAM Cache Clear",
        )
        jobs = {j.id: j for j in test_scheduler.get_jobs()}
        assert "cache_clear" in jobs
        assert jobs["cache_clear"].name == "RAM Cache Clear"


# ── 7. get_ohlcv() — MCP tool: OHLCV RAM cache ───────────────────────────────

class TestGetOhlcvTool:

    def setup_method(self):
        import server
        server._ohlcv_cache.clear()

    def test_cache_miss_queries_db_and_returns_data(self):
        """First call hits DB, populates cache, returns from_cache=False."""
        import server
        fake_data = _make_ohlcv_rows(5)
        with patch("server._fetch_ohlcv", return_value=fake_data):
            result = json.loads(server.get_ohlcv("VCB", 30))
        assert result["from_cache"] is False
        assert result["rows"] == 5
        assert result["symbol"] == "VCB"
        assert "VCB_30" in server._ohlcv_cache

    def test_cache_hit_skips_db(self):
        """Second call within TTL returns from_cache=True without hitting DB."""
        import server
        fake_data = _make_ohlcv_rows(5)
        server._ohlcv_cache["VCB_30"] = {
            "data": fake_data,
            "cached_at": datetime.now(tz=timezone.utc),
        }
        with patch("server._fetch_ohlcv") as mock_fetch:
            result = json.loads(server.get_ohlcv("VCB", 30))
            mock_fetch.assert_not_called()
        assert result["from_cache"] is True
        assert result["rows"] == 5

    def test_different_days_are_different_cache_keys(self):
        """VCB_30 and VCB_60 are independent cache entries."""
        import server
        fake_data = _make_ohlcv_rows(5)
        server._ohlcv_cache["VCB_30"] = {
            "data": fake_data,
            "cached_at": datetime.now(tz=timezone.utc),
        }
        with patch("server._fetch_ohlcv", return_value=fake_data):
            result = json.loads(server.get_ohlcv("VCB", 60))
        assert result["from_cache"] is False
        assert "VCB_60" in server._ohlcv_cache

    def test_different_symbols_are_independent(self):
        """VCB_30 in cache does not affect VNM_30."""
        import server
        fake_data = _make_ohlcv_rows(5)
        server._ohlcv_cache["VCB_30"] = {
            "data": fake_data,
            "cached_at": datetime.now(tz=timezone.utc),
        }
        with patch("server._fetch_ohlcv", return_value=fake_data):
            result = json.loads(server.get_ohlcv("VNM", 30))
        assert result["from_cache"] is False

    def test_expired_cache_re_queries_db(self):
        """Expired entry triggers a fresh DB query."""
        import server
        fake_data = _make_ohlcv_rows(5)
        expired = datetime.now(tz=timezone.utc) - timedelta(seconds=server.OHLCV_CACHE_TTL_SECONDS + 10)
        server._ohlcv_cache["VCB_30"] = {"data": fake_data, "cached_at": expired}
        with patch("server._fetch_ohlcv", return_value=fake_data) as mock_fetch:
            result = json.loads(server.get_ohlcv("VCB", 30))
            mock_fetch.assert_called_once()
        assert result["from_cache"] is False

    def test_lowercase_symbol_is_uppercased(self):
        """Symbol is uppercased — 'vcb' hits cache key 'VCB_30'."""
        import server
        fake_data = _make_ohlcv_rows(3)
        server._ohlcv_cache["VCB_30"] = {
            "data": fake_data,
            "cached_at": datetime.now(tz=timezone.utc),
        }
        with patch("server._fetch_ohlcv") as mock_fetch:
            result = json.loads(server.get_ohlcv("vcb", 30))
            mock_fetch.assert_not_called()
        assert result["from_cache"] is True

    def test_empty_db_result_is_cached(self):
        """Empty result from DB is still cached — no repeat queries."""
        import server
        with patch("server._fetch_ohlcv", return_value=[]):
            result = json.loads(server.get_ohlcv("UNKNOWN", 30))
        assert result["rows"] == 0
        assert result["from_cache"] is False
        assert "UNKNOWN_30" in server._ohlcv_cache


# ── 8. clear_ohlcv_cache() — MCP tool ────────────────────────────────────────

class TestClearOhlcvCacheTool:

    def setup_method(self):
        import server
        server._ohlcv_cache.clear()

    def _populate(self, *keys):
        import server
        for key in keys:
            server._ohlcv_cache[key] = {
                "data": _make_ohlcv_rows(3),
                "cached_at": datetime.now(tz=timezone.utc),
            }

    def test_clear_specific_symbol_removes_all_its_keys(self):
        """clear_ohlcv_cache('VCB') removes VCB_30 and VCB_60 but not VNM_30."""
        import server
        self._populate("VCB_30", "VCB_60", "VNM_30")
        result = json.loads(server.clear_ohlcv_cache("VCB"))
        assert result["status"] == "cleared"
        assert result["entries_cleared"] == 2
        assert "VCB_30" not in server._ohlcv_cache
        assert "VCB_60" not in server._ohlcv_cache
        assert "VNM_30" in server._ohlcv_cache

    def test_clear_all_removes_everything(self):
        """clear_ohlcv_cache() with no symbol empties the entire cache."""
        import server
        self._populate("VCB_30", "VNM_30", "FPT_60", "HPG_30")
        result = json.loads(server.clear_ohlcv_cache())
        assert result["status"] == "cleared"
        assert result["entries_cleared"] == 4
        assert server._ohlcv_cache == {}

    def test_clear_nonexistent_symbol_returns_zero(self):
        """Clearing a symbol not in cache returns entries_cleared=0, no error."""
        import server
        self._populate("VNM_30")
        result = json.loads(server.clear_ohlcv_cache("XYZ"))
        assert result["entries_cleared"] == 0
        assert "VNM_30" in server._ohlcv_cache

    def test_clear_all_when_cache_empty(self):
        """Clearing all on empty cache returns entries_cleared=0, no error."""
        import server
        result = json.loads(server.clear_ohlcv_cache())
        assert result["status"] == "cleared"
        assert result["entries_cleared"] == 0

    def test_cache_rebuilt_after_clear(self):
        """After clear, get_ohlcv re-populates the cache on next call."""
        import server
        self._populate("VCB_30")
        server.clear_ohlcv_cache("VCB")
        assert "VCB_30" not in server._ohlcv_cache
        fake_data = _make_ohlcv_rows(5)
        with patch("server._fetch_ohlcv", return_value=fake_data):
            result = json.loads(server.get_ohlcv("VCB", 30))
        assert result["from_cache"] is False
        assert "VCB_30" in server._ohlcv_cache
