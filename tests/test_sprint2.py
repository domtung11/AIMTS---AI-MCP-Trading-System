"""
Sprint 2 tests — watchlist + EOD job + scheduler_run.

Run: pytest tests/test_sprint2.py -v
"""

import json
import pytest
import tempfile
from pathlib import Path
from unittest.mock import patch, MagicMock, call
from datetime import date


# ── Watchlist tests ──────────────────────────────────────────────────────────

class TestWatchlist:
    """Test modules/watchlist.py with a temp JSON file."""

    @pytest.fixture(autouse=True)
    def tmp_watchlist(self, tmp_path, monkeypatch):
        """Redirect WATCHLIST_PATH to a temp file for every test."""
        import modules.watchlist as wl_mod
        temp_file = tmp_path / "watchlist.json"
        monkeypatch.setattr(wl_mod, "WATCHLIST_PATH", temp_file)
        yield temp_file

    def test_load_creates_default_if_missing(self):
        from modules.watchlist import load_watchlist
        data = load_watchlist()
        assert "symbols" in data
        assert isinstance(data["symbols"], list)

    def test_add_symbol(self):
        from modules.watchlist import add_symbol
        result = add_symbol("TCB")
        assert result["status"] == "added"
        assert "TCB" in result["watchlist"]

    def test_add_symbol_uppercase(self):
        from modules.watchlist import add_symbol
        result = add_symbol("tcb")
        assert "TCB" in result["watchlist"]

    def test_add_duplicate(self):
        from modules.watchlist import add_symbol
        add_symbol("VCB")
        result = add_symbol("VCB")
        assert result["status"] == "already_exists"
        assert result["watchlist"].count("VCB") == 1

    def test_remove_symbol(self):
        from modules.watchlist import add_symbol, remove_symbol
        add_symbol("HPG")
        result = remove_symbol("HPG")
        assert result["status"] == "removed"
        assert "HPG" not in result["watchlist"]

    def test_remove_nonexistent(self):
        from modules.watchlist import remove_symbol
        result = remove_symbol("DOESNOTEXIST")
        assert result["status"] == "not_found"

    def test_get_symbols_returns_list(self):
        from modules.watchlist import add_symbol, get_symbols
        add_symbol("VNM")
        add_symbol("FPT")
        symbols = get_symbols()
        assert "VNM" in symbols
        assert "FPT" in symbols

    def test_updated_at_refreshed_on_save(self):
        from modules.watchlist import add_symbol, load_watchlist
        add_symbol("VIC")
        data = load_watchlist()
        assert data["updated_at"] is not None


# ── EOD job tests ────────────────────────────────────────────────────────────

class TestEodJob:
    """Test modules/eod_job.py — mock all external I/O."""

    @pytest.fixture
    def mock_watchlist(self, monkeypatch, tmp_path):
        """Patch watchlist to return a fixed set of symbols."""
        import modules.eod_job as job_mod
        monkeypatch.setattr(job_mod, "get_symbols", lambda: ["VCB", "VNM"])
        monkeypatch.setattr(job_mod, "get_source", lambda: "VCI")

    @pytest.fixture
    def mock_db(self, monkeypatch):
        """Patch DB connection so no real Postgres is needed."""
        mock_conn = MagicMock()
        mock_conn.__enter__ = lambda s: s
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = lambda s: s
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        import modules.eod_job as job_mod
        monkeypatch.setattr(job_mod, "get_db_connection", lambda: mock_conn)
        return mock_conn

    def test_empty_watchlist_returns_skipped(self, monkeypatch, mock_db):
        import modules.eod_job as job_mod
        monkeypatch.setattr(job_mod, "get_symbols", lambda: [])
        monkeypatch.setattr(job_mod, "get_source", lambda: "VCI")

        result = job_mod.run_eod_job()
        assert result["status"] == "skipped"
        assert result["symbols_total"] == 0

    def test_all_success(self, mock_watchlist, mock_db, monkeypatch):
        import modules.eod_job as job_mod

        mock_df = MagicMock()
        monkeypatch.setattr(job_mod, "fetch_price_history", lambda *a, **kw: mock_df)
        monkeypatch.setattr(job_mod, "upsert_price_history", lambda *a, **kw: 1)
        monkeypatch.setattr(job_mod, "_log_fetch", MagicMock())

        result = job_mod.run_eod_job(triggered_by="manual", force=True)
        assert result["status"] == "success"
        assert result["symbols_success"] == 2
        assert result["symbols_failed"] == 0
        assert set(result["success"]) == {"VCB", "VNM"}

    def test_partial_failure(self, mock_watchlist, mock_db, monkeypatch):
        import modules.eod_job as job_mod

        def fetch_side_effect(symbol, *args, **kwargs):
            if symbol == "VNM":
                raise RuntimeError("API timeout")
            return MagicMock()

        monkeypatch.setattr(job_mod, "fetch_price_history", fetch_side_effect)
        monkeypatch.setattr(job_mod, "upsert_price_history", lambda *a, **kw: 1)
        monkeypatch.setattr(job_mod, "_log_fetch", MagicMock())

        result = job_mod.run_eod_job(force=True)
        assert result["status"] == "partial"
        assert result["symbols_success"] == 1
        assert result["symbols_failed"] == 1
        assert "VNM" in result["failed"]
        assert "VCB" in result["success"]

    def test_all_failed(self, mock_watchlist, mock_db, monkeypatch):
        import modules.eod_job as job_mod

        monkeypatch.setattr(
            job_mod, "fetch_price_history",
            lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("down"))
        )
        monkeypatch.setattr(job_mod, "_log_fetch", MagicMock())

        result = job_mod.run_eod_job(force=True)
        assert result["status"] == "failed"
        assert result["symbols_success"] == 0

    def test_result_contains_required_keys(self, mock_watchlist, mock_db, monkeypatch):
        import modules.eod_job as job_mod
        monkeypatch.setattr(job_mod, "fetch_price_history", lambda *a, **kw: MagicMock())
        monkeypatch.setattr(job_mod, "upsert_price_history", lambda *a, **kw: 1)
        monkeypatch.setattr(job_mod, "_log_fetch", MagicMock())

        result = job_mod.run_eod_job(force=True)
        required_keys = {
            "status", "date", "triggered_by",
            "symbols_total", "symbols_success", "symbols_failed",
            "success", "failed", "duration_ms",
        }
        assert required_keys.issubset(result.keys())

    def test_triggered_by_propagated(self, mock_watchlist, mock_db, monkeypatch):
        import modules.eod_job as job_mod
        monkeypatch.setattr(job_mod, "fetch_price_history", lambda *a, **kw: MagicMock())
        monkeypatch.setattr(job_mod, "upsert_price_history", lambda *a, **kw: 1)
        monkeypatch.setattr(job_mod, "_log_fetch", MagicMock())

        result = job_mod.run_eod_job(triggered_by="manual")
        assert result["triggered_by"] == "manual"

    def test_date_is_today(self, mock_watchlist, mock_db, monkeypatch):
        import modules.eod_job as job_mod
        monkeypatch.setattr(job_mod, "fetch_price_history", lambda *a, **kw: MagicMock())
        monkeypatch.setattr(job_mod, "upsert_price_history", lambda *a, **kw: 1)
        monkeypatch.setattr(job_mod, "_log_fetch", MagicMock())

        result = job_mod.run_eod_job()
        assert result["date"] == date.today().isoformat()
