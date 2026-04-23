"""
Tests for Gap-fill and Symbol Onboarding features.

Covers:
  - modules/holiday.py  get_trading_days()
  - modules/storage.py  get_existing_price_dates()
  - modules/eod_job.py  _detect_gaps(), _fill_gaps()
  - server.py           _onboard_symbol(), add_to_watchlist onboarding

All external calls (vnstock API, DB) are mocked.
"""

import json
import pytest
import pandas as pd
from datetime import date, timedelta
from unittest.mock import MagicMock, patch, call


# ---------------------------------------------------------------------------
# get_trading_days tests
# ---------------------------------------------------------------------------

class TestGetTradingDays:
    """Tests for modules/holiday.py get_trading_days."""

    def test_excludes_weekends(self, monkeypatch):
        """Weekends (Sat/Sun) should not appear in trading days."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        # Mon Apr 13 to Sun Apr 19 2026 — Sat=18, Sun=19
        from modules.holiday import get_trading_days
        # Patch load_holidays to return empty set (no VN holidays)
        monkeypatch.setattr("modules.holiday.load_holidays", lambda y: set())
        start = date(2026, 4, 13)  # Monday
        end = date(2026, 4, 19)    # Sunday
        days = get_trading_days(start, end)
        assert len(days) == 5  # Mon-Fri only
        for d in days:
            assert d.weekday() < 5  # 0=Mon .. 4=Fri

    def test_excludes_holidays(self, monkeypatch):
        """Vietnamese public holidays should be excluded."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        from modules.holiday import get_trading_days
        # Apr 30 = Reunification Day (Thursday in 2026)
        monkeypatch.setattr(
            "modules.holiday.load_holidays",
            lambda y: {"2026-04-30"} if y == 2026 else set(),
        )
        start = date(2026, 4, 27)  # Monday
        end = date(2026, 5, 1)     # Friday
        days = get_trading_days(start, end)
        assert date(2026, 4, 30) not in days
        # Mon, Tue, Wed = 3 trading days (Thu=holiday, Fri=May 1 is also holiday)
        # Actually May 1 is also a holiday, so depends on mock
        # Our mock only returns Apr 30, so May 1 is treated as trading day
        assert date(2026, 4, 27) in days  # Monday
        assert date(2026, 4, 28) in days  # Tuesday

    def test_empty_range(self, monkeypatch):
        """Start after end returns empty list."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        from modules.holiday import get_trading_days
        monkeypatch.setattr("modules.holiday.load_holidays", lambda y: set())
        days = get_trading_days(date(2026, 4, 20), date(2026, 4, 19))
        assert days == []

    def test_single_trading_day(self, monkeypatch):
        """Single-day range that is a trading day."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        from modules.holiday import get_trading_days
        monkeypatch.setattr("modules.holiday.load_holidays", lambda y: set())
        monday = date(2026, 4, 13)
        days = get_trading_days(monday, monday)
        assert days == [monday]


# ---------------------------------------------------------------------------
# get_existing_price_dates tests
# ---------------------------------------------------------------------------

class TestGetExistingPriceDates:
    """Tests for modules/storage.py get_existing_price_dates."""

    @patch("modules.storage.get_db_connection")
    def test_returns_grouped_dates(self, mock_conn, monkeypatch):
        """Should group dates by symbol correctly."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        d1 = date(2026, 4, 14)
        d2 = date(2026, 4, 15)

        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = [
            {"symbol": "VCB", "trade_date": d1},
            {"symbol": "VCB", "trade_date": d2},
            {"symbol": "FPT", "trade_date": d1},
        ]
        mock_conn.return_value.__enter__ = lambda s: mock_conn.return_value
        mock_conn.return_value.__exit__ = lambda s, *a: None
        mock_conn.return_value.cursor.return_value.__enter__ = lambda s: mock_cursor
        mock_conn.return_value.cursor.return_value.__exit__ = lambda s, *a: None

        from modules.storage import get_existing_price_dates
        result = get_existing_price_dates(
            ["VCB", "FPT"], date(2026, 4, 10), date(2026, 4, 16)
        )

        assert result["VCB"] == {d1, d2}
        assert result["FPT"] == {d1}

    def test_empty_symbols_returns_empty(self, monkeypatch):
        """Empty symbols list should return empty dict without DB call."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        from modules.storage import get_existing_price_dates
        result = get_existing_price_dates([], date(2026, 4, 10), date(2026, 4, 16))
        assert result == {}


# ---------------------------------------------------------------------------
# _detect_gaps tests
# ---------------------------------------------------------------------------

