"""Wrapper that launches TimesFM microservice + MCP server together.

Claude Desktop calls this instead of server.py directly.
The TimesFM service starts as a background subprocess with output
redirected to logs/timesfm.log — stdout stays clean for MCP STDIO.

If the TimesFM service is already running or the venv is missing,
the wrapper silently skips and proceeds with the MCP server only.
"""

import atexit
import os
import subprocess
import sys

import httpx

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
TIMESFM_DIR = os.path.join(PROJECT_DIR, "timesfm-service")
TIMESFM_VENV_PYTHON = os.path.join(TIMESFM_DIR, ".venv", "Scripts", "python.exe")
LOG_DIR = os.path.join(PROJECT_DIR, "logs")

_timesfm_proc = None
_log_file = None


# ---------------------------------------------------------------------------
# TimesFM lifecycle
# ---------------------------------------------------------------------------

def _is_timesfm_running() -> bool:
    """Check if the TimesFM service is already responding on port 8100."""
    try:
        resp = httpx.get("http://localhost:8100/health", timeout=2)
        return resp.status_code == 200
    except Exception:
        return False


def _start_timesfm():
    """Start TimesFM uvicorn as a background subprocess."""
    global _timesfm_proc, _log_file

    if _is_timesfm_running():
        return  # already running externally

    if not os.path.exists(TIMESFM_VENV_PYTHON):
        return  # venv not set up — skip silently

    os.makedirs(LOG_DIR, exist_ok=True)
    _log_file = open(os.path.join(LOG_DIR, "timesfm.log"), "a")

    _timesfm_proc = subprocess.Popen(
        [
            TIMESFM_VENV_PYTHON, "-m", "uvicorn", "main:app",
            "--host", "0.0.0.0", "--port", "8100",
        ],
        cwd=TIMESFM_DIR,
        stdout=_log_file,
        stderr=_log_file,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


def _cleanup():
    """Terminate the TimesFM subprocess on exit."""
    if _timesfm_proc and _timesfm_proc.poll() is None:
        _timesfm_proc.terminate()
        try:
            _timesfm_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _timesfm_proc.kill()
    if _log_file:
        _log_file.close()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    _start_timesfm()
    atexit.register(_cleanup)

    # Identical to server.py __main__ block
    from modules.auth import startup
    from server import mcp

    startup()
    mcp.run()
