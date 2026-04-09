"""
Tests for the force/persist params added to compute_signals().

Covers the 2026-04-08 VCB bug fix:
  1. force=True skips DB stale-check and recomputes
  2. persist=False skips _upsert_signal (no DB pollution)
  3. EOD job passes force=True
  4. analyze_symbol passes persist=False
  5. Default behavior unchanged (backward compatibility)
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from datetime import date, datetime, timezone
from unittest.mock import patch, MagicMock, call
import json

import pandas as pd
import pytest

import modules.analyst as analyst
from modules.analyst import compute_signals


# ── Fixtures ─────────────────────────────────────────────────────────────────

def _make_price_df(n: int = 50) -> pd.DataFrame:
    return pd.DataFrame({
        "time": pd.date_range("2024-01-01", periods=n, freq="D"),
        "close": [100 + i * 0.5 for i in range(n)],
    })


_CACHED_RESULT = {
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


# ── 1. force param ──────────────────────────────────────────────────────────

class TestForceParam:

    def setup_method(self):
        analyst._price_cache.clear()

    def test_force_true_skips_cache_and_recomputes(self):
        """force=True must skip DB stale-check even when cached signals exist."""
        df = _make_price_df(50)
        with patch("modules.analyst._get_cached_signals_from_db", return_value=_CACHED_RESULT) as mock_cache:
            with patch("modules.analyst._load_price_history", return_value=df) as mock_load:
                with patch("modules.analyst._upsert_signal"):
                    result = compute_signals("VCB", force=True)
                    mock_cache.assert_not_called()
                    mock_load.assert_called_once()
        assert result["from_cache"] is False

    def test_force_false_returns_cached(self):
        """Default force=False returns cached DB values without loading price history."""
        with patch("modules.analyst._get_cached_signals_from_db", return_value=_CACHED_RESULT):
            with patch("modules.analyst._load_price_history") as mock_load:
                result = compute_signals("VCB", force=False)
                mock_load.assert_not_called()
        assert result["from_cache"] is True

    def test_force_true_overwrites_stale_values(self):
        """After bad signals cached, force=True produces fresh (different) values."""
        bad_cached = {**_CACHED_RESULT, "rsi_value": 100.0, "rsi_label": "OVERBOUGHT"}
        # Use alternating prices so RSI is not 100 (not all-increasing)
        closes = [100 + (i % 5) * 0.5 - 1.0 for i in range(50)]
        df = pd.DataFrame({
            "time": pd.date_range("2024-01-01", periods=50, freq="D"),
            "close": closes,
        })
        with patch("modules.analyst._get_cached_signals_from_db", return_value=bad_cached):
            with patch("modules.analyst._load_price_history", return_value=df):
                with patch("modules.analyst._upsert_signal"):
                    result = compute_signals("VCB", force=True)
        assert result["rsi_value"] != 100.0
        assert result["from_cache"] is False


# ── 2. persist param ────────────────────────────────────────────────────────

class TestPersistParam:

    def setup_method(self):
        analyst._price_cache.clear()

    def test_persist_true_calls_upsert(self):
        """Default persist=True calls _upsert_signal twice (RSI + MACD)."""
        df = _make_price_df(50)
        with patch("modules.analyst._get_cached_signals_from_db", return_value=None):
            with patch("modules.analyst._load_price_history", return_value=df):
                with patch("modules.analyst._upsert_signal") as mock_upsert:
                    compute_signals("VCB", persist=True)
        assert mock_upsert.call_count == 2

    def test_persist_false_skips_upsert(self):
        """persist=False must NOT call _upsert_signal at all."""
        df = _make_price_df(50)
        with patch("modules.analyst._get_cached_signals_from_db", return_value=None):
            with patch("modules.analyst._load_price_history", return_value=df):
                with patch("modules.analyst._upsert_signal") as mock_upsert:
                    compute_signals("VCB", persist=False)
        mock_upsert.assert_not_called()

    def test_persist_false_still_returns_correct_result(self):
        """persist=False should not affect returned values."""
        df = _make_price_df(50)
        with patch("modules.analyst._get_cached_signals_from_db", return_value=None):
            with patch("modules.analyst._load_price_history", return_value=df):
                with patch("modules.analyst._upsert_signal"):
                    result = compute_signals("VCB", persist=False)
        assert "rsi_value" in result
        assert "macd_value" in result
        assert result["from_cache"] is False
        assert result["symbol"] == "VCB"


# ── 3. force + persist combined ─────────────────────────────────────────────

class TestForcePersistCombined:

    def setup_method(self):
        analyst._price_cache.clear()

    def test_force_true_persist_true_recomputes_and_saves(self):
        """EOD scenario: force=True, persist=True — recompute and save."""
        df = _make_price_df(50)
        with patch("modules.analyst._get_cached_signals_from_db", return_value=_CACHED_RESULT):
            with patch("modules.analyst._load_price_history", return_value=df):
                with patch("modules.analyst._upsert_signal") as mock_upsert:
                    result = compute_signals("VCB", force=True, persist=True)
        assert result["from_cache"] is False
        assert mock_upsert.call_count == 2

    def test_force_false_persist_false_returns_cached(self):
        """If DB cache exists, force=False returns cached — persist is irrelevant."""
        with patch("modules.analyst._get_cached_signals_from_db", return_value=_CACHED_RESULT):
            with patch("modules.analyst._upsert_signal") as mock_upsert:
                result = compute_signals("VCB", force=False, persist=False)
        assert result["from_cache"] is True
        mock_upsert.assert_not_called()


# ── 4. EOD job integration ──────────────────────────────────────────────────

class TestEodJobForce:

    def test_eod_job_passes_force_true(self):
        """run_eod_job() must call compute_signals with force=True."""
        from modules import eod_job

        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cur
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

        with patch("modules.eod_job.get_db_connection", return_value=mock_conn):
            with patch("modules.eod_job.is_trading_day", return_value=(True, "")):
                with patch("modules.eod_job.get_symbols", return_value=["VCB"]):
                    with patch("modules.eod_job._fetch_one", return_value={"symbol": "VCB", "rows": 1}):
                        with patch("modules.analyst.compute_signals") as mock_cs:
                            mock_cs.return_value = {"summary": "test"}
                            eod_job.run_eod_job(triggered_by="test")
                            mock_cs.assert_called_once_with("VCB", force=True)


# ── 5. analyze_symbol integration ───────────────────────────────────────────

class TestAnalyzeSymbolPersist:

    def test_analyze_symbol_passes_persist_false(self):
        """analyze_symbol on-the-fly compute must pass persist=False."""
        import server

        with patch.object(server, "get_latest_price", return_value={"close": 100.0}):
            with patch.object(server, "get_latest_signals", return_value=[]):
                with patch.object(server, "compute_signals") as mock_cs:
                    mock_cs.return_value = {
                        "rsi_value": 55.0, "rsi_label": "NEUTRAL",
                        "macd_value": 0.001, "macd_label": "NEUTRAL",
                        "signal_date": date.today().isoformat(),
                    }
                    server.analyze_symbol("VCB")
                    mock_cs.assert_called_once_with("VCB", persist=False)


# ── 6. Backward compatibility ───────────────────────────────────────────────

class TestBackwardCompat:

    def setup_method(self):
        analyst._price_cache.clear()

    def test_default_params_compute_and_persist(self):
        """Calling compute_signals(symbol) with no kwargs behaves as before."""
        df = _make_price_df(50)
        with patch("modules.analyst._get_cached_signals_from_db", return_value=None):
            with patch("modules.analyst._load_price_history", return_value=df):
                with patch("modules.analyst._upsert_signal") as mock_upsert:
                    result = compute_signals("VCB")
        assert result["from_cache"] is False
        assert mock_upsert.call_count == 2

    def test_positional_target_date_still_works(self):
        """compute_signals('VCB', date.today()) must still work."""
        df = _make_price_df(50)
        with patch("modules.analyst._get_cached_signals_from_db", return_value=None):
            with patch("modules.analyst._load_price_history", return_value=df):
                with patch("modules.analyst._upsert_signal"):
                    result = compute_signals("VCB", date.today())
        assert result["signal_date"] == date.today().isoformat()
