"""TimesFM microservice launcher helpers.

Shared between:
  - start_with_timesfm.py (MCP server): launches TimesFM as a child subprocess
    so it dies when Claude Desktop closes.
  - scheduler.py (standalone): pre-flight check before prediction jobs, so the
    scheduler can bring TimesFM up itself when Claude Desktop is closed.

Separating these from start_with_timesfm.py prevents the 2026-04-21 incident
where the scheduler's 15:15 EOD and 15:20 prediction jobs hit a dead service
because Claude Desktop had been closed hours earlier.
"""

import logging
import os
import subprocess
import time
from typing import Optional

import httpx

from config import get_settings

logger = logging.getLogger(__name__)

# Project-relative paths (this file lives in modules/, project dir is the parent)
_MODULE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(_MODULE_DIR)
TIMESFM_DIR = os.path.join(PROJECT_DIR, "timesfm-service")
TIMESFM_VENV_PYTHON = os.path.join(TIMESFM_DIR, ".venv", "Scripts", "python.exe")
LOG_DIR = os.path.join(PROJECT_DIR, "logs")

HEALTH_TIMEOUT_SECONDS = 2.0
DEFAULT_BOOT_TIMEOUT_SECONDS = 90
DEFAULT_POLL_INTERVAL_SECONDS = 2.0


def _health_url() -> str:
    return f"{get_settings().timesfm_service_url.rstrip('/')}/health"


def is_timesfm_running() -> bool:
    """True if TimesFM /health returns 200 within HEALTH_TIMEOUT_SECONDS."""
    try:
        resp = httpx.get(_health_url(), timeout=HEALTH_TIMEOUT_SECONDS)
        return resp.status_code == 200
    except Exception:
        return False


def start_timesfm() -> Optional[subprocess.Popen]:
    """Launch TimesFM uvicorn as a detached subprocess.

    Returns the Popen handle, or None if the launch was skipped
    (venv missing or launch error).
    """
    if not os.path.exists(TIMESFM_VENV_PYTHON):
        logger.warning(
            "TimesFM venv not found at %s -- cannot start service", TIMESFM_VENV_PYTHON
        )
        return None

    os.makedirs(LOG_DIR, exist_ok=True)
    log_path = os.path.join(LOG_DIR, "timesfm.log")

    try:
        log_file = open(log_path, "a", encoding="utf-8")
    except Exception as exc:
        logger.warning("Cannot open %s for append: %s", log_path, exc)
        return None

    # CREATE_NO_WINDOW is Windows-only; fall back to 0 on other platforms
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    try:
        proc = subprocess.Popen(
            [
                TIMESFM_VENV_PYTHON, "-m", "uvicorn", "main:app",
                "--host", "0.0.0.0", "--port", "8100",
            ],
            cwd=TIMESFM_DIR,
            stdout=log_file,
            stderr=log_file,
            creationflags=creationflags,
        )
        logger.info("TimesFM subprocess started PID=%d", proc.pid)
        return proc
    except Exception as exc:
        logger.error("Failed to start TimesFM subprocess: %s", exc)
        log_file.close()
        return None


def ensure_timesfm_running(
    wait_seconds: int = DEFAULT_BOOT_TIMEOUT_SECONDS,
    poll_interval: float = DEFAULT_POLL_INTERVAL_SECONDS,
) -> bool:
    """Check service health; if down, start it and wait until /health returns 200.

    Returns True if the service is up by the time this function returns;
    False if the service could not be started or did not become healthy.

    Does NOT raise -- caller may log the False return and proceed.
    """
    if is_timesfm_running():
        logger.info("TimesFM already running")
        return True

    logger.info("TimesFM not reachable -- starting subprocess...")
    proc = start_timesfm()
    if proc is None:
        return False

    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        if is_timesfm_running():
            elapsed = wait_seconds - (deadline - time.monotonic())
            logger.info("TimesFM healthy after %.1fs", elapsed)
            return True
        if proc.poll() is not None:
            logger.error(
                "TimesFM subprocess exited with code %s before /health ready",
                proc.returncode,
            )
            return False
        time.sleep(poll_interval)

    logger.error("TimesFM did not report /health=ok within %ds", wait_seconds)
    return False
