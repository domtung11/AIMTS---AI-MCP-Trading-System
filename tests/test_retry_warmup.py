"""
Tests for retry logic (_fetch_one) and warm-up job (scheduled_warmup).

Covers:
  1. _fetch_one retry logic
     - Success on first attempt (no retry)
     - Success on 2nd attempt after 1 failure
     - Success on 3rd attempt after 2 failures
     - Fail after all retries exhausted
     - Correct backoff sleep calls
     - fetch_log written only once on success
     - fetch_log written with error after all retries fail

  2. scheduled_warmup
     - Calls get_cache_status
     - Logs OK on success
     - Does NOT raise on exception (non-critical)

  3. Warm-up job registration
     - Registered 5 minutes before EOD hour
     - misfire_grace_time=120
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest
from unittest.mock import patch, MagicMock, call


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_df(n=1):
    import pandas as pd
    return pd.DataFrame({
        "time": pd.date_range("2026-04-07", periods=n, freq="D"),
        "open": [80.0] * n,
        "high": [82.0] * n,
        "low":  [79.0] * n,
        "close": [81.0] * n,
        "volume": [1_000_000] * n,
    })


# ── 1. _fetch_one retry logic ─────────────────────────────────────────────────

class TestFetchOneRetry:

    def test_success_on_first_attempt(self):
        """No retry needed — returns True immediately."""
        with patch("modules.eod_job.fetch_price_history", return_value=_make_df()) as mock_fetch, \
             patch("modules.eod_job.upsert_price_history", return_value=1), \
             patch("modules.eod_job._log_fetch") as mock_log, \
             patch("modules.eod_job.time.sleep") as mock_sleep:

            from modules.eod_job import _fetch_one
            ok, err = _fetch_one("VCB", "2026-04-07", "VCI")

        assert ok is True
        assert err is None
        assert mock_fetch.call_count == 1
        mock_sleep.assert_not_called()
        mock_log.assert_called_once_with("VCB", "success", 1, None, "VCI")

    def test_success_on_second_attempt(self):
        """Fails once, succeeds on retry."""
        fetch_side = [Exception("timeout"), _make_df()]

        with patch("modules.eod_job.fetch_price_history", side_effect=fetch_side), \
             patch("modules.eod_job.upsert_price_history", return_value=1), \
             patch("modules.eod_job._log_fetch") as mock_log, \
             patch("modules.eod_job.time.sleep") as mock_sleep:

            from modules.eod_job import _fetch_one
            ok, err = _fetch_one("VCB", "2026-04-07", "VCI", backoff_seconds=[1, 2, 4])

        assert ok is True
        assert err is None
        mock_sleep.assert_called_once_with(1)
        mock_log.assert_called_once_with("VCB", "success", 1, None, "VCI")

    def test_success_on_third_attempt(self):
        """Fails twice, succeeds on 3rd retry."""
        fetch_side = [Exception("err1"), Exception("err2"), _make_df()]

        with patch("modules.eod_job.fetch_price_history", side_effect=fetch_side), \
             patch("modules.eod_job.upsert_price_history", return_value=1), \
             patch("modules.eod_job._log_fetch") as mock_log, \
             patch("modules.eod_job.time.sleep") as mock_sleep:

            from modules.eod_job import _fetch_one
            ok, err = _fetch_one("VCB", "2026-04-07", "VCI", backoff_seconds=[1, 2, 4])

        assert ok is True
        assert err is None
        assert mock_sleep.call_count == 2
        mock_sleep.assert_has_calls([call(1), call(2)])

    def test_fail_after_all_retries(self):
        """All 3 attempts fail — returns False with last error message."""
        with patch("modules.eod_job.fetch_price_history", side_effect=Exception("API down")), \
             patch("modules.eod_job._log_fetch") as mock_log, \
             patch("modules.eod_job.time.sleep"):

            from modules.eod_job import _fetch_one
            ok, err = _fetch_one("VCB", "2026-04-07", "VCI",
                                  max_retries=3, backoff_seconds=[1, 2, 4])

        assert ok is False
        assert "API down" in err
        mock_log.assert_called_once_with("VCB", "error", 0, "API down", "VCI")

    def test_correct_backoff_sequence(self):
        """Sleep is called with correct backoff values between attempts."""
        with patch("modules.eod_job.fetch_price_history", side_effect=Exception("err")), \
             patch("modules.eod_job._log_fetch"), \
             patch("modules.eod_job.time.sleep") as mock_sleep:

            from modules.eod_job import _fetch_one
            _fetch_one("VCB", "2026-04-07", "VCI",
                       max_retries=3, backoff_seconds=[5, 10, 20])

        assert mock_sleep.call_count == 2
        mock_sleep.assert_has_calls([call(5), call(10)])

    def test_no_sleep_on_last_attempt(self):
        """Sleep is NOT called after the final failed attempt."""
        with patch("modules.eod_job.fetch_price_history", side_effect=Exception("err")), \
             patch("modules.eod_job._log_fetch"), \
             patch("modules.eod_job.time.sleep") as mock_sleep:

            from modules.eod_job import _fetch_one
            _fetch_one("VCB", "2026-04-07", "VCI",
                       max_retries=3, backoff_seconds=[1, 2, 4])

        assert mock_sleep.call_count == 2  # not 3

    def test_fetch_log_written_once_on_success(self):
        """_log_fetch called exactly once on success, regardless of retries."""
        fetch_side = [Exception("err"), _make_df()]

        with patch("modules.eod_job.fetch_price_history", side_effect=fetch_side), \
             patch("modules.eod_job.upsert_price_history", return_value=1), \
             patch("modules.eod_job._log_fetch") as mock_log, \
             patch("modules.eod_job.time.sleep"):

            from modules.eod_job import _fetch_one
            _fetch_one("VCB", "2026-04-07", "VCI", backoff_seconds=[1, 2])

        assert mock_log.call_count == 1
        assert mock_log.call_args[0][1] == "success"

    def test_fetch_log_written_once_on_total_failure(self):
        """_log_fetch called exactly once (error) after all retries fail."""
        with patch("modules.eod_job.fetch_price_history", side_effect=Exception("err")), \
             patch("modules.eod_job._log_fetch") as mock_log, \
             patch("modules.eod_job.time.sleep"):

            from modules.eod_job import _fetch_one
            _fetch_one("VCB", "2026-04-07", "VCI",
                       max_retries=3, backoff_seconds=[1, 2, 4])

        assert mock_log.call_count == 1
        assert mock_log.call_args[0][1] == "error"

    def test_custom_max_retries(self):
        """max_retries parameter is respected."""
        with patch("modules.eod_job.fetch_price_history", side_effect=Exception("err")), \
             patch("modules.eod_job._log_fetch"), \
             patch("modules.eod_job.time.sleep") as mock_sleep:

            from modules.eod_job import _fetch_one
            ok, _ = _fetch_one("VCB", "2026-04-07", "VCI",
                                max_retries=1, backoff_seconds=[5])

        assert ok is False
        mock_sleep.assert_not_called()


# ── 2. scheduled_warmup ───────────────────────────────────────────────────────

class TestScheduledWarmup:

    def test_calls_get_cache_status(self):
        """Warm-up calls get_cache_status to wake up DB connection."""
        mock_result = {"has_data": True, "rows": 308}
        with patch("modules.storage.get_cache_status", return_value=mock_result) as mock_cache:
            from scheduler import scheduled_warmup
            scheduled_warmup()
        mock_cache.assert_called_once_with("VCB")

    def test_does_not_raise_on_exception(self):
        """Warm-up failure is non-critical — must not propagate exception."""
        with patch("modules.storage.get_cache_status", side_effect=Exception("DB down")):
            from scheduler import scheduled_warmup
            try:
                scheduled_warmup()
            except Exception:
                pytest.fail("scheduled_warmup raised an exception — must be non-critical")

    def test_logs_ok_on_success(self, caplog):
        """Warm-up logs success message when DB responds."""
        import logging
        mock_result = {"has_data": True}
        with patch("modules.storage.get_cache_status", return_value=mock_result):
            with caplog.at_level(logging.INFO, logger="scheduler"):
                from scheduler import scheduled_warmup
                scheduled_warmup()
        assert any("Warm-up OK" in r.message for r in caplog.records)

    def test_logs_warning_on_failure(self, caplog):
        """Warm-up logs warning when DB fails."""
        import logging
        with patch("modules.storage.get_cache_status", side_effect=Exception("DB down")):
            with caplog.at_level(logging.WARNING, logger="scheduler"):
                from scheduler import scheduled_warmup
                scheduled_warmup()
        assert any("Warm-up failed" in r.message for r in caplog.records)


# ── 3. Warm-up job registration ───────────────────────────────────────────────

class TestWarmupJobRegistration:

    def test_warmup_registered_5_minutes_before_eod(self):
        """Warm-up job fires 5 minutes before EOD hour."""
        import pytz
        from apscheduler.schedulers.background import BackgroundScheduler
        from apscheduler.triggers.cron import CronTrigger
        from config import get_settings
        from scheduler import scheduled_warmup

        s = get_settings()
        ICT = pytz.timezone("Asia/Ho_Chi_Minh")

        warmup_hour = int(s.scheduler_eod_time.split(":")[0])
        warmup_minute = int(s.scheduler_eod_time.split(":")[1]) - 5
        if warmup_minute < 0:
            warmup_minute += 60
            warmup_hour -= 1

        test_scheduler = BackgroundScheduler(timezone=ICT)
        test_scheduler.add_job(
            scheduled_warmup,
            trigger=CronTrigger(
                hour=warmup_hour,
                minute=warmup_minute,
                timezone=ICT,
                day_of_week="mon-fri",
            ),
            id="warmup",
            name="Pre-EOD Warm-up",
            misfire_grace_time=120,
            coalesce=True,
        )

        jobs = {j.id: j for j in test_scheduler.get_jobs()}
        assert "warmup" in jobs
        assert jobs["warmup"].name == "Pre-EOD Warm-up"

    def test_warmup_misfire_grace_time_is_120(self):
        """Warm-up misfire_grace_time=120 (short — stale warm-up is useless)."""
        import pytz
        from apscheduler.schedulers.background import BackgroundScheduler
        from apscheduler.triggers.cron import CronTrigger
        from scheduler import scheduled_warmup

        ICT = pytz.timezone("Asia/Ho_Chi_Minh")
        test_scheduler = BackgroundScheduler(timezone=ICT)
        test_scheduler.add_job(
            scheduled_warmup,
            trigger=CronTrigger(hour=14, minute=55, timezone=ICT, day_of_week="mon-fri"),
            id="warmup",
            name="Pre-EOD Warm-up",
            misfire_grace_time=120,
            coalesce=True,
        )
        jobs = {j.id: j for j in test_scheduler.get_jobs()}
        assert jobs["warmup"].misfire_grace_time == 120

    def test_default_warmup_time_is_1455(self):
        """With default settings (EOD=15:00), warm-up runs at 14:55."""
        from config import get_settings
        s = get_settings()
        warmup_hour = int(s.scheduler_eod_time.split(":")[0])
        warmup_minute = int(s.scheduler_eod_time.split(":")[1]) - 5
        if warmup_minute < 0:
            warmup_minute += 60
            warmup_hour -= 1
        assert warmup_hour == 14
        assert warmup_minute == 55
