"""Tests for Sprint 6b -- Volume Confirmation module.

Covers:
  - modules/volume_confirm.py (signal computation, ratios, streak, labels)
  - server.py MCP tools (get_volume_signals, compute_volume_history, analyze_symbol)
  - config.py volume_confirm_enabled + thresholds
  - EOD job integration

All external calls (DB, OHLCV fetch) are mocked.
"""

import json
import math
import pytest
from datetime import date, datetime, timezone, timedelta
from unittest.mock import MagicMock, patch


# ---------------------------------------------------------------------------
# Sample data helpers
# ---------------------------------------------------------------------------

def _make_ohlcv_rows(
    n=21,
    baseline_vol=1_000_000,
    today_vol=None,
    baseline_close=100.0,
    today_close=None,
    start_date=None,
):
    """Create n OHLCV rows sorted ASC by date.

    Index 0 = oldest, index n-1 = newest (the "target" row).
    All rows except the last use baseline_vol / baseline_close.
    The last row uses today_vol / today_close (defaults to baseline if None).
    """
    base = start_date or date(2026, 4, 16)
    rows = []
    for i in range(n):
        d = base - timedelta(days=(n - 1 - i))
        is_last = (i == n - 1)
        v = today_vol if is_last and today_vol is not None else baseline_vol
        c = today_close if is_last and today_close is not None else baseline_close
        rows.append({
            "date": d,
            "open": baseline_close,
            "high": max(c, baseline_close),
            "low": min(c, baseline_close),
            "close": c,
            "volume": v,
        })
    return rows


def _make_signal_rows(n=5, label="BULLISH", start_date=None):
    """Create sample volume_signals DB rows sorted DESC by signal_date."""
    base = start_date or date(2026, 4, 15)
    rows = []
    for i in range(n):
        d = base - timedelta(days=i)
        rows.append({
            "signal_date": d,
            "signal_label": label,
            "streak_days": 1,
        })
    return rows


SAMPLE_VOLUME_ROW = {
    "symbol": "VCB",
    "signal_date": date(2026, 4, 16),
    "volume": 2_000_000,
    "close": 60_500.0,
    "price_change_pct": 1.25,
    "avg_volume_20d": 1_000_000.0,
    "avg_volume_10d": 950_000.0,
    "volume_ratio_20d": 2.0,
    "volume_ratio_10d": 2.10,
    "signal_label": "STRONG_BULLISH",
    "streak_days": 3,
    "computed_at": datetime.now(tz=timezone.utc),
}


# ---------------------------------------------------------------------------
# 1. TestSignalLabels (label decision tree)
# ---------------------------------------------------------------------------

class TestSignalLabels:
    """Tests for _label_from_ratio_and_change pure function."""

    def test_strong_bullish_label(self):
        from modules.volume_confirm import _label_from_ratio_and_change
        assert _label_from_ratio_and_change(2.5, 1.5) == "STRONG_BULLISH"

    def test_bullish_label(self):
        from modules.volume_confirm import _label_from_ratio_and_change
        assert _label_from_ratio_and_change(1.7, 0.8) == "BULLISH"

    def test_strong_bearish_label(self):
        from modules.volume_confirm import _label_from_ratio_and_change
        assert _label_from_ratio_and_change(2.5, -1.5) == "STRONG_BEARISH"

    def test_bearish_label(self):
        from modules.volume_confirm import _label_from_ratio_and_change
        assert _label_from_ratio_and_change(1.7, -0.8) == "BEARISH"

    def test_neutral_when_flat(self):
        from modules.volume_confirm import _label_from_ratio_and_change
        # |price_change| < 0.1% => NEUTRAL regardless of volume
        assert _label_from_ratio_and_change(3.0, 0.05) == "NEUTRAL"
        assert _label_from_ratio_and_change(3.0, -0.05) == "NEUTRAL"

    def test_neutral_when_low_volume_rally(self):
        from modules.volume_confirm import _label_from_ratio_and_change
        # Price up but volume below 1.5x => unconfirmed => NEUTRAL
        assert _label_from_ratio_and_change(1.2, 1.0) == "NEUTRAL"

    def test_neutral_when_low_volume_decline(self):
        from modules.volume_confirm import _label_from_ratio_and_change
        # Price down but volume below 1.5x => no panic => NEUTRAL
        assert _label_from_ratio_and_change(0.8, -1.0) == "NEUTRAL"

    def test_neutral_when_ratio_none(self):
        from modules.volume_confirm import _label_from_ratio_and_change
        assert _label_from_ratio_and_change(None, 1.5) == "NEUTRAL"

    def test_neutral_when_change_none(self):
        from modules.volume_confirm import _label_from_ratio_and_change
        assert _label_from_ratio_and_change(2.0, None) == "NEUTRAL"

    def test_threshold_boundaries(self):
        from modules.volume_confirm import _label_from_ratio_and_change
        # ratio = exactly 1.5 should hit BULLISH (>= threshold)
        assert _label_from_ratio_and_change(1.5, 1.0) == "BULLISH"
        # ratio = exactly 2.0 should hit STRONG_BULLISH
        assert _label_from_ratio_and_change(2.0, 1.0) == "STRONG_BULLISH"
        # Just under 1.5 falls to NEUTRAL
        assert _label_from_ratio_and_change(1.49, 1.0) == "NEUTRAL"


