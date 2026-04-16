"""
Tests for Sprint 6a — Foreign Flow (Khoi Ngoai) module.

Covers:
  - modules/foreign_flow.py (signal computation, streak, enhanced metrics)
  - modules/fetcher.py (fetch_foreign_trade)
  - server.py MCP tools (get_foreign_flow, fetch_foreign_flow_history, analyze_symbol)
  - config.py foreign_flow_enabled field
  - EOD job integration

All external calls (vnstock API, DB) are mocked.
"""

import json
import math
import pytest
import pandas as pd
from datetime import date, datetime, timezone, timedelta
from unittest.mock import MagicMock, patch


# ---------------------------------------------------------------------------
# Sample data
# ---------------------------------------------------------------------------

def _make_flow_rows(n=5, net_positive=True, start_date=None):
    """Create sample foreign_flow DB rows (sorted DESC by flow_date)."""
    base = start_date or date(2026, 4, 16)
    rows = []
    for i in range(n):
        d = base - timedelta(days=i)
        # Skip weekends
        while d.weekday() >= 5:
            d -= timedelta(days=1)
        net = 500000 if net_positive else -500000
        rows.append({
            "symbol": "VCB",
            "flow_date": d,
            "buy_volume": 2000000 if net_positive else 500000,
            "sell_volume": 1500000 if net_positive else 1000000,
            "net_volume": net,
            "net_value": float(net * 60),
            "room_pct": 9.8,
            "room_remaining": 818000000,
            "room_total": 2506000000,
            "signal_label": None,
            "streak_days": 0,
            "foreign_pct": None,
            "relative_mag": None,
            "computed_at": datetime.now(tz=timezone.utc),
        })
    return rows


def _make_api_df(n=3, net_positive=True):
    """Create sample DataFrame from Trading.foreign_trade() API."""
    base = date(2026, 4, 16)
    records = []
    for i in range(n):
        d = base - timedelta(days=i)
        buy_vol = 2000000.0 if net_positive else 500000.0
        sell_vol = 1500000.0 if net_positive else 1000000.0
        records.append({
            "trading_date": pd.Timestamp(d),
            "fr_buy_volume_total": buy_vol,
            "fr_sell_volume_total": sell_vol,
            "fr_buy_value_total": buy_vol * 60,
            "fr_sell_value_total": sell_vol * 60,
            "fr_net_volume_total": buy_vol - sell_vol,
            "fr_net_value_total": (buy_vol - sell_vol) * 60,
            "fr_current_room": 818000000.0,
            "fr_total_room": 2506000000.0,
            "fr_available_percentage": 0.098,
        })
    return pd.DataFrame(records)


SAMPLE_FLOW_ROW = _make_flow_rows(1)[0]


# ---------------------------------------------------------------------------
# Signal computation tests
# ---------------------------------------------------------------------------

class TestComputeStreak:
    """Tests for _compute_streak helper."""

    def test_inflow_streak_3_days(self):
        from modules.foreign_flow import _compute_streak
        rows = _make_flow_rows(5, net_positive=True)
        streak = _compute_streak(rows)
        assert streak >= 3, f"Expected streak >= 3, got {streak}"

    def test_outflow_streak_3_days(self):
        from modules.foreign_flow import _compute_streak
        rows = _make_flow_rows(5, net_positive=False)
        streak = _compute_streak(rows)
        assert streak <= -3, f"Expected streak <= -3, got {streak}"

    def test_streak_breaks_on_direction_change(self):
        from modules.foreign_flow import _compute_streak
        rows = _make_flow_rows(5, net_positive=True)
        rows[2]["net_volume"] = -500000  # break at day 3
        streak = _compute_streak(rows)
        assert streak == 2, f"Expected streak 2, got {streak}"

    def test_streak_breaks_on_neutral(self):
        from modules.foreign_flow import _compute_streak
        rows = _make_flow_rows(5, net_positive=True)
        rows[1]["net_volume"] = 50  # within noise floor
        streak = _compute_streak(rows)
        assert streak == 1, f"Expected streak 1, got {streak}"

    def test_empty_rows_returns_zero(self):
        from modules.foreign_flow import _compute_streak
        assert _compute_streak([]) == 0

    def test_single_row_streak(self):
        from modules.foreign_flow import _compute_streak
        rows = _make_flow_rows(1, net_positive=True)
        streak = _compute_streak(rows)
        assert streak == 1