class TestDetectGaps:
    """Tests for modules/eod_job.py _detect_gaps (last-row aware, cap 90d)."""

    @patch("modules.eod_job._get_last_price_date_per_symbol")
    @patch("modules.storage.get_existing_price_dates")
    @patch("modules.holiday.get_trading_days")
    def test_finds_missing_dates(self, mock_td, mock_existing, mock_last, monkeypatch):
        """Should return missing dates for symbols with gaps."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        d1 = date(2026, 4, 14)
        d2 = date(2026, 4, 15)
        d3 = date(2026, 4, 16)
        mock_td.return_value = [d1, d2, d3]
        mock_existing.return_value = {"VCB": {d1}}
        # VCB last row is d1; we expect d2+d3 to be detected as missing
        mock_last.return_value = {"VCB": d1}

        from modules.eod_job import _detect_gaps
        with patch("modules.eod_job.date") as mock_date:
            mock_date.today.return_value = date(2026, 4, 17)
            mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
            gaps = _detect_gaps(["VCB"])

        assert "VCB" in gaps
        assert d2 in gaps["VCB"]
        assert d3 in gaps["VCB"]
        assert d1 not in gaps["VCB"]

    @patch("modules.eod_job._get_last_price_date_per_symbol")
    @patch("modules.storage.get_existing_price_dates")
    @patch("modules.holiday.get_trading_days")
    def test_no_gaps(self, mock_td, mock_existing, mock_last, monkeypatch):
        """All dates present should return empty dict."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        d1 = date(2026, 4, 14)
        d2 = date(2026, 4, 15)
        mock_td.return_value = [d1, d2]
        mock_existing.return_value = {"VCB": {d1, d2}}
        # Symbol is up-to-date -> safety floor still scans last 7 days
        mock_last.return_value = {"VCB": d2}

        from modules.eod_job import _detect_gaps
        with patch("modules.eod_job.date") as mock_date:
            mock_date.today.return_value = date(2026, 4, 16)
            mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
            gaps = _detect_gaps(["VCB"])

        assert gaps == {}

    @patch("modules.eod_job._get_last_price_date_per_symbol")
    def test_empty_symbol_logs_warning_and_skips(self, mock_last, caplog, monkeypatch):
        """Symbol with NO rows in DB -> log warning, omit from result.

        Replaces old behaviour (all trading days as gaps) -- bootstrap.py
        is now the owner of initializing fresh symbols.
        """
        import logging as _log
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        mock_last.return_value = {}  # no rows for any symbol

        from modules.eod_job import _detect_gaps
        with patch("modules.eod_job.date") as mock_date:
            mock_date.today.return_value = date(2026, 4, 16)
            mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
            with caplog.at_level(_log.WARNING, logger="modules.eod_job"):
                gaps = _detect_gaps(["NEW_SYM"])

        assert "NEW_SYM" not in gaps
        assert any("no price_history rows" in rec.message for rec in caplog.records)


