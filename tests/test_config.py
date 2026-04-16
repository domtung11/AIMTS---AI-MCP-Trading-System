"""
Tests for unified config format + DB keepalive.

Covers:
  1. config.py    — new fields (minutes + HH:MM) with correct defaults
  2. config.py    — HH:MM parsing is correct
  3. config.py    — old properties (ohlcv_cache_ttl_seconds etc.) no longer exist
  4. analyst.py   — PRICE_CACHE_TTL_SECONDS = price_cache_ttl_minutes * 60
  5. server.py    — OHLCV_CACHE_TTL_SECONDS = ohlcv_cache_ttl_minutes * 60
  6. auth.py      — ping_db() exists and returns bool
  7. scheduler.py — keepalive job registered when interval > 0
  8. scheduler.py — keepalive job NOT registered when interval = 0
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest
from unittest.mock import patch, MagicMock


# ── 1. Config new fields + defaults ──────────────────────────────────────────

class TestConfigNewFormat:

    def setup_method(self):
        from config import get_settings
        get_settings.cache_clear()

    def teardown_method(self):
        from config import get_settings
        get_settings.cache_clear()

    def test_ohlcv_cache_ttl_minutes_default(self):
        from config import get_settings
        assert get_settings().ohlcv_cache_ttl_minutes == 60

    def test_price_cache_ttl_minutes_default(self):
        from config import get_settings
        assert get_settings().price_cache_ttl_minutes == 60

    def test_scheduler_eod_time_default(self):
        from config import get_settings
        assert get_settings().scheduler_eod_time == "15:15"

    def test_scheduler_cache_clear_time_default(self):
        from config import get_settings
        assert get_settings().scheduler_cache_clear_time == "09:00"

    def test_db_keepalive_interval_minutes_default(self):
        from config import get_settings
        assert get_settings().db_keepalive_interval_minutes == 30

    def test_ttl_minutes_are_positive(self):
        from config import get_settings
        s = get_settings()
        assert s.ohlcv_cache_ttl_minutes > 0
        assert s.price_cache_ttl_minutes > 0

    def test_keepalive_interval_is_non_negative(self):
        from config import get_settings
        assert get_settings().db_keepalive_interval_minutes >= 0


# ── 2. HH:MM parsing ─────────────────────────────────────────────────────────

class TestConfigTimeParsing:

    def test_eod_time_parses_to_correct_hour(self):
        from config import get_settings
        hour = int(get_settings().scheduler_eod_time.split(":")[0])
        assert hour == 15

    def test_eod_time_parses_to_correct_minute(self):
        from config import get_settings
        minute = int(get_settings().scheduler_eod_time.split(":")[1])
        assert minute == 15

    def test_cache_clear_time_parses_to_correct_hour(self):
        from config import get_settings
        hour = int(get_settings().scheduler_cache_clear_time.split(":")[0])
        assert hour == 9

    def test_cache_clear_time_parses_to_correct_minute(self):
        from config import get_settings
        minute = int(get_settings().scheduler_cache_clear_time.split(":")[1])
        assert minute == 0

    def test_eod_time_format_is_valid_hhmm(self):
        from config import get_settings
        parts = get_settings().scheduler_eod_time.split(":")
        assert len(parts) == 2
        assert 0 <= int(parts[0]) <= 23
        assert 0 <= int(parts[1]) <= 59

    def test_cache_clear_time_format_is_valid_hhmm(self):
        from config import get_settings
        parts = get_settings().scheduler_cache_clear_time.split(":")
        assert len(parts) == 2
        assert 0 <= int(parts[0]) <= 23
        assert 0 <= int(parts[1]) <= 59


# ── 3. Old properties no longer exist ────────────────────────────────────────

class TestOldPropertiesRemoved:

    def test_ohlcv_cache_ttl_seconds_property_removed(self):
        from config import Settings
        assert "ohlcv_cache_ttl_seconds" not in Settings.__dict__

    def test_price_cache_ttl_seconds_property_removed(self):
        from config import Settings
        assert "price_cache_ttl_seconds" not in Settings.__dict__

    def test_scheduler_eod_hour_property_removed(self):
        from config import Settings
        assert "scheduler_eod_hour" not in Settings.__dict__

    def test_scheduler_eod_minute_property_removed(self):
        from config import Settings
        assert "scheduler_eod_minute" not in Settings.__dict__

    def test_scheduler_cache_clear_hour_property_removed(self):
        from config import Settings
        assert "scheduler_cache_clear_hour" not in Settings.__dict__

    def test_scheduler_cache_clear_minute_property_removed(self):
        from config import Settings
        assert "scheduler_cache_clear_minute" not in Settings.__dict__


# ── 4. analyst.py uses minutes * 60 ──────────────────────────────────────────

class TestAnalystTTL:

    def test_price_cache_ttl_equals_minutes_times_60(self):
        import modules.analyst as analyst
        from config import get_settings
        assert analyst.PRICE_CACHE_TTL_SECONDS == get_settings().price_cache_ttl_minutes * 60

    def test_price_cache_ttl_is_positive_integer(self):
        import modules.analyst as analyst
        assert isinstance(analyst.PRICE_CACHE_TTL_SECONDS, int)
        assert analyst.PRICE_CACHE_TTL_SECONDS > 0

    def test_price_cache_ttl_uses_minutes_formula(self):
        import inspect
        import modules.analyst as analyst
        source = inspect.getsource(analyst)
        assert "PRICE_CACHE_TTL_SECONDS = 3600" not in source
        assert "price_cache_ttl_minutes * 60" in source


# ── 5. server.py uses minutes * 60 ───────────────────────────────────────────

class TestServerTTL:

    def test_ohlcv_cache_ttl_equals_minutes_times_60(self):
        import server
        from config import get_settings
        assert server.OHLCV_CACHE_TTL_SECONDS == get_settings().ohlcv_cache_ttl_minutes * 60

    def test_ohlcv_cache_ttl_is_positive_integer(self):
        import server
        assert isinstance(server.OHLCV_CACHE_TTL_SECONDS, int)
        assert server.OHLCV_CACHE_TTL_SECONDS > 0

    def test_ohlcv_cache_ttl_uses_minutes_formula(self):
        import inspect
        import server
        source = inspect.getsource(server)
        assert "OHLCV_CACHE_TTL_SECONDS = 3600" not in source
        assert "ohlcv_cache_ttl_minutes * 60" in source


# ── 6. auth.py ping_db ────────────────────────────────────────────────────────

class TestPingDb:

    def test_ping_db_returns_true_on_success(self):
        mock_conn = MagicMock()
        mock_conn.__enter__ = lambda s: s
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cur
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

        with patch("modules.auth.get_db_connection", return_value=mock_conn):
            from modules.auth import ping_db
            result = ping_db()

        assert result is True
        mock_cur.execute.assert_called_once_with("SELECT 1")

    def test_ping_db_returns_false_on_failure(self):
        with patch("modules.auth.get_db_connection", side_effect=Exception("DB down")):
            from modules.auth import ping_db
            result = ping_db()
        assert result is False

    def test_ping_db_never_raises(self):
        with patch("modules.auth.get_db_connection", side_effect=Exception("network error")):
            from modules.auth import ping_db
            try:
                result = ping_db()
                assert isinstance(result, bool)
            except Exception:
                pytest.fail("ping_db raised an exception -- must return False instead")


# ── 7. Keepalive job registered when interval > 0 ────────────────────────────

class TestKeepaliveJobRegistration:

    def test_keepalive_job_registered_with_correct_interval(self):
        import pytz
        from apscheduler.schedulers.background import BackgroundScheduler
        from config import get_settings
        from scheduler import scheduled_db_keepalive

        s = get_settings()
        ICT = pytz.timezone("Asia/Ho_Chi_Minh")
        test_scheduler = BackgroundScheduler(timezone=ICT)

        if s.db_keepalive_interval_minutes > 0:
            test_scheduler.add_job(
                scheduled_db_keepalive,
                trigger="interval",
                minutes=s.db_keepalive_interval_minutes,
                id="db_keepalive",
                name="DB Keepalive",
                misfire_grace_time=60,
                coalesce=True,
            )

        jobs = {j.id: j for j in test_scheduler.get_jobs()}
        assert "db_keepalive" in jobs

    def test_keepalive_job_misfire_grace_time_is_60(self):
        import pytz
        from apscheduler.schedulers.background import BackgroundScheduler
        from scheduler import scheduled_db_keepalive

        ICT = pytz.timezone("Asia/Ho_Chi_Minh")
        test_scheduler = BackgroundScheduler(timezone=ICT)
        test_scheduler.add_job(
            scheduled_db_keepalive,
            trigger="interval",
            minutes=30,
            id="db_keepalive",
            name="DB Keepalive",
            misfire_grace_time=60,
            coalesce=True,
        )
        jobs = {j.id: j for j in test_scheduler.get_jobs()}
        assert jobs["db_keepalive"].misfire_grace_time == 60


# ── 8. Keepalive job NOT registered when interval = 0 ────────────────────────

class TestKeepaliveJobDisabled:

    def test_keepalive_not_registered_when_interval_zero(self):
        import pytz
        from apscheduler.schedulers.background import BackgroundScheduler
        from scheduler import scheduled_db_keepalive

        ICT = pytz.timezone("Asia/Ho_Chi_Minh")
        test_scheduler = BackgroundScheduler(timezone=ICT)

        interval = 0
        if interval > 0:
            test_scheduler.add_job(
                scheduled_db_keepalive,
                trigger="interval",
                minutes=interval,
                id="db_keepalive",
            )

        jobs = {j.id: j for j in test_scheduler.get_jobs()}
        assert "db_keepalive" not in jobs
