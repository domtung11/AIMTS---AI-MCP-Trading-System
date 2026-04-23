"""Tests for modules/timesfm_launcher.py and its scheduler integration.

Covers:
  1. is_timesfm_running()  — health check
  2. start_timesfm()       — subprocess launch (venv present / missing / Popen error)
  3. ensure_timesfm_running() — the orchestrated check-start-wait helper
  4. scheduler.scheduled_warmup / scheduled_prediction wire-up
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import subprocess
from unittest.mock import MagicMock, patch

import pytest


# ---------------------------------------------------------------------------
# 1. is_timesfm_running()
# ---------------------------------------------------------------------------

class TestIsRunning:

    def test_returns_true_on_200(self):
        from modules import timesfm_launcher as tl
        mock_resp = MagicMock(status_code=200)
        with patch("modules.timesfm_launcher.httpx.get", return_value=mock_resp):
            assert tl.is_timesfm_running() is True

    def test_returns_false_on_non_200(self):
        from modules import timesfm_launcher as tl
        mock_resp = MagicMock(status_code=500)
        with patch("modules.timesfm_launcher.httpx.get", return_value=mock_resp):
            assert tl.is_timesfm_running() is False

    def test_returns_false_on_connect_error(self):
        from modules import timesfm_launcher as tl
        import httpx
        with patch("modules.timesfm_launcher.httpx.get",
                   side_effect=httpx.ConnectError("refused")):
            assert tl.is_timesfm_running() is False

    def test_returns_false_on_generic_exception(self):
        from modules import timesfm_launcher as tl
        with patch("modules.timesfm_launcher.httpx.get",
                   side_effect=RuntimeError("boom")):
            assert tl.is_timesfm_running() is False

    def test_uses_configured_service_url(self):
        """Health URL should come from settings.timesfm_service_url."""
        from modules import timesfm_launcher as tl
        mock_settings = MagicMock(timesfm_service_url="http://myhost:9999/")
        mock_resp = MagicMock(status_code=200)
        with patch("modules.timesfm_launcher.get_settings", return_value=mock_settings):
            with patch("modules.timesfm_launcher.httpx.get", return_value=mock_resp) as mock_get:
                tl.is_timesfm_running()
        called_url = mock_get.call_args[0][0]
        assert called_url == "http://myhost:9999/health"


# ---------------------------------------------------------------------------
# 2. start_timesfm()
# ---------------------------------------------------------------------------

class TestStartTimesFM:

    def test_returns_none_when_venv_missing(self):
        from modules import timesfm_launcher as tl
        with patch("modules.timesfm_launcher.os.path.exists", return_value=False):
            assert tl.start_timesfm() is None

    def test_returns_popen_when_venv_exists(self):
        from modules import timesfm_launcher as tl
        mock_proc = MagicMock(pid=12345)
        with patch("modules.timesfm_launcher.os.path.exists", return_value=True):
            with patch("modules.timesfm_launcher.os.makedirs"):
                with patch("modules.timesfm_launcher.open", MagicMock()):
                    with patch("modules.timesfm_launcher.subprocess.Popen",
                               return_value=mock_proc) as mock_popen:
                        result = tl.start_timesfm()
        assert result is mock_proc
        assert mock_popen.call_count == 1

    def test_uses_uvicorn_argv(self):
        from modules import timesfm_launcher as tl
        with patch("modules.timesfm_launcher.os.path.exists", return_value=True):
            with patch("modules.timesfm_launcher.os.makedirs"):
                with patch("modules.timesfm_launcher.open", MagicMock()):
                    with patch("modules.timesfm_launcher.subprocess.Popen") as mock_popen:
                        tl.start_timesfm()
        argv = mock_popen.call_args[0][0]
        assert "-m" in argv
        assert "uvicorn" in argv
        assert "main:app" in argv
        assert "8100" in argv

    def test_returns_none_when_popen_raises(self):
        from modules import timesfm_launcher as tl
        with patch("modules.timesfm_launcher.os.path.exists", return_value=True):
            with patch("modules.timesfm_launcher.os.makedirs"):
                with patch("modules.timesfm_launcher.open", MagicMock()):
                    with patch("modules.timesfm_launcher.subprocess.Popen",
                               side_effect=OSError("exec error")):
                        assert tl.start_timesfm() is None

    def test_returns_none_when_log_open_fails(self):
        from modules import timesfm_launcher as tl
        with patch("modules.timesfm_launcher.os.path.exists", return_value=True):
            with patch("modules.timesfm_launcher.os.makedirs"):
                with patch("modules.timesfm_launcher.open",
                           side_effect=PermissionError("locked")):
                    assert tl.start_timesfm() is None


# ---------------------------------------------------------------------------
# 3. ensure_timesfm_running()
# ---------------------------------------------------------------------------

class TestEnsureRunning:

    def test_returns_true_immediately_when_already_up(self):
        from modules import timesfm_launcher as tl
        with patch("modules.timesfm_launcher.is_timesfm_running", return_value=True):
            with patch("modules.timesfm_launcher.start_timesfm") as mock_start:
                assert tl.ensure_timesfm_running() is True
        mock_start.assert_not_called()

    def test_starts_subprocess_when_down(self):
        from modules import timesfm_launcher as tl
        mock_proc = MagicMock()
        # Down on first check, up on second check (simulating successful boot)
        with patch("modules.timesfm_launcher.is_timesfm_running",
                   side_effect=[False, True]):
            with patch("modules.timesfm_launcher.start_timesfm",
                       return_value=mock_proc) as mock_start:
                with patch("modules.timesfm_launcher.time.sleep"):
                    assert tl.ensure_timesfm_running() is True
        mock_start.assert_called_once()

    def test_returns_false_when_start_returns_none(self):
        from modules import timesfm_launcher as tl
        with patch("modules.timesfm_launcher.is_timesfm_running", return_value=False):
            with patch("modules.timesfm_launcher.start_timesfm", return_value=None):
                assert tl.ensure_timesfm_running() is False

    def test_returns_false_when_subprocess_exits_early(self):
        from modules import timesfm_launcher as tl
        # Child exited with code 1 before /health ever responded
        mock_proc = MagicMock()
        mock_proc.poll.return_value = 1
        mock_proc.returncode = 1
        with patch("modules.timesfm_launcher.is_timesfm_running", return_value=False):
            with patch("modules.timesfm_launcher.start_timesfm", return_value=mock_proc):
                with patch("modules.timesfm_launcher.time.sleep"):
                    assert tl.ensure_timesfm_running(wait_seconds=5) is False

    def test_returns_false_on_timeout(self):
        from modules import timesfm_launcher as tl
        mock_proc = MagicMock()
        mock_proc.poll.return_value = None  # still alive but not healthy
        # Simulate time.monotonic advancing past the deadline on 2nd call
        times = iter([0.0, 0.0, 100.0])  # start, loop check, post-deadline
        with patch("modules.timesfm_launcher.is_timesfm_running", return_value=False):
            with patch("modules.timesfm_launcher.start_timesfm", return_value=mock_proc):
                with patch("modules.timesfm_launcher.time.monotonic",
                           side_effect=lambda: next(times)):
                    with patch("modules.timesfm_launcher.time.sleep"):
                        assert tl.ensure_timesfm_running(wait_seconds=5) is False


# ---------------------------------------------------------------------------
# 4. scheduler wire-up
# ---------------------------------------------------------------------------

class TestSchedulerWireUp:

    def test_warmup_calls_ensure_when_timesfm_enabled(self):
        """scheduled_warmup should pre-flight TimesFM when enabled."""
        mock_settings = MagicMock(timesfm_enabled=True)
        with patch("modules.storage.get_cache_status", return_value={"has_data": True}):
            with patch("scheduler.get_settings", return_value=mock_settings):
                with patch("modules.timesfm_launcher.ensure_timesfm_running",
                           return_value=True) as mock_ensure:
                    from scheduler import scheduled_warmup
                    scheduled_warmup()
        mock_ensure.assert_called_once()

    def test_warmup_skips_preflight_when_timesfm_disabled(self):
        """scheduled_warmup should NOT pre-flight TimesFM when disabled."""
        mock_settings = MagicMock(timesfm_enabled=False)
        with patch("modules.storage.get_cache_status", return_value={"has_data": True}):
            with patch("scheduler.get_settings", return_value=mock_settings):
                with patch("modules.timesfm_launcher.ensure_timesfm_running") as mock_ensure:
                    from scheduler import scheduled_warmup
                    scheduled_warmup()
        mock_ensure.assert_not_called()

    def test_warmup_preflight_failure_is_non_critical(self):
        """scheduled_warmup must not raise if pre-flight errors."""
        mock_settings = MagicMock(timesfm_enabled=True)
        with patch("modules.storage.get_cache_status", return_value={"has_data": True}):
            with patch("scheduler.get_settings", return_value=mock_settings):
                with patch("modules.timesfm_launcher.ensure_timesfm_running",
                           side_effect=RuntimeError("explode")):
                    from scheduler import scheduled_warmup
                    try:
                        scheduled_warmup()
                    except Exception:
                        pytest.fail("scheduled_warmup must swallow pre-flight errors")

    def test_warmup_logs_warning_when_preflight_returns_false(self, caplog):
        import logging
        mock_settings = MagicMock(timesfm_enabled=True)
        with patch("modules.storage.get_cache_status", return_value={"has_data": True}):
            with patch("scheduler.get_settings", return_value=mock_settings):
                with patch("modules.timesfm_launcher.ensure_timesfm_running",
                           return_value=False):
                    with caplog.at_level(logging.WARNING, logger="scheduler"):
                        from scheduler import scheduled_warmup
                        scheduled_warmup()
        assert any("TimesFM pre-flight failed" in r.message for r in caplog.records)

    def test_prediction_calls_ensure_before_predict_batch(self):
        """scheduled_prediction should pre-flight TimesFM before calling predict_batch."""
        call_order = []

        def track_ensure(*_a, **_k):
            call_order.append("ensure")
            return True

        def track_predict(_syms):
            call_order.append("predict")
            return {"status": "ok", "success": 0, "failed": 0, "skipped": [], "duration_ms": 0}

        with patch("modules.timesfm_launcher.ensure_timesfm_running",
                   side_effect=track_ensure):
            with patch("modules.predictor.predict_batch", side_effect=track_predict):
                with patch("scheduler.get_symbols", return_value=["VCB"]):
                    from scheduler import scheduled_prediction
                    scheduled_prediction()
        assert call_order == ["ensure", "predict"]


# ---------------------------------------------------------------------------
# 5. scheduler.scheduled_timesfm_keepalive -- Fix 2 (interval-based, all week)
# ---------------------------------------------------------------------------

class TestTimesfmKeepalive:
    """Interval keepalive job that runs all week (incl. weekends) to
    keep TimesFM alive between scheduled Mon-Fri prediction windows."""

    def test_keepalive_calls_ensure_when_service_up(self):
        """Normal path: keepalive probes, service up, no respawn needed."""
        with patch("modules.timesfm_launcher.ensure_timesfm_running",
                   return_value=True) as mock_ensure:
            from scheduler import scheduled_timesfm_keepalive
            scheduled_timesfm_keepalive()
        mock_ensure.assert_called_once()

    def test_keepalive_non_critical_on_false(self, caplog):
        """ensure_timesfm_running returning False -> warning log, no raise."""
        import logging
        with patch("modules.timesfm_launcher.ensure_timesfm_running",
                   return_value=False):
            with caplog.at_level(logging.WARNING, logger="scheduler"):
                from scheduler import scheduled_timesfm_keepalive
                scheduled_timesfm_keepalive()
        assert any("TimesFM keepalive failed" in r.message for r in caplog.records)

    def test_keepalive_swallows_exceptions(self):
        """Exception from ensure_timesfm_running must not bubble -- scheduler keeps running."""
        with patch("modules.timesfm_launcher.ensure_timesfm_running",
                   side_effect=RuntimeError("boom")):
            from scheduler import scheduled_timesfm_keepalive
            try:
                scheduled_timesfm_keepalive()
            except Exception:
                pytest.fail("scheduled_timesfm_keepalive must swallow errors")