class TestDetectGapsLastDate:
    """Tests for outage-recovery behaviour in _detect_gaps (new in Sprint post-5b.5)."""

    @patch("modules.eod_job._get_last_price_date_per_symbol")
    @patch("modules.storage.get_existing_price_dates")
    @patch("modules.holiday.get_trading_days")
    def test_30_day_gap_fills_all_30(self, mock_td, mock_existing, mock_last, monkeypatch):
        """MAX(time)=30 days ago -> scan window covers the full 30 days (>7 old lookback)."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        today = date(2026, 4, 22)
        yesterday = today - timedelta(days=1)
        last = today - timedelta(days=31)
        # Simulated trading days in [last+1, yesterday] = 30 calendar days covering ~22 trading days
        expected_range = [yesterday - timedelta(days=i) for i in range(0, 30)]
        mock_td.return_value = expected_range
        mock_existing.return_value = {"VCB": set()}
        mock_last.return_value = {"VCB": last}

        from modules.eod_job import _detect_gaps
        with patch("modules.eod_job.date") as mock_date:
            mock_date.today.return_value = today
            mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
            gaps = _detect_gaps(["VCB"])

        # All mocked trading days should be flagged as missing
        assert "VCB" in gaps
        assert len(gaps["VCB"]) == len(expected_range)
        # Verify get_trading_days was called with start == last+1 (raw_start, below cap)
        call_args = mock_td.call_args_list[-1]
        start_arg = call_args[0][0]
        assert start_arg == last + timedelta(days=1)

    @patch("modules.eod_job._get_last_price_date_per_symbol")
    @patch("modules.storage.get_existing_price_dates")
    @patch("modules.holiday.get_trading_days")
    def test_120_day_gap_caps_at_90_and_logs_error(
        self, mock_td, mock_existing, mock_last, caplog, monkeypatch,
    ):
        """MAX(time)=120 days ago -> scan window capped at 90 days; ERROR logged."""
        import logging as _log
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        today = date(2026, 4, 22)
        yesterday = today - timedelta(days=1)
        last = today - timedelta(days=121)
        mock_td.return_value = [yesterday - timedelta(days=i) for i in range(0, 90)]
        mock_existing.return_value = {"VCB": set()}
        mock_last.return_value = {"VCB": last}

        from modules.eod_job import _detect_gaps, GAP_MAX_BACKFILL_DAYS
        with patch("modules.eod_job.date") as mock_date:
            mock_date.today.return_value = today
            mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
            with caplog.at_level(_log.ERROR, logger="modules.eod_job"):
                _detect_gaps(["VCB"])

        # ERROR message mentions the cap
        assert any(
            "capped at %d days" % GAP_MAX_BACKFILL_DAYS in rec.message
            for rec in caplog.records
        )
        # get_trading_days called with start == yesterday - (cap-1)
        call_args = mock_td.call_args_list[-1]
        start_arg = call_args[0][0]
        expected_start = yesterday - timedelta(days=GAP_MAX_BACKFILL_DAYS - 1)
        assert start_arg == expected_start

    @patch("modules.eod_job._get_last_price_date_per_symbol")
    @patch("modules.storage.get_existing_price_dates")
    @patch("modules.holiday.get_trading_days")
    def test_up_to_date_still_checks_7_day_floor(
        self, mock_td, mock_existing, mock_last, monkeypatch,
    ):
        """Symbol whose last_date == yesterday still scans the 7-day floor."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        today = date(2026, 4, 22)
        yesterday = today - timedelta(days=1)
        mock_td.return_value = []  # no trading days in scan (mocked empty)
        mock_existing.return_value = {"VCB": set()}
        mock_last.return_value = {"VCB": yesterday}

        from modules.eod_job import _detect_gaps, GAP_MIN_LOOKBACK_DAYS
        with patch("modules.eod_job.date") as mock_date:
            mock_date.today.return_value = today
            mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
            _detect_gaps(["VCB"])

        # get_trading_days called with start pulled back to the floor
        call_args = mock_td.call_args_list[-1]
        start_arg = call_args[0][0]
        expected_start = yesterday - timedelta(days=GAP_MIN_LOOKBACK_DAYS - 1)
        assert start_arg == expected_start


# ---------------------------------------------------------------------------
# _fill_gaps tests
# ---------------------------------------------------------------------------