class TestSignalLabels:
    """Tests for signal label assignment in compute_flow_signals."""

    @patch("modules.foreign_flow._load_recent_rows")
    @patch("modules.foreign_flow._get_cached_from_db", return_value=None)
    @patch("modules.foreign_flow._update_derived_fields")
    @patch("modules.foreign_flow._compute_foreign_pct", return_value=12.5)
    def test_strong_inflow_label(self, mock_pct, mock_update, mock_cache, mock_load):
        from modules.foreign_flow import compute_flow_signals
        rows = _make_flow_rows(5, net_positive=True)
        mock_load.return_value = rows
        result = compute_flow_signals("VCB", date(2026, 4, 16), persist=False)
        assert result["signal_label"] == "STRONG_INFLOW"
        assert result["streak_days"] >= 3

    @patch("modules.foreign_flow._load_recent_rows")
    @patch("modules.foreign_flow._get_cached_from_db", return_value=None)
    @patch("modules.foreign_flow._update_derived_fields")
    @patch("modules.foreign_flow._compute_foreign_pct", return_value=12.5)
    def test_inflow_label(self, mock_pct, mock_update, mock_cache, mock_load):
        from modules.foreign_flow import compute_flow_signals
        rows = _make_flow_rows(2, net_positive=True)
        mock_load.return_value = rows
        result = compute_flow_signals("VCB", date(2026, 4, 16), persist=False)
        assert result["signal_label"] == "INFLOW"

    @patch("modules.foreign_flow._load_recent_rows")
    @patch("modules.foreign_flow._get_cached_from_db", return_value=None)
    @patch("modules.foreign_flow._update_derived_fields")
    @patch("modules.foreign_flow._compute_foreign_pct", return_value=5.0)
    def test_strong_outflow_label(self, mock_pct, mock_update, mock_cache, mock_load):
        from modules.foreign_flow import compute_flow_signals
        rows = _make_flow_rows(5, net_positive=False)
        mock_load.return_value = rows
        result = compute_flow_signals("VCB", date(2026, 4, 16), persist=False)
        assert result["signal_label"] == "STRONG_OUTFLOW"
        assert result["streak_days"] <= -3

    @patch("modules.foreign_flow._load_recent_rows")
    @patch("modules.foreign_flow._get_cached_from_db", return_value=None)
    @patch("modules.foreign_flow._update_derived_fields")
    @patch("modules.foreign_flow._compute_foreign_pct", return_value=5.0)
    def test_outflow_label(self, mock_pct, mock_update, mock_cache, mock_load):
        from modules.foreign_flow import compute_flow_signals
        rows = _make_flow_rows(2, net_positive=False)
        mock_load.return_value = rows
        result = compute_flow_signals("VCB", date(2026, 4, 16), persist=False)
        assert result["signal_label"] == "OUTFLOW"

    @patch("modules.foreign_flow._load_recent_rows")
    @patch("modules.foreign_flow._get_cached_from_db", return_value=None)
    def test_neutral_when_no_data(self, mock_cache, mock_load):
        from modules.foreign_flow import compute_flow_signals
        mock_load.return_value = []
        result = compute_flow_signals("VCB", persist=False)
        assert result["signal_label"] == "NEUTRAL"
        assert result["streak_days"] == 0

    @patch("modules.foreign_flow._load_recent_rows")
    @patch("modules.foreign_flow._get_cached_from_db", return_value=None)
    @patch("modules.foreign_flow._update_derived_fields")
    @patch("modules.foreign_flow._compute_foreign_pct", return_value=0.0)
    def test_neutral_when_noise_floor(self, mock_pct, mock_update, mock_cache, mock_load):
        from modules.foreign_flow import compute_flow_signals
        rows = _make_flow_rows(3, net_positive=True)
        rows[0]["net_volume"] = 50  # within noise floor
        mock_load.return_value = rows
        result = compute_flow_signals("VCB", date(2026, 4, 16), persist=False)
        assert result["signal_label"] == "NEUTRAL"


