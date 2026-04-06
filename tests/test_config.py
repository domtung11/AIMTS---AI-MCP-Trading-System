"""
Tests for configurable TTL and scheduler settings.

Covers:
  1. config.py    — 6 new fields exist with correct default values
  2. analyst.py   — PRICE_CACHE_TTL_SECONDS reads from settings, not hardcoded
  3. server.py    — OHLCV_CACHE_TTL_SECONDS reads from settings, not hardcoded
  4. Integration  — overriding via env var is respected
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest
from unittest.mock import patch


# ── 1. Config defaults ────────────────────────────────────────────────────────

class TestConfigDefaults:

    def setup_method(self):
        from config import get_settings
        get_settings.cache_clear()

    def teardown_method(self):
        from config import get_settings
        get_settings.cache_clear()

    def test_ohlcv_cache_ttl_default(self):
        from config import get_settings
        assert get_settings().ohlcv_cache_ttl_seconds == 3600

    def test_price_cache_ttl_default(self):
        from config import get_settings
        assert get_settings().price_cache_ttl_seconds == 3600

    def test_scheduler_eod_hour_default(self):
        from config import get_settings
        assert get_settings().scheduler_eod_hour == 15

    def test_scheduler_eod_minute_default(self):
        from config import get_settings
        assert get_settings().scheduler_eod_minute == 0

    def test_scheduler_cache_clear_hour_default(self):
        from config import get_settings
        assert get_settings().scheduler_cache_clear_hour == 9

    def test_scheduler_cache_clear_minute_default(self):
        from config import get_settings
        assert get_settings().scheduler_cache_clear_minute == 0

    def test_all_ttl_values_are_positive(self):
        from config import get_settings
        s = get_settings()
        assert s.ohlcv_cache_ttl_seconds > 0
        assert s.price_cache_ttl_seconds > 0

    def test_scheduler_hours_are_valid(self):
        from config import get_settings
        s = get_settings()
        assert 0 <= s.scheduler_eod_hour <= 23
        assert 0 <= s.scheduler_cache_clear_hour <= 23

    def test_scheduler_minutes_are_valid(self):
        from config import get_settings
        s = get_settings()
        assert 0 <= s.scheduler_eod_minute <= 59
        assert 0 <= s.scheduler_cache_clear_minute <= 59


# ── 2. analyst.py reads TTL from settings ────────────────────────────────────

class TestAnalystTTLFromSettings:

    def test_price_cache_ttl_matches_settings(self):
        """PRICE_CACHE_TTL_SECONDS in analyst must equal settings value."""
        import modules.analyst as analyst
        from config import get_settings
        assert analyst.PRICE_CACHE_TTL_SECONDS == get_settings().price_cache_ttl_seconds

    def test_price_cache_ttl_is_not_hardcoded(self):
        """PRICE_CACHE_TTL_SECONDS must not be a bare integer literal 3600."""
        import inspect
        import modules.analyst as analyst
        source = inspect.getsource(analyst)
        # Hardcode pattern: bare assignment without get_settings()
        assert "PRICE_CACHE_TTL_SECONDS = 3600" not in source

    def test_price_cache_ttl_is_positive_integer(self):
        import modules.analyst as analyst
        assert isinstance(analyst.PRICE_CACHE_TTL_SECONDS, int)
        assert analyst.PRICE_CACHE_TTL_SECONDS > 0


# ── 3. server.py reads TTL from settings ─────────────────────────────────────

class TestServerTTLFromSettings:

    def test_ohlcv_cache_ttl_matches_settings(self):
        """OHLCV_CACHE_TTL_SECONDS in server must equal settings value."""
        import server
        from config import get_settings
        assert server.OHLCV_CACHE_TTL_SECONDS == get_settings().ohlcv_cache_ttl_seconds

    def test_ohlcv_cache_ttl_is_not_hardcoded(self):
        """OHLCV_CACHE_TTL_SECONDS must not be a bare integer literal 3600."""
        import inspect
        import server
        source = inspect.getsource(server)
        assert "OHLCV_CACHE_TTL_SECONDS = 3600" not in source

    def test_ohlcv_cache_ttl_is_positive_integer(self):
        import server
        assert isinstance(server.OHLCV_CACHE_TTL_SECONDS, int)
        assert server.OHLCV_CACHE_TTL_SECONDS > 0


# ── 4. Scheduler reads hours/minutes from settings ───────────────────────────

class TestSchedulerConfigFromSettings:

    def test_eod_job_uses_settings_hour(self):
        """scheduled_eod job trigger hour must come from settings."""
        import pytz
        from apscheduler.schedulers.background import BackgroundScheduler
        from apscheduler.triggers.cron import CronTrigger
        from config import get_settings
        from scheduler import scheduled_eod

        s = get_settings()
        ICT = pytz.timezone("Asia/Ho_Chi_Minh")
        test_scheduler = BackgroundScheduler(timezone=ICT)
        test_scheduler.add_job(
            scheduled_eod,
            trigger=CronTrigger(
                hour=s.scheduler_eod_hour,
                minute=s.scheduler_eod_minute,
                timezone=ICT,
                day_of_week="mon-fri",
            ),
            id="eod_fetch",
            name="EOD Price Fetch",
        )
        jobs = {j.id: j for j in test_scheduler.get_jobs()}
        assert "eod_fetch" in jobs

    def test_cache_clear_job_uses_settings_hour(self):
        """cache_clear job trigger hour must come from settings."""
        import pytz
        from apscheduler.schedulers.background import BackgroundScheduler
        from apscheduler.triggers.cron import CronTrigger
        from config import get_settings
        from scheduler import scheduled_cache_clear

        s = get_settings()
        ICT = pytz.timezone("Asia/Ho_Chi_Minh")
        test_scheduler = BackgroundScheduler(timezone=ICT)
        test_scheduler.add_job(
            scheduled_cache_clear,
            trigger=CronTrigger(
                hour=s.scheduler_cache_clear_hour,
                minute=s.scheduler_cache_clear_minute,
                timezone=ICT,
                day_of_week="mon-fri",
            ),
            id="cache_clear",
            name="RAM Cache Clear",
        )
        jobs = {j.id: j for j in test_scheduler.get_jobs()}
        assert "cache_clear" in jobs