# ---------------------------------------------------------------------------
# 2. TestComputeStreak
# ---------------------------------------------------------------------------

class TestComputeStreak:
    """Tests for _compute_streak (today_label + historical signal rows)."""

    def test_bullish_run_extends_streak(self):
        from modules.volume_confirm import _compute_streak
        history = _make_signal_rows(3, label="BULLISH")
        streak = _compute_streak("BULLISH", history)
        assert streak == 4  # +1 today + 3 historical

    def test_bearish_run_extends_streak(self):
        from modules.volume_confirm import _compute_streak
        history = _make_signal_rows(2, label="STRONG_BEARISH")
        streak = _compute_streak("BEARISH", history)
        assert streak == -3  # -1 today + -2 historical

    def test_direction_change_resets_streak_to_one(self):
        from modules.volume_confirm import _compute_streak
        # Yesterday was BEARISH, today is BULLISH
        history = _make_signal_rows(3, label="BEARISH")
        streak = _compute_streak("BULLISH", history)
        assert streak == 1  # only today counts

    def test_neutral_today_returns_zero(self):
        from modules.volume_confirm import _compute_streak
        history = _make_signal_rows(3, label="BULLISH")
        streak = _compute_streak("NEUTRAL", history)
        assert streak == 0

    def test_neutral_breaks_run(self):
        from modules.volume_confirm import _compute_streak
        # Today BULLISH, yesterday NEUTRAL, day before BULLISH
        history = [
            {"signal_label": "NEUTRAL", "signal_date": date(2026, 4, 15)},
            {"signal_label": "BULLISH", "signal_date": date(2026, 4, 14)},
        ]
        streak = _compute_streak("BULLISH", history)
        assert streak == 1  # only today counts; NEUTRAL day breaks the run

    def test_strong_label_counts_same_as_normal(self):
        from modules.volume_confirm import _compute_streak
        # Mix BULLISH + STRONG_BULLISH counts as a single bullish run
        history = [
            {"signal_label": "STRONG_BULLISH", "signal_date": date(2026, 4, 15)},
            {"signal_label": "BULLISH", "signal_date": date(2026, 4, 14)},
        ]
        streak = _compute_streak("BULLISH", history)
        assert streak == 3

    def test_empty_history(self):
        from modules.volume_confirm import _compute_streak
        assert _compute_streak("BULLISH", []) == 1
        assert _compute_streak("BEARISH", []) == -1
        assert _compute_streak("NEUTRAL", []) == 0


# ---------------------------------------------------------------------------
# 3. TestRatioComputation
# ---------------------------------------------------------------------------