class TestCacheBehavior:
    """Tests for DB stale-check and force parameter."""

    @patch("modules.foreign_flow._get_cached_from_db")
    def test_returns_cached_when_available(self, mock_cache):
        from modules.foreign_flow import compute_flow_signals
        cached = {
            "symbol": "VCB", "flow_date": "2026-04-16",
            "net_volume": 500000, "net_value": 30000000.0,
            "signal_label": "INFLOW", "streak_days": 2,
            "room_pct": 9.8, "foreign_pct": 12.5, "relative_mag": 1.5,
            "from_cache": True,
        }
        mock_cache.return_value = cached
        result = compute_flow_signals("VCB")
        assert result["from_cache"] is True
        assert result["signal_label"] == "INFLOW"

    @patch("modules.foreign_flow._load_recent_rows")
    @patch("modules.foreign_flow._get_cached_from_db")
    @patch("modules.foreign_flow._update_derived_fields")
    @patch("modules.foreign_flow._compute_foreign_pct", return_value=12.5)
    def test_force_skips_cache(self, mock_pct, mock_update, mock_cached, mock_load):
        from modules.foreign_flow import compute_flow_signals
        cached = {"signal_label": "OLD", "from_cache": True}
        mock_cached.return_value = cached
        rows = _make_flow_rows(5, net_positive=True)
        mock_load.return_value = rows
        result = compute_flow_signals("VCB", force=True)
        assert result["from_cache"] is False
        assert result["signal_label"] == "STRONG_INFLOW"


# ---------------------------------------------------------------------------
# Enhanced metrics tests
# ---------------------------------------------------------------------------

class TestEnhancedMetrics:
    """Tests for room_pct, foreign_pct, relative_mag."""

    def test_relative_mag_normal(self):
        from modules.foreign_flow import _compute_relative_mag
        rows = _make_flow_rows(10, net_positive=True)
        mag = _compute_relative_mag(rows)
        assert mag is not None
        assert mag == pytest.approx(1.0, abs=0.01)

    def test_relative_mag_unusual(self):
        from modules.foreign_flow import _compute_relative_mag
        rows = _make_flow_rows(10, net_positive=True)
        rows[0]["net_volume"] = 2000000  # 4x the normal 500000
        mag = _compute_relative_mag(rows)
        assert mag is not None
        assert mag > 2.0, f"Expected >2.0 for unusual activity, got {mag}"

    def test_relative_mag_none_when_no_history(self):
        from modules.foreign_flow import _compute_relative_mag
        rows = _make_flow_rows(1)  # only 1 row, no history for average
        mag = _compute_relative_mag(rows)
        assert mag is None

    def test_relative_mag_empty(self):
        from modules.foreign_flow import _compute_relative_mag
        assert _compute_relative_mag([]) is None

    def test_relative_mag_zero_today(self):
        from modules.foreign_flow import _compute_relative_mag
        rows = _make_flow_rows(5, net_positive=True)
        rows[0]["net_volume"] = 0
        mag = _compute_relative_mag(rows)
        assert mag == 0.0


# ---------------------------------------------------------------------------
# Fetch and store tests
# ---------------------------------------------------------------------------

class TestFetchAndStore:
    """Tests for fetch_and_store function."""

    @patch("modules.foreign_flow._upsert_flow_row")
    @patch("modules.fetcher.fetch_foreign_trade")
    def test_stores_rows_from_api(self, mock_fetch, mock_upsert):
        from modules.foreign_flow import fetch_and_store
        mock_fetch.return_value = _make_api_df(3)
        result = fetch_and_store("VCB", "2026-04-10", "2026-04-16")
        assert result["status"] == "ok"
        assert result["rows_saved"] == 3
        assert mock_upsert.call_count == 3

    @patch("modules.fetcher.fetch_foreign_trade")
    def test_empty_df_returns_no_data(self, mock_fetch):
        from modules.foreign_flow import fetch_and_store
        mock_fetch.return_value = pd.DataFrame()
        result = fetch_and_store("VCB", "2026-04-10", "2026-04-16")
        assert result["status"] == "no_data"
        assert result["rows_saved"] == 0

    @patch("modules.foreign_flow._upsert_flow_row")
    @patch("modules.fetcher.fetch_foreign_trade")
    def test_handles_nan_values(self, mock_fetch, mock_upsert):
        from modules.foreign_flow import fetch_and_store
        df = _make_api_df(1)
        df.loc[0, "fr_available_percentage"] = float("nan")
        mock_fetch.return_value = df
        result = fetch_and_store("VCB", "2026-04-16", "2026-04-16")
        assert result["status"] == "ok"
        # room_pct should be None for NaN
        call_args = mock_upsert.call_args
        assert call_args.kwargs.get("room_pct") is None or call_args[1].get("room_pct") is None

    @patch("modules.fetcher.fetch_foreign_trade", side_effect=Exception("API error"))
    def test_error_returns_error_status(self, mock_fetch):
        from modules.foreign_flow import fetch_and_store
        result = fetch_and_store("VCB", "2026-04-10", "2026-04-16")
        assert result["status"] == "error"
        assert "API error" in result.get("error", "")


