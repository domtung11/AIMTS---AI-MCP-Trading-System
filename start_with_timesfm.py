"""Wrapper that launches TimesFM microservice + MCP server together.

Claude Desktop calls this instead of server.py directly.
The TimesFM service starts as a background subprocess with output
redirected to logs/timesfm.log -- stdout stays clean for MCP STDIO.

If the TimesFM service is already running or the venv is missing,
the wrapper silently skips and proceeds with the MCP server only.
"""

import atexit
import os
import subprocess
import sys

# Ensure project root is on sys.path so `modules.*` and `config` imports work
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from modules.timesfm_launcher import (
    is_timesfm_running,
    start_timesfm,
)

_timesfm_proc: subprocess.Popen | None = None


def _start_if_needed() -> None:
    """Launch TimesFM only if it isn't already responding on /health."""
    global _timesfm_proc

    if is_timesfm_running():
        return  # already running externally -- nothing to do

    _timesfm_proc = start_timesfm()


def _cleanup() -> None:
    """Terminate the TimesFM subprocess on exit (only if we started it)."""
    if _timesfm_proc and _timesfm_proc.poll() is None:
        _timesfm_proc.terminate()
        try:
            _timesfm_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _timesfm_proc.kill()


if __name__ == "__main__":
    _start_if_needed()
    atexit.register(_cleanup)

    # Identical to server.py __main__ block
    from modules.auth import startup
    from server import mcp

    startup()
    mcp.run()