class TestRatioComputation:
    """Tests for _compute_avg_volumes."""

    def test_avg_20d_full_window(self):
        from modules.volume_confirm import _compute_avg_volumes
        # 20 historical rows, all volume=1000000
        rows = _make_ohlcv_rows(20, baseline_vol=1_000_000)
        avg_20, avg_10 = _compute_avg_volumes(rows)
        assert avg_20 == pytest.approx(1_000_000)
        assert avg_10 == pytest.approx(1_000_000)

    def test_avg_window_uses_last_n_rows(self):
        from modules.volume_confirm import _compute_avg_volumes
        # 25 rows: first 5 vol=500000, last 20 vol=1000000
        rows = _make_ohlcv_rows(20, baseline_vol=1_000_000)
        # Insert 5 older rows with different volume at the front
        older = _make_ohlcv_rows(5, baseline_vol=500_000)
        rows = older + rows
        avg_20, _ = _compute_avg_volumes(rows)
        # avg_20 should use only the last 20 rows (all 1M)
        assert avg_20 == pytest.approx(1_000_000)

    def test_avg_returns_none_if_insufficient(self):
        from modules.volume_confirm import _compute_avg_volumes
        # Only 2 rows -> avg_20 None, avg_10 None (need 5+/3+)
        rows = _make_ohlcv_rows(2, baseline_vol=1_000_000)
        avg_20, avg_10 = _compute_avg_volumes(rows)
        assert avg_20 is None
        assert avg_10 is None

    def test_avg_10d_with_partial_20d(self):
        from modules.volume_confirm import _compute_avg_volumes
        # 12 rows -> avg_10 ok (3+), avg_20 ok (5+) — both compute with partial data
        rows = _make_ohlcv_rows(12, baseline_vol=750_000)
        avg_20, avg_10 = _compute_avg_volumes(rows)
        assert avg_20 == pytest.approx(750_000)
        assert avg_10 == pytest.approx(750_000)

    def test_avg_skips_nan_volumes(self):
        from modules.volume_confirm import _compute_avg_volumes
        rows = _make_ohlcv_rows(20, baseline_vol=1_000_000)
        # Inject one NaN volume
        rows[5]["volume"] = float("nan")
        avg_20, _ = _compute_avg_volumes(rows)
        # 19 valid rows of 1M each => avg=1M (len >= 5 now passes)
        assert avg_20 == pytest.approx(1_000_000)


# ---------------------------------------------------------------------------
# 4. TestComputeAndStore (end-to-end compute_volume_signals)
# ---------------------------------------------------------------------------

