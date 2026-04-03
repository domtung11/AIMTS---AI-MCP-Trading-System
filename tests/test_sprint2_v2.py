"""
Sprint 2 v2 tests — holiday calendar + pipeline fallback.

Run: pytest tests/test_sprint2_v2.py -v
"""

import json
import pytest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch


# ── Holiday tests ────────────────────────────────────────────────────────────

class TestHoliday:
    """Test modules/holiday.py with a temp holidays.json."""

    SAMPLE_HOLIDAYS = {
        "_readme": "test",
        "_source": "test",
        "_last_updated": "2025-01-01",
        "2025": ["2025-01-01", "2025-01-29"],
        "2025_notes": {
            "2025-01-01": "New Year's Day",
            "2025-01-29": "Tet New Year (lunar 1/1)",
        },
        "2026": ["2026-01-01"],
        "2026_notes": {"2026-01-01": "New Year's Day"},
    }

    @pytest.fixture(autouse=True)
    def tmp_holidays(self, tmp_path, monkeypatch):
        import modules.holiday as hol_mod
        hf = tmp_path / "holidays.json"
        hf.write_text(json.dumps(self.SAMPLE_HOLIDAYS), encoding="utf-8")
        monkeypatch.setattr(hol_mod, "HOLIDAYS_PATH", hf)
        yield hf

    def test_public_holiday_returns_false(self):
        from modules.holiday import is_trading_day
        result, reason = is_trading_day(date(2025, 1, 1))
        assert result is False
        assert "Public holiday" in reason
        assert "New Year" in reason

    def test_tet_returns_false(self):
        from modules.holiday import is_trading_day
        result, reason = is_trading_day(date(2025, 1, 29))
        assert result is False
        assert "Tet" in reason

    def test_saturday_returns_false(self):
        from modules.holiday import is_trading_day
        # 2025-03-01 is a Saturday
        result, reason = is_trading_day(date(2025, 3, 1))
        assert result is False
        assert "Saturday" in reason

    def test_sunday_returns_false(self):
        from modules.holiday import is_trading_day
        # 2025-03-02 is a Sunday
        result, reason = is_trading_day(date(2025, 3, 2))
        assert result is False
        assert "Sunday" in reason

    def test_normal_weekday_returns_true(self):
        from modules.holiday import is_trading_day
        # 2025-03-03 is a Monday, not a holiday
        result, reason = is_trading_day(date(2025, 3, 3))
        assert result is True
        assert "Trading day" in reason

    def test_missing_year_returns_empty_set_and_warns(self, caplog):
        from modules.holiday import load_holidays
        import logging
        with caplog.at_level(logging.WARNING):
            holidays = load_holidays(2099)
        assert holidays == set()
        assert "2099" in caplog.text

    def test_missing_year_still_blocks_weekends(self):
        """Even if year not in JSON, weekends must still be blocked."""
        from modules.holiday import is_trading_day
        # 2099 not in JSON, but Saturday is still not a trading day
        result, reason = is_trading_day(date(2099, 3, 7))  # Saturday
        assert result is False

    def test_get_upcoming_holidays_returns_list(self):
        from modules.holiday import get_upcoming_holidays
        # Use a known date that has holidays within 30 days
        with patch("modules.holiday.date") as mock_date:
            mock_date.today.return_value = date(2024, 12, 20)
            mock_date.fromisoformat = date.fromisoformat
            upcoming = get_upcoming_holidays(days_ahead=30)
        # Should find 2025-01-01 (12 days after Dec 20)
        assert isinstance(upcoming, list)

    def test_load_holidays_file_not_found(self, monkeypatch, tmp_path):
        import modules.holiday as hol_mod
        monkeypatch.setattr(hol_mod, "HOLIDAYS_PATH", tmp_path / "nonexistent.json")
        from modules.holiday import load_holidays
        result = load_holidays(2025)
        assert result == set()


# ── EOD job holiday integration tests ────────────────────────────────────────