class TestFetcher:
    """Tests for modules/fetcher.py fetch_foreign_trade."""

    def test_kbs_returns_empty(self):
        from modules.fetcher import fetch_foreign_trade
        df = fetch_foreign_trade("VCB", "2026-04-10", "2026-04-16", source="KBS")
        assert df.empty

    def test_attribute_error_returns_empty(self):
        """vnstock_data v3.0.1 bug: AttributeError on empty API response."""
        from modules.fetcher import fetch_foreign_trade
        with patch("vnstock_data.Trading") as MockTrading:
            mock_instance = MagicMock()
            mock_instance.foreign_trade.side_effect = AttributeError(
                "Can only use .str accessor with string values!"
            )
            MockTrading.return_value = mock_instance
            df = fetch_foreign_trade("VCB", "2026-04-16", "2026-04-16")
            assert df.empty

    def test_retry_error_wrapping_attribute_error_returns_empty(self):
        """RetryError wrapping AttributeError treated as empty data, not crash."""
        from modules.fetcher import fetch_foreign_trade
        with patch("vnstock_data.Trading") as MockTrading:
            mock_instance = MagicMock()
            mock_instance.foreign_trade.side_effect = RuntimeError(
                "RetryError[<Future at 0x... state=finished raised AttributeError>]"
            )
            MockTrading.return_value = mock_instance
            df = fetch_foreign_trade("VCB", "2026-04-16", "2026-04-16")
            assert df.empty


# ---------------------------------------------------------------------------
# MCP tool tests
# ---------------------------------------------------------------------------

class TestMcpTools:
    """Tests for MCP tools in server.py."""

    @patch("server.get_latest_flow")
    def test_get_foreign_flow_returns_json(self, mock_flow, monkeypatch):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        mock_flow.return_value = [SAMPLE_FLOW_ROW]
        from server import get_foreign_flow
        result = json.loads(get_foreign_flow("VCB", 30))
        assert result["symbol"] == "VCB"
        assert result["count"] == 1
        assert "flows" in result

    @patch("server.get_latest_flow")
    def test_get_foreign_flow_empty(self, mock_flow, monkeypatch):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        mock_flow.return_value = []
        from server import get_foreign_flow
        result = json.loads(get_foreign_flow("VCB"))
        assert result["count"] == 0
        assert result["flows"] == []

    @patch("server._ff_compute_signals")
    @patch("server._ff_fetch_and_store")
    def test_fetch_foreign_flow_history(self, mock_store, mock_sig, monkeypatch):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        mock_store.return_value = {"symbol": "VCB", "rows_saved": 5, "status": "ok"}
        mock_sig.return_value = {"signal_label": "INFLOW", "streak_days": 2}
        from server import fetch_foreign_flow_history
        result = json.loads(fetch_foreign_flow_history("VCB", "2026-01-01", "2026-04-16"))
        assert result["rows_saved"] == 5
        assert result["signal"]["signal_label"] == "INFLOW"

    @patch("server.get_latest_flow")
    @patch("server.get_latest_predictions", return_value=[])
    @patch("server.compute_signals")
    @patch("server.get_latest_signals", return_value=[])
    @patch("server.get_latest_price")
    def test_analyze_symbol_includes_ff(self, mock_price, mock_sig, mock_compute,
                                         mock_pred, mock_flow, monkeypatch):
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
        mock_flow.return_value = [{
            "net_volume": -153504, "net_value": -9177099600.0,
            "signal_label": "OUTFLOW", "streak_days": -2,
            "room_pct": 9.8, "foreign_pct": 12.5, "relative_mag": 1.3,
            "flow_date": date(2026, 4, 16),
        }]
        from server import analyze_symbol
        result = json.loads(analyze_symbol("VCB"))
        assert "foreign_flow" in result
        ff = result["foreign_flow"]
        assert ff["signal_label"] == "OUTFLOW"
        assert ff["streak_days"] == -2
        assert ff["room_pct"] == 9.8
        assert ff["foreign_pct"] == 12.5
        assert ff["relative_mag"] == 1.3

    @patch("server.get_latest_flow")
    @patch("server.get_latest_predictions", return_value=[])
    @patch("server.compute_signals")
    @patch("server.get_latest_signals", return_value=[])
    @patch("server.get_latest_price")
    def test_analyze_symbol_ff_null_when_no_data(self, mock_price, mock_sig, mock_compute,
                                                   mock_pred, mock_flow, monkeypatch):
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
        mock_flow.return_value = []
        from server import analyze_symbol
        result = json.loads(analyze_symbol("VCB"))
        assert result["foreign_flow"] is None