class TestComputeAndStore:
    """End-to-end tests for compute_volume_signals."""

    @patch("modules.volume_confirm._upsert_volume_row")
    @patch("modules.volume_confirm._load_recent_signals", return_value=[])
    @patch("modules.volume_confirm._load_recent_ohlcv")
    @patch("modules.volume_confirm._get_cached_from_db", return_value=None)
    def test_strong_bullish_full_pipeline(
        self, mock_cache, mock_ohlcv, mock_signals, mock_upsert,
    ):
        from modules.volume_confirm import compute_volume_signals
        # 20 rows of 1M baseline + today with 3M vol & +2% close
        rows = _make_ohlcv_rows(
            n=21,
            baseline_vol=1_000_000,
            today_vol=3_000_000,
            baseline_close=100.0,
            today_close=102.0,
        )
        mock_ohlcv.return_value = rows
        result = compute_volume_signals("VCB", target_date=date(2026, 4, 16), force=True)
        assert result["signal_label"] == "STRONG_BULLISH"
        assert result["volume_ratio_20d"] == pytest.approx(3.0)
        assert result["price_change_pct"] == pytest.approx(2.0)
        assert mock_upsert.called

    @patch("modules.volume_confirm._upsert_volume_row")
    @patch("modules.volume_confirm._load_recent_signals", return_value=[])
    @patch("modules.volume_confirm._load_recent_ohlcv")
    @patch("modules.volume_confirm._get_cached_from_db", return_value=None)
    def test_bullish_full_pipeline(
        self, mock_cache, mock_ohlcv, mock_signals, mock_upsert,
    ):
        from modules.volume_confirm import compute_volume_signals
        rows = _make_ohlcv_rows(
            n=21,
            baseline_vol=1_000_000,
            today_vol=1_700_000,  # ratio 1.7 -> BULLISH
            baseline_close=100.0,
            today_close=101.0,    # +1%
        )
        mock_ohlcv.return_value = rows
        result = compute_volume_signals("VCB", target_date=date(2026, 4, 16), force=True)
        assert result["signal_label"] == "BULLISH"
        assert result["volume_ratio_20d"] == pytest.approx(1.7)

    @patch("modules.volume_confirm._upsert_volume_row")
    @patch("modules.volume_confirm._load_recent_signals", return_value=[])
    @patch("modules.volume_confirm._load_recent_ohlcv")
    @patch("modules.volume_confirm._get_cached_from_db", return_value=None)
    def test_bearish_full_pipeline(
        self, mock_cache, mock_ohlcv, mock_signals, mock_upsert,
    ):
        from modules.volume_confirm import compute_volume_signals
        rows = _make_ohlcv_rows(
            n=21,
            baseline_vol=1_000_000,
            today_vol=1_800_000,
            baseline_close=100.0,
            today_close=98.5,  # -1.5%
        )
        mock_ohlcv.return_value = rows
        result = compute_volume_signals("VCB", target_date=date(2026, 4, 16), force=True)
        assert result["signal_label"] == "BEARISH"

    @patch("modules.volume_confirm._upsert_volume_row")
    @patch("modules.volume_confirm._load_recent_signals", return_value=[])
    @patch("modules.volume_confirm._load_recent_ohlcv")
    @patch("modules.volume_confirm._get_cached_from_db", return_value=None)
    def test_neutral_low_vol_rally(
        self, mock_cache, mock_ohlcv, mock_signals, mock_upsert,
    ):
        from modules.volume_confirm import compute_volume_signals
        rows = _make_ohlcv_rows(
            n=21,
            baseline_vol=1_000_000,
            today_vol=1_100_000,  # only 1.1x -> below threshold
            baseline_close=100.0,
            today_close=101.0,
        )
        mock_ohlcv.return_value = rows
        result = compute_volume_signals("VCB", target_date=date(2026, 4, 16), force=True)
        assert result["signal_label"] == "NEUTRAL"

    @patch("modules.volume_confirm._load_recent_ohlcv")
    @patch("modules.volume_confirm._get_cached_from_db", return_value=None)
    def test_insufficient_history_returns_neutral(self, mock_cache, mock_ohlcv):
        from modules.volume_confirm import compute_volume_signals
        # Only 1 row - cannot compute price_change
        mock_ohlcv.return_value = _make_ohlcv_rows(1)
        result = compute_volume_signals("VCB", target_date=date(2026, 4, 16), force=True)
        assert result["signal_label"] == "NEUTRAL"
        assert result["streak_days"] == 0

    @patch("modules.volume_confirm._load_recent_ohlcv", return_value=[])
    @patch("modules.volume_confirm._get_cached_from_db", return_value=None)
    def test_no_ohlcv_returns_neutral(self, mock_cache, mock_ohlcv):
        from modules.volume_confirm import compute_volume_signals
        result = compute_volume_signals("VCB", target_date=date(2026, 4, 16), force=True)
        assert result["signal_label"] == "NEUTRAL"
        assert result["volume"] is None

    @patch("modules.volume_confirm._upsert_volume_row")
    @patch("modules.volume_confirm._load_recent_signals", return_value=[])
    @patch("modules.volume_confirm._load_recent_ohlcv")
    @patch("modules.volume_confirm._get_cached_from_db", return_value=None)
    def test_persist_false_skips_upsert(
        self, mock_cache, mock_ohlcv, mock_signals, mock_upsert,
    ):
        from modules.volume_confirm import compute_volume_signals
        rows = _make_ohlcv_rows(21, baseline_vol=1_000_000,
                                today_vol=2_500_000, baseline_close=100.0, today_close=102.0)
        mock_ohlcv.return_value = rows
        compute_volume_signals("VCB", target_date=date(2026, 4, 16), force=True, persist=False)
        assert not mock_upsert.called