class TestFillGaps:
    """Tests for modules/eod_job.py _fill_gaps."""

    @patch("modules.eod_job.upsert_price_history")
    @patch("modules.eod_job.fetch_price_history")
    def test_fetches_date_range(self, mock_fetch, mock_upsert, monkeypatch):
        """Should call fetch_price_history with oldest-to-newest gap dates."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        mock_fetch.return_value = pd.DataFrame({"close": [100]})
        mock_upsert.return_value = 2

        from modules.eod_job import _fill_gaps
        gaps = {"VCB": [date(2026, 4, 14), date(2026, 4, 15)]}
        # Patch config to disable FF so it doesn't try DB calls
        with patch("config.get_settings") as mock_cfg:
            mock_cfg.return_value = MagicMock(foreign_flow_enabled=False)
            result = _fill_gaps(gaps, "VCI")

        mock_fetch.assert_called_once_with("VCB", "2026-04-14", "2026-04-15", "VCI")
        assert result["filled"] == 1
        assert result["failed"] == 0

    @patch("modules.eod_job.upsert_price_history")
    @patch("modules.eod_job.fetch_price_history")
    def test_empty_gaps_noop(self, mock_fetch, mock_upsert, monkeypatch):
        """Empty gaps dict should make zero API calls."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        from modules.eod_job import _fill_gaps
        result = _fill_gaps({}, "VCI")
        mock_fetch.assert_not_called()
        assert result["filled"] == 0

    @patch("modules.foreign_flow.fetch_and_store")
    @patch("modules.eod_job.upsert_price_history")
    @patch("modules.eod_job.fetch_price_history")
    def test_includes_foreign_flow(self, mock_fetch, mock_upsert, mock_ff, monkeypatch):
        """Should also backfill foreign flow when enabled."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        mock_fetch.return_value = pd.DataFrame({"close": [100]})
        mock_upsert.return_value = 1
        mock_ff.return_value = {"rows_saved": 1, "status": "ok"}

        with patch("config.get_settings") as mock_cfg:
            mock_cfg.return_value = MagicMock(foreign_flow_enabled=True)
            from modules.eod_job import _fill_gaps
            gaps = {"VCB": [date(2026, 4, 14)]}
            _fill_gaps(gaps, "VCI")

        mock_ff.assert_called_once_with("VCB", "2026-04-14", "2026-04-14", "VCI")


# ---------------------------------------------------------------------------
# Foreign flow gap-fill tests (Sprint 6a.1 — fix for VCI publish-delay bug)
# ---------------------------------------------------------------------------

class TestDetectFfGaps:
    """Tests for modules/eod_job.py _detect_ff_gaps (foreign flow gap detection)."""

    @patch("modules.holiday.get_trading_days")
    def test_finds_missing_ff_dates(self, mock_td, monkeypatch):
        """Symbol missing some ff rows -> returns the missing dates only."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        d1 = date(2026, 4, 14)
        d2 = date(2026, 4, 15)
        d3 = date(2026, 4, 16)
        mock_td.return_value = [d1, d2, d3]

        # DB has only d1 for VCB
        mock_cur = MagicMock()
        mock_cur.fetchall.return_value = [{"symbol": "VCB", "flow_date": d1}]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        with patch("modules.eod_job.date") as mock_date, \
             patch("modules.auth.get_db_connection") as mock_get:
            mock_date.today.return_value = date(2026, 4, 17)
            mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
            mock_get.return_value.__enter__.return_value = mock_conn
            from modules.eod_job import _detect_ff_gaps
            gaps = _detect_ff_gaps(["VCB"])

        assert "VCB" in gaps
        assert d2 in gaps["VCB"]
        assert d3 in gaps["VCB"]
        assert d1 not in gaps["VCB"]

    @patch("modules.holiday.get_trading_days")
    def test_no_ff_gaps(self, mock_td, monkeypatch):
        """All trading days present in DB -> empty dict."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        d1 = date(2026, 4, 14)
        d2 = date(2026, 4, 15)
        mock_td.return_value = [d1, d2]

        mock_cur = MagicMock()
        mock_cur.fetchall.return_value = [
            {"symbol": "VCB", "flow_date": d1},
            {"symbol": "VCB", "flow_date": d2},
        ]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        with patch("modules.eod_job.date") as mock_date, \
             patch("modules.auth.get_db_connection") as mock_get:
            mock_date.today.return_value = date(2026, 4, 16)
            mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
            mock_get.return_value.__enter__.return_value = mock_conn
            from modules.eod_job import _detect_ff_gaps
            gaps = _detect_ff_gaps(["VCB"])

        assert gaps == {}

    @patch("modules.holiday.get_trading_days")
    def test_db_failure_returns_empty(self, mock_td, monkeypatch):
        """If the DB query blows up, return {} and don't crash the caller."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        mock_td.return_value = [date(2026, 4, 15)]
        with patch("modules.eod_job.date") as mock_date, \
             patch("modules.auth.get_db_connection", side_effect=Exception("DB down")):
            mock_date.today.return_value = date(2026, 4, 16)
            mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
            from modules.eod_job import _detect_ff_gaps
            gaps = _detect_ff_gaps(["VCB"])
        assert gaps == {}