# ---------------------------------------------------------------------------
# EOD integration tests
# ---------------------------------------------------------------------------

class TestEodIntegration:
    """Tests for foreign flow in EOD job pipeline."""

    def test_eod_job_imports_foreign_flow(self):
        """Verify that the EOD job can import fetch_flow_batch."""
        from modules.foreign_flow import fetch_flow_batch
        assert callable(fetch_flow_batch)

    def test_config_gates_foreign_flow(self, monkeypatch):
        """Verify config flag controls foreign flow execution."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        monkeypatch.setenv("FOREIGN_FLOW_ENABLED", "false")
        from config import Settings
        s = Settings()
        assert s.foreign_flow_enabled is False

    def test_fetch_flow_batch_returns_summary(self):
        """Test batch returns correct summary structure."""
        with patch("modules.foreign_flow.fetch_and_store") as mock_store, \
             patch("modules.foreign_flow.compute_flow_signals") as mock_sig:
            mock_store.return_value = {"status": "ok", "rows_saved": 1}
            mock_sig.return_value = {"signal_label": "INFLOW", "streak_days": 1}
            from modules.foreign_flow import fetch_flow_batch
            result = fetch_flow_batch(["VCB", "FPT"], "2026-04-16")
            assert result["status"] == "ok"
            assert result["success_count"] == 2
            assert result["failed_count"] == 0

    def test_batch_handles_individual_failures(self):
        """Test batch continues when individual symbols fail."""
        with patch("modules.foreign_flow.fetch_and_store") as mock_store, \
             patch("modules.foreign_flow.compute_flow_signals") as mock_sig:
            mock_store.side_effect = [
                {"status": "ok", "rows_saved": 1},
                {"status": "error", "error": "API timeout"},
            ]
            mock_sig.return_value = {"signal_label": "INFLOW", "streak_days": 1}
            from modules.foreign_flow import fetch_flow_batch
            result = fetch_flow_batch(["VCB", "FPT"], "2026-04-16")
            assert result["success_count"] == 1
            assert result["failed_count"] == 1
            assert result["status"] == "partial"

    def test_batch_all_fail(self):
        """Test batch returns failed status when all fail."""
        with patch("modules.foreign_flow.fetch_and_store", side_effect=Exception("boom")):
            from modules.foreign_flow import fetch_flow_batch
            result = fetch_flow_batch(["VCB"], "2026-04-16")
            assert result["status"] == "failed"
            assert result["failed_count"] == 1


# ---------------------------------------------------------------------------
# Config tests
# ---------------------------------------------------------------------------

class TestConfig:
    """Foreign flow config field tests."""

    def test_foreign_flow_enabled_default(self, monkeypatch):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        from config import Settings
        s = Settings()
        assert s.foreign_flow_enabled is True

    def test_foreign_flow_disabled_via_env(self, monkeypatch):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        monkeypatch.setenv("FOREIGN_FLOW_ENABLED", "false")
        from config import Settings
        s = Settings()
        assert s.foreign_flow_enabled is False


# ---------------------------------------------------------------------------
# Value conversion helpers
# ---------------------------------------------------------------------------

class TestHelpers:
    """Tests for _safe_int, _safe_float, _is_valid."""

    def test_safe_int_normal(self):
        from modules.foreign_flow import _safe_int
        assert _safe_int(42.0) == 42
        assert _safe_int(42) == 42

    def test_safe_int_nan(self):
        from modules.foreign_flow import _safe_int
        assert _safe_int(float("nan")) is None

    def test_safe_int_none(self):
        from modules.foreign_flow import _safe_int
        assert _safe_int(None) is None

    def test_safe_float_normal(self):
        from modules.foreign_flow import _safe_float
        assert _safe_float(3.14) == 3.14

    def test_safe_float_nan(self):
        from modules.foreign_flow import _safe_float
        assert _safe_float(float("nan")) is None

    def test_is_valid_true(self):
        from modules.foreign_flow import _is_valid
        assert _is_valid(42.0) is True

    def test_is_valid_nan(self):
        from modules.foreign_flow import _is_valid
        assert _is_valid(float("nan")) is False

    def test_is_valid_none(self):
        from modules.foreign_flow import _is_valid
        assert _is_valid(None) is False