# ---------------------------------------------------------------------------
# 5. TestCacheBehavior (DB stale-check + force)
# ---------------------------------------------------------------------------

class TestCacheBehavior:
    """Tests for DB stale-check and force=True override."""

    @patch("modules.volume_confirm._get_cached_from_db")
    def test_returns_cached_when_available(self, mock_cache):
        from modules.volume_confirm import compute_volume_signals
        mock_cache.return_value = {
            "symbol": "VCB",
            "signal_date": "2026-04-16",
            "signal_label": "BULLISH",
            "streak_days": 2,
            "from_cache": True,
        }
        result = compute_volume_signals("VCB", target_date=date(2026, 4, 16))
        assert result["from_cache"] is True
        assert result["signal_label"] == "BULLISH"

    @patch("modules.volume_confirm._upsert_volume_row")
    @patch("modules.volume_confirm._load_recent_signals", return_value=[])
    @patch("modules.volume_confirm._load_recent_ohlcv")
    @patch("modules.volume_confirm._get_cached_from_db")
    def test_force_skips_cache(
        self, mock_cache, mock_ohlcv, mock_signals, mock_upsert,
    ):
        from modules.volume_confirm import compute_volume_signals
        mock_cache.return_value = {"signal_label": "STALE", "from_cache": True}
        rows = _make_ohlcv_rows(21, baseline_vol=1_000_000,
                                today_vol=2_500_000, baseline_close=100.0, today_close=102.0)
        mock_ohlcv.return_value = rows
        result = compute_volume_signals("VCB", target_date=date(2026, 4, 16), force=True)
        assert result["from_cache"] is False
        assert result["signal_label"] == "STRONG_BULLISH"

    @patch("modules.volume_confirm._upsert_volume_row")
    @patch("modules.volume_confirm._load_recent_signals", return_value=[])
    @patch("modules.volume_confirm._load_recent_ohlcv")
    @patch("modules.volume_confirm._get_cached_from_db", return_value=None)
    def test_no_cache_runs_full_compute(
        self, mock_cache, mock_ohlcv, mock_signals, mock_upsert,
    ):
        from modules.volume_confirm import compute_volume_signals
        rows = _make_ohlcv_rows(21, baseline_vol=1_000_000,
                                today_vol=1_700_000, baseline_close=100.0, today_close=101.0)
        mock_ohlcv.return_value = rows
        result = compute_volume_signals("VCB", target_date=date(2026, 4, 16))
        assert result["from_cache"] is False
        assert result["signal_label"] == "BULLISH"


# ---------------------------------------------------------------------------
# 6. TestBatchAndEod (compute_volume_batch)
# ---------------------------------------------------------------------------

class TestBatchAndEod:
    """Tests for compute_volume_batch and EOD pipeline integration."""

    def test_batch_returns_summary_structure(self):
        with patch("modules.volume_confirm.compute_volume_signals") as mock_sig:
            mock_sig.return_value = {
                "signal_label": "BULLISH", "streak_days": 2,
                "volume_ratio_20d": 1.7,
            }
            from modules.volume_confirm import compute_volume_batch
            result = compute_volume_batch(["VCB", "FPT"], "2026-04-16")
            assert result["status"] == "ok"
            assert result["success_count"] == 2
            assert result["failed_count"] == 0
            assert "duration_ms" in result

    def test_batch_handles_individual_failures(self):
        with patch("modules.volume_confirm.compute_volume_signals") as mock_sig:
            mock_sig.side_effect = [
                {"signal_label": "BULLISH", "streak_days": 1, "volume_ratio_20d": 1.6},
                Exception("boom"),
            ]
            from modules.volume_confirm import compute_volume_batch
            result = compute_volume_batch(["VCB", "FPT"], "2026-04-16")
            assert result["success_count"] == 1
            assert result["failed_count"] == 1
            assert result["status"] == "partial"

    def test_batch_all_fail_returns_failed_status(self):
        with patch("modules.volume_confirm.compute_volume_signals", side_effect=Exception("boom")):
            from modules.volume_confirm import compute_volume_batch
            result = compute_volume_batch(["VCB"], "2026-04-16")
            assert result["status"] == "failed"
            assert result["failed_count"] == 1

    def test_batch_invalid_date_str(self):
        from modules.volume_confirm import compute_volume_batch
        result = compute_volume_batch(["VCB"], "not-a-date")
        assert result["status"] == "failed"
        assert result["failed_count"] == 1
        assert result["failed"][0]["error"] == "invalid_date"

    def test_eod_job_imports_volume_batch(self):
        """Verify that the EOD pipeline can import compute_volume_batch."""
        from modules.volume_confirm import compute_volume_batch
        assert callable(compute_volume_batch)