class TestFillFfGaps:
    """Tests for modules/eod_job.py _fill_ff_gaps (foreign flow backfill)."""

    @patch("modules.foreign_flow.compute_flow_signals")
    @patch("modules.foreign_flow.fetch_and_store")
    def test_fills_missing_dates(self, mock_store, mock_sig, monkeypatch):
        """Calls fetch_and_store on min..max range and recomputes signals."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        mock_store.return_value = {"symbol": "VCB", "rows_saved": 2, "status": "ok"}
        mock_sig.return_value = {"signal_label": "INFLOW", "streak_days": 1}

        from modules.eod_job import _fill_ff_gaps
        gaps = {"VCB": [date(2026, 4, 16), date(2026, 4, 17)]}
        result = _fill_ff_gaps(gaps, "VCI")

        mock_store.assert_called_once_with("VCB", "2026-04-16", "2026-04-17", "VCI")
        # compute_flow_signals called once per missing date
        assert mock_sig.call_count == 2
        assert result["filled"] == 1
        assert result["failed"] == 0
        assert result["details"][0]["status"] == "ok"
        assert result["details"][0]["rows"] == 2

    @patch("modules.foreign_flow.compute_flow_signals")
    @patch("modules.foreign_flow.fetch_and_store")
    def test_api_still_empty_not_counted_as_failure(self, mock_store, mock_sig, monkeypatch):
        """API returns no_data -> don't recompute, status recorded, not counted
        as failure (upstream may publish later)."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        mock_store.return_value = {"symbol": "VCB", "rows_saved": 0, "status": "no_data"}

        from modules.eod_job import _fill_ff_gaps
        gaps = {"VCB": [date(2026, 4, 20)]}
        result = _fill_ff_gaps(gaps, "VCI")

        mock_sig.assert_not_called()
        assert result["filled"] == 0
        assert result["failed"] == 0
        assert result["details"][0]["status"] == "no_data"

    @patch("modules.foreign_flow.fetch_and_store", side_effect=Exception("DB crash"))
    def test_exception_logged_and_counted(self, mock_store, monkeypatch):
        """Exception from fetch_and_store -> failed count + detail captured,
        no crash propagated."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        from modules.eod_job import _fill_ff_gaps
        gaps = {"VCB": [date(2026, 4, 16)]}
        result = _fill_ff_gaps(gaps, "VCI")

        assert result["filled"] == 0
        assert result["failed"] == 1
        assert result["details"][0]["status"] == "error"
        assert "DB crash" in result["details"][0]["error"]


# ---------------------------------------------------------------------------
# Onboarding tests
# ---------------------------------------------------------------------------

class TestOnboarding:
    """Tests for server.py _onboard_symbol and add_to_watchlist."""

    @patch("modules.storage.get_cache_status")
    @patch("modules.analyst.compute_signals")
    @patch("modules.storage.upsert_price_history")
    @patch("modules.fetcher.fetch_price_history")
    def test_onboard_fetches_3_years(
        self, mock_fetch, mock_upsert, mock_sig, mock_cache, monkeypatch,
    ):
        """Onboarding should fetch ~1100 days of price history."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        # Empty DB -> below threshold -> fetch path engages
        mock_cache.return_value = {"rows": 0, "has_data": False}
        mock_fetch.return_value = pd.DataFrame({"close": [100] * 750})
        mock_upsert.return_value = 750
        mock_sig.return_value = {"summary": "RSI=50 MACD=0"}

        # Import server BEFORE entering the patched-config block so that
        # server.OHLCV_CACHE_TTL_SECONDS (computed at module import time)
        # sees the real config, not the MagicMock. Otherwise this test
        # pollutes server for downstream tests like test_config.TestServerTTL.
        from server import _onboard_symbol

        # Disable FF + volume to avoid DB calls
        with patch("config.get_settings") as mock_cfg:
            mock_cfg.return_value = MagicMock(
                foreign_flow_enabled=False, volume_confirm_enabled=False
            )
            result = _onboard_symbol("VCB")

        assert result["price_rows"] == 750
        # Verify the start date is ~1100 days ago
        call_args = mock_fetch.call_args
        start_str = call_args[0][1]  # second positional arg
        start_date = date.fromisoformat(start_str)
        today = date.today()
        diff = (today - start_date).days
        assert 1095 <= diff <= 1105  # ~1100 days

    @patch("server.add_symbol")
    def test_add_to_watchlist_triggers_onboard(self, mock_add, monkeypatch):
        """Onboarding should run only when status == 'added'."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        # Case 1: new symbol
        mock_add.return_value = {"status": "added", "symbol": "NEW", "watchlist": ["NEW"]}

        with patch("server._onboard_symbol") as mock_onboard:
            mock_onboard.return_value = {"symbol": "NEW", "price_rows": 100, "ff_rows": 10, "signals": "ok"}
            from server import add_to_watchlist
            result = json.loads(add_to_watchlist("NEW"))
            assert "onboarding" in result
            mock_onboard.assert_called_once_with("NEW", include_predictions=False)

    @patch("server.add_symbol")
    def test_add_to_watchlist_skips_onboard_for_existing(self, mock_add, monkeypatch):
        """Onboarding should NOT run when symbol already exists."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        mock_add.return_value = {"status": "already_exists", "symbol": "VCB", "watchlist": ["VCB"]}

        with patch("server._onboard_symbol") as mock_onboard:
            from server import add_to_watchlist
            result = json.loads(add_to_watchlist("VCB"))
            assert "onboarding" not in result
            mock_onboard.assert_not_called()