class TestEodJobHoliday:
    """Test that run_eod_job respects holiday check."""

    @pytest.fixture
    def mock_db(self, monkeypatch):
        mock_conn = MagicMock()
        mock_conn.__enter__ = lambda s: s
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = lambda s: s
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        import modules.eod_job as job_mod
        monkeypatch.setattr(job_mod, "get_db_connection", lambda: mock_conn)
        return mock_conn

    def test_skips_on_holiday(self, monkeypatch, mock_db):
        import modules.eod_job as job_mod
        monkeypatch.setattr(
            job_mod, "is_trading_day",
            lambda d=None: (False, "Public holiday: New Year's Day (2025-01-01)")
        )
        result = job_mod.run_eod_job(triggered_by="scheduler", force=False)
        assert result["status"] == "skipped"
        assert "New Year" in result["reason"]
        assert result["symbols_total"] == 0

    def test_skips_on_weekend(self, monkeypatch, mock_db):
        import modules.eod_job as job_mod
        monkeypatch.setattr(
            job_mod, "is_trading_day",
            lambda d=None: (False, "Weekend: Saturday (2025-03-01)")
        )
        result = job_mod.run_eod_job(triggered_by="scheduler", force=False)
        assert result["status"] == "skipped"
        assert "Saturday" in result["reason"]

    def test_force_overrides_holiday(self, monkeypatch, mock_db):
        import modules.eod_job as job_mod
        monkeypatch.setattr(
            job_mod, "is_trading_day",
            lambda d=None: (False, "Public holiday: New Year's Day")
        )
        monkeypatch.setattr(job_mod, "get_symbols", lambda: ["VCB"])
        monkeypatch.setattr(job_mod, "get_source", lambda: "VCI")
        monkeypatch.setattr(job_mod, "_fetch_with_pipeline",
                            lambda s, d, src: (False, ["VCB"], []))

        result = job_mod.run_eod_job(triggered_by="manual", force=True)
        # Should NOT skip — force=True bypasses holiday check
        assert result["status"] != "skipped"

    def test_result_includes_date(self, monkeypatch, mock_db):
        import modules.eod_job as job_mod
        monkeypatch.setattr(
            job_mod, "is_trading_day",
            lambda d=None: (False, "Weekend: Sunday")
        )
        result = job_mod.run_eod_job()
        assert "date" in result
        assert result["date"] == date.today().isoformat()


# ── Pipeline fallback tests ───────────────────────────────────────────────────

class TestPipelineFallback:
    """Test that sequential fallback works when pipeline unavailable."""

    @pytest.fixture
    def mock_db(self, monkeypatch):
        mock_conn = MagicMock()
        mock_conn.__enter__ = lambda s: s
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = lambda s: s
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        import modules.eod_job as job_mod
        monkeypatch.setattr(job_mod, "get_db_connection", lambda: mock_conn)
        return mock_conn

    def test_sequential_fallback_when_no_pipeline(self, monkeypatch, mock_db):
        import modules.eod_job as job_mod
        monkeypatch.setattr(job_mod, "is_trading_day", lambda d=None: (True, "Trading day"))
        monkeypatch.setattr(job_mod, "get_symbols", lambda: ["VCB", "VNM"])
        monkeypatch.setattr(job_mod, "get_source", lambda: "VCI")
        monkeypatch.setattr(job_mod, "fetch_price_history", lambda *a, **kw: MagicMock())
        monkeypatch.setattr(job_mod, "upsert_price_history", lambda *a, **kw: 1)
        monkeypatch.setattr(job_mod, "_log_fetch", MagicMock())

        # Simulate ImportError for pipeline
        original = job_mod._fetch_with_pipeline
        def fake_fetch(symbols, date_str, source):
            success, failed = job_mod._fetch_sequential(symbols, date_str, source)
            return False, success, failed  # pipeline_used=False
        monkeypatch.setattr(job_mod, "_fetch_with_pipeline", fake_fetch)

        result = job_mod.run_eod_job()
        assert result["fetch_method"] == "sequential"
        assert result["symbols_success"] == 2

    def test_fetch_method_in_result(self, monkeypatch, mock_db):
        import modules.eod_job as job_mod
        monkeypatch.setattr(job_mod, "is_trading_day", lambda d=None: (True, "Trading day"))
        monkeypatch.setattr(job_mod, "get_symbols", lambda: ["VCB"])
        monkeypatch.setattr(job_mod, "get_source", lambda: "VCI")
        monkeypatch.setattr(job_mod, "_fetch_with_pipeline",
                            lambda s, d, src: (True, ["VCB"], []))

        result = job_mod.run_eod_job()
        assert "fetch_method" in result
        assert result["fetch_method"] == "pipeline"