# ---------------------------------------------------------------------------
# 7. TestMcpTools
# ---------------------------------------------------------------------------

class TestMcpTools:
    """Tests for MCP tools in server.py."""

    @patch("server.get_latest_volume")
    def test_get_volume_signals_returns_json(self, mock_get, monkeypatch):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        mock_get.return_value = [SAMPLE_VOLUME_ROW]
        from server import get_volume_signals
        result = json.loads(get_volume_signals("VCB", 30))
        assert result["symbol"] == "VCB"
        assert result["count"] == 1
        assert "signals" in result
        assert result["signals"][0]["signal_label"] == "STRONG_BULLISH"

    @patch("server.get_latest_volume")
    def test_get_volume_signals_empty(self, mock_get, monkeypatch):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        mock_get.return_value = []
        from server import get_volume_signals
        result = json.loads(get_volume_signals("VCB"))
        assert result["count"] == 0
        assert result["signals"] == []

    @patch("server._vol_compute_signals")
    @patch("modules.holiday.get_trading_days")
    def test_compute_volume_history_iterates_trading_days(
        self, mock_days, mock_compute, monkeypatch,
    ):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        mock_days.return_value = [
            date(2026, 4, 13), date(2026, 4, 14), date(2026, 4, 15),
        ]
        mock_compute.return_value = {"signal_label": "BULLISH", "streak_days": 1}
        from server import compute_volume_history
        result = json.loads(compute_volume_history("VCB", 10))
        assert result["rows_computed"] == 3
        assert result["rows_failed"] == 0
        assert result["latest_signal"]["signal_label"] == "BULLISH"

    @patch("server._vol_compute_signals")
    @patch("modules.holiday.get_trading_days")
    def test_compute_volume_history_handles_failures(
        self, mock_days, mock_compute, monkeypatch,
    ):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        mock_days.return_value = [date(2026, 4, 13), date(2026, 4, 14)]
        mock_compute.side_effect = [
            {"signal_label": "BULLISH"},
            Exception("compute failed"),
        ]
        from server import compute_volume_history
        result = json.loads(compute_volume_history("VCB", 10))
        assert result["rows_computed"] == 1
        assert result["rows_failed"] == 1

    @patch("server.get_latest_volume")
    @patch("server.get_latest_flow", return_value=[])
    @patch("server.get_latest_predictions", return_value=[])
    @patch("server.compute_signals")
    @patch("server.get_latest_signals", return_value=[])
    @patch("server.get_latest_price")
    def test_analyze_symbol_includes_volume(
        self, mock_price, mock_sig, mock_compute,
        mock_pred, mock_flow, mock_vol, monkeypatch,
    ):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        mock_price.return_value = {
            "date": "2026-04-16", "close": 60500, "open": 60000,
            "high": 60700, "low": 59900, "volume": 2_000_000,
        }
        mock_compute.return_value = {
            "rsi_value": 55.0, "rsi_label": "NEUTRAL",
            "macd_value": 0.05, "macd_label": "NEUTRAL",
            "signal_date": "2026-04-16",
        }
        mock_vol.return_value = [SAMPLE_VOLUME_ROW]
        from server import analyze_symbol
        result = json.loads(analyze_symbol("VCB"))
        assert "volume" in result
        v = result["volume"]
        assert v["signal_label"] == "STRONG_BULLISH"
        assert v["streak_days"] == 3
        assert v["volume_ratio_20d"] == 2.0

    @patch("server.get_latest_volume", return_value=[])
    @patch("server.get_latest_flow", return_value=[])
    @patch("server.get_latest_predictions", return_value=[])
    @patch("server.compute_signals")
    @patch("server.get_latest_signals", return_value=[])
    @patch("server.get_latest_price")
    def test_analyze_symbol_volume_null_when_no_data(
        self, mock_price, mock_sig, mock_compute,
        mock_pred, mock_flow, mock_vol, monkeypatch,
    ):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        mock_price.return_value = {
            "date": "2026-04-16", "close": 59700, "open": 60000,
            "high": 60100, "low": 59300, "volume": 885200,
        }
        mock_compute.return_value = {
            "rsi_value": 45.0, "rsi_label": "NEUTRAL",
            "macd_value": 0.05, "macd_label": "NEUTRAL",
            "signal_date": "2026-04-16",
        }
        from server import analyze_symbol
        result = json.loads(analyze_symbol("VCB"))
        assert result["volume"] is None


# ---------------------------------------------------------------------------
# 8. TestConfig
# ---------------------------------------------------------------------------

class TestConfig:
    """Volume confirmation config field tests."""

    def test_volume_confirm_enabled_default(self, monkeypatch):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        from config import Settings
        s = Settings()
        assert s.volume_confirm_enabled is True

    def test_volume_confirm_disabled_via_env(self, monkeypatch):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        monkeypatch.setenv("VOLUME_CONFIRM_ENABLED", "false")
        from config import Settings
        s = Settings()
        assert s.volume_confirm_enabled is False

    def test_volume_thresholds_default(self, monkeypatch):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        from config import Settings
        s = Settings()
        assert s.volume_high_ratio == 1.5
        assert s.volume_strong_ratio == 2.0

    def test_volume_thresholds_override(self, monkeypatch):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        monkeypatch.setenv("VOLUME_HIGH_RATIO", "1.8")
        monkeypatch.setenv("VOLUME_STRONG_RATIO", "2.5")
        from config import Settings
        s = Settings()
        assert s.volume_high_ratio == 1.8
        assert s.volume_strong_ratio == 2.5


# ---------------------------------------------------------------------------
# 9. TestHelpers (utility functions)
# ---------------------------------------------------------------------------

class TestHelpers:
    """Tests for _safe_int, _safe_float, _label_direction."""

    def test_safe_int_normal(self):
        from modules.volume_confirm import _safe_int
        assert _safe_int(42.0) == 42
        assert _safe_int(42) == 42

    def test_safe_int_nan(self):
        from modules.volume_confirm import _safe_int
        assert _safe_int(float("nan")) is None

    def test_safe_int_none(self):
        from modules.volume_confirm import _safe_int
        assert _safe_int(None) is None

    def test_safe_float_normal(self):
        from modules.volume_confirm import _safe_float
        assert _safe_float(3.14) == 3.14

    def test_safe_float_nan(self):
        from modules.volume_confirm import _safe_float
        assert _safe_float(float("nan")) is None

    def test_label_direction_bullish(self):
        from modules.volume_confirm import _label_direction
        assert _label_direction("BULLISH") == 1
        assert _label_direction("STRONG_BULLISH") == 1

    def test_label_direction_bearish(self):
        from modules.volume_confirm import _label_direction
        assert _label_direction("BEARISH") == -1
        assert _label_direction("STRONG_BEARISH") == -1

    def test_label_direction_neutral(self):
        from modules.volume_confirm import _label_direction
        assert _label_direction("NEUTRAL") == 0
        assert _label_direction(None) == 0
        assert _label_direction("UNKNOWN") == 0
