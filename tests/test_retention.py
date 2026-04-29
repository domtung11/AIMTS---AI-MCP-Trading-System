"""Tests for modules/retention.py — weekly DB retention prune.

Covers:
  - RETENTION_DAYS / RETENTION_COLUMN dict consistency
  - prune_old_rows() disabled state (RETENTION_ENABLED=false)
  - prune_old_rows() happy path: 6 DELETEs, total_deleted summed, status=ok
  - prune_old_rows() partial: one table errors, others succeed -> status=partial
  - prune_old_rows() all-failed: status=error
  - SQL shape per table (correct column + INTERVAL clause)
"""

from unittest.mock import MagicMock

import pytest

from modules.retention import (
    RETENTION_DAYS,
    RETENTION_COLUMN,
)


# ---------------------------------------------------------------------------
# Mock DB plumbing
# ---------------------------------------------------------------------------

class _MockCursor:
    """Tracks every cur.execute() call and returns a per-table rowcount.

    Use ``rowcounts={'signals': 10, ...}`` to map table name -> deleted rows.
    Tables not in the dict (or unmatched SQL) get rowcount=0.
    """

    def __init__(self, rowcounts=None, errors=None):
        self.executed_sql: list[str] = []
        self.rowcount = 0
        self._rowcounts = rowcounts or {}
        self._errors = errors or {}  # table -> Exception to raise

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.executed_sql.append(sql)
        # If this table is configured to error, raise it
        for table, exc in self._errors.items():
            if f"DELETE FROM {table} " in sql:
                raise exc
        # Otherwise look up rowcount
        for table, count in self._rowcounts.items():
            if f"DELETE FROM {table} " in sql:
                self.rowcount = count
                return
        self.rowcount = 0


class _MockConn:
    def __init__(self, cursor: _MockCursor):
        self._cursor = cursor
        self.commits = 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self):
        return self._cursor

    def commit(self):
        self.commits += 1


def _patch_db(monkeypatch, rowcounts=None, errors=None):
    """Patch modules.retention.get_db_connection to return a mock."""
    cursor = _MockCursor(rowcounts=rowcounts, errors=errors)
    conn = _MockConn(cursor)
    monkeypatch.setattr("modules.retention.get_db_connection", lambda: conn)
    return cursor, conn


def _patch_settings(monkeypatch, retention_enabled=True):
    mock_settings = MagicMock()
    mock_settings.retention_enabled = retention_enabled
    monkeypatch.setattr("modules.retention.get_settings", lambda: mock_settings)
    return mock_settings


# ---------------------------------------------------------------------------
# Constant invariants
# ---------------------------------------------------------------------------

class TestConstants:
    """Sanity checks on RETENTION_DAYS / RETENTION_COLUMN."""

    def test_retention_days_keys_match_columns(self):
        """Every table in RETENTION_DAYS must also have a column mapping."""
        assert set(RETENTION_DAYS.keys()) == set(RETENTION_COLUMN.keys())

    def test_retention_days_values_are_positive_int(self):
        for table, days in RETENTION_DAYS.items():
            assert isinstance(days, int), f"{table}: days is not int"
            assert days > 0, f"{table}: days must be > 0"

    def test_retention_column_values_are_strings(self):
        for table, column in RETENTION_COLUMN.items():
            assert isinstance(column, str)
            assert column  # non-empty

    def test_price_history_not_pruned(self):
        """price_history is intentionally excluded -- TimesFM uses ~3y lookback."""
        assert "price_history" not in RETENTION_DAYS

    def test_news_articles_not_pruned(self):
        """news_articles has its own retention via news.NEWS_RETENTION_DAYS."""
        assert "news_articles" not in RETENTION_DAYS

    def test_conservative_profile_values(self):
        """Conservative profile chosen 2026-04-28: 5y for derived, 1y for logs."""
        assert RETENTION_DAYS["signals"] == 1825
        assert RETENTION_DAYS["predictions"] == 1825
        assert RETENTION_DAYS["foreign_flow"] == 1825
        assert RETENTION_DAYS["volume_signals"] == 1825
        assert RETENTION_DAYS["fetch_log"] == 365
        assert RETENTION_DAYS["scheduler_run"] == 365


# ---------------------------------------------------------------------------
# prune_old_rows behaviour
# ---------------------------------------------------------------------------

class TestPruneDisabled:
    def test_returns_disabled_status(self, monkeypatch):
        _patch_settings(monkeypatch, retention_enabled=False)
        # If we touched the DB this would explode -- prove we don't
        def _no_db():
            raise AssertionError("get_db_connection must not be called when disabled")
        monkeypatch.setattr("modules.retention.get_db_connection", _no_db)
        from modules.retention import prune_old_rows
        result = prune_old_rows()
        assert result["status"] == "disabled"
        assert "RETENTION_ENABLED" in result["reason"]
        assert result["total_deleted"] == 0
        assert result["tables"] == {}


class TestPruneHappyPath:
    """All tables succeed -> status='ok', total_deleted = sum of per-table."""

    def test_runs_one_delete_per_table(self, monkeypatch):
        _patch_settings(monkeypatch)
        rowcounts = {
            "signals": 10,
            "predictions": 5,
            "foreign_flow": 3,
            "volume_signals": 2,
            "fetch_log": 100,
            "scheduler_run": 50,
        }
        cursor, conn = _patch_db(monkeypatch, rowcounts=rowcounts)
        from modules.retention import prune_old_rows
        result = prune_old_rows()
        assert result["status"] == "ok"
        assert result["total_deleted"] == 170
        assert len(cursor.executed_sql) == 6
        assert conn.commits == 6  # one commit per table

    def test_per_table_summary(self, monkeypatch):
        _patch_settings(monkeypatch)
        _patch_db(monkeypatch, rowcounts={"signals": 42})
        from modules.retention import prune_old_rows
        result = prune_old_rows()
        assert result["tables"]["signals"]["deleted"] == 42
        assert result["tables"]["signals"]["status"] == "ok"
        assert result["tables"]["signals"]["retention_days"] == RETENTION_DAYS["signals"]

    def test_zero_deletes_still_ok(self, monkeypatch):
        """No rows to prune -> total_deleted=0 but status still 'ok'."""
        _patch_settings(monkeypatch)
        _patch_db(monkeypatch, rowcounts={})  # all return 0
        from modules.retention import prune_old_rows
        result = prune_old_rows()
        assert result["status"] == "ok"
        assert result["total_deleted"] == 0

    def test_result_schema(self, monkeypatch):
        _patch_settings(monkeypatch)
        _patch_db(monkeypatch, rowcounts={})
        from modules.retention import prune_old_rows
        result = prune_old_rows()
        for key in ("status", "started_at", "duration_ms", "tables", "total_deleted"):
            assert key in result, f"result missing key: {key}"
        assert isinstance(result["started_at"], str)
        assert isinstance(result["duration_ms"], int)
        assert result["duration_ms"] >= 0


class TestPruneErrors:
    """Per-table errors must not stop the loop or raise out."""

    def test_one_table_fails_others_continue(self, monkeypatch):
        _patch_settings(monkeypatch)
        # signals errors; everything else succeeds with 5 rows each
        cursor, conn = _patch_db(
            monkeypatch,
            rowcounts={
                "predictions": 5, "foreign_flow": 5, "volume_signals": 5,
                "fetch_log": 5, "scheduler_run": 5,
            },
            errors={"signals": RuntimeError("permission denied")},
        )
        from modules.retention import prune_old_rows
        result = prune_old_rows()
        assert result["status"] == "partial"
        # signals execute() raised, so commit was NOT called for it
        # Other 5 tables each had a successful execute + commit
        assert conn.commits == 5
        assert result["tables"]["signals"]["status"] == "error"
        assert "permission denied" in result["tables"]["signals"]["reason"]
        assert result["tables"]["predictions"]["status"] == "ok"
        assert result["total_deleted"] == 25  # 5 successful tables * 5 rows

    def test_all_tables_fail(self, monkeypatch):
        _patch_settings(monkeypatch)
        boom = RuntimeError("DB unreachable")
        errors = {table: boom for table in RETENTION_DAYS}
        _patch_db(monkeypatch, errors=errors)
        from modules.retention import prune_old_rows
        result = prune_old_rows()
        assert result["status"] == "error"
        assert result["total_deleted"] == 0
        for table in RETENTION_DAYS:
            assert result["tables"][table]["status"] == "error"

    def test_does_not_raise_on_db_error(self, monkeypatch):
        """prune_old_rows must never propagate exceptions."""
        _patch_settings(monkeypatch)
        boom = RuntimeError("boom")
        _patch_db(monkeypatch, errors={t: boom for t in RETENTION_DAYS})
        from modules.retention import prune_old_rows
        # Must NOT raise
        result = prune_old_rows()
        assert result["status"] == "error"


# ---------------------------------------------------------------------------
# SQL shape per table
# ---------------------------------------------------------------------------

class TestSqlShape:
    """Verify each DELETE statement uses the correct table + column."""

    def test_signals_uses_signal_date(self, monkeypatch):
        _patch_settings(monkeypatch)
        cursor, _ = _patch_db(monkeypatch, rowcounts={})
        from modules.retention import prune_old_rows
        prune_old_rows()
        signals_sql = next(s for s in cursor.executed_sql if "DELETE FROM signals " in s)
        assert "signal_date <" in signals_sql
        assert "INTERVAL '1825 days'" in signals_sql

    def test_predictions_uses_prediction_date(self, monkeypatch):
        _patch_settings(monkeypatch)
        cursor, _ = _patch_db(monkeypatch, rowcounts={})
        from modules.retention import prune_old_rows
        prune_old_rows()
        sql = next(s for s in cursor.executed_sql if "DELETE FROM predictions " in s)
        assert "prediction_date <" in sql
        assert "INTERVAL '1825 days'" in sql

    def test_foreign_flow_uses_flow_date(self, monkeypatch):
        _patch_settings(monkeypatch)
        cursor, _ = _patch_db(monkeypatch, rowcounts={})
        from modules.retention import prune_old_rows
        prune_old_rows()
        sql = next(s for s in cursor.executed_sql if "DELETE FROM foreign_flow " in s)
        assert "flow_date <" in sql

    def test_volume_signals_uses_signal_date(self, monkeypatch):
        _patch_settings(monkeypatch)
        cursor, _ = _patch_db(monkeypatch, rowcounts={})
        from modules.retention import prune_old_rows
        prune_old_rows()
        sql = next(s for s in cursor.executed_sql if "DELETE FROM volume_signals " in s)
        assert "signal_date <" in sql

    def test_fetch_log_uses_fetched_at(self, monkeypatch):
        _patch_settings(monkeypatch)
        cursor, _ = _patch_db(monkeypatch, rowcounts={})
        from modules.retention import prune_old_rows
        prune_old_rows()
        sql = next(s for s in cursor.executed_sql if "DELETE FROM fetch_log " in s)
        assert "fetched_at <" in sql
        assert "INTERVAL '365 days'" in sql

    def test_scheduler_run_uses_run_at(self, monkeypatch):
        _patch_settings(monkeypatch)
        cursor, _ = _patch_db(monkeypatch, rowcounts={})
        from modules.retention import prune_old_rows
        prune_old_rows()
        sql = next(s for s in cursor.executed_sql if "DELETE FROM scheduler_run " in s)
        assert "run_at <" in sql
        assert "INTERVAL '365 days'" in sql

    def test_all_sql_uses_current_date_minus_interval(self, monkeypatch):
        """Every DELETE must use the CURRENT_DATE - INTERVAL '<N> days' pattern."""
        _patch_settings(monkeypatch)
        cursor, _ = _patch_db(monkeypatch, rowcounts={})
        from modules.retention import prune_old_rows
        prune_old_rows()
        assert len(cursor.executed_sql) == 6
        for sql in cursor.executed_sql:
            assert "CURRENT_DATE - INTERVAL" in sql, sql

    def test_no_sql_targets_price_history(self, monkeypatch):
        """price_history is intentionally never touched."""
        _patch_settings(monkeypatch)
        cursor, _ = _patch_db(monkeypatch, rowcounts={})
        from modules.retention import prune_old_rows
        prune_old_rows()
        for sql in cursor.executed_sql:
            assert "DELETE FROM price_history " not in sql

    def test_no_sql_targets_news_articles(self, monkeypatch):
        """news_articles has its own retention via the news module."""
        _patch_settings(monkeypatch)
        cursor, _ = _patch_db(monkeypatch, rowcounts={})
        from modules.retention import prune_old_rows
        prune_old_rows()
        for sql in cursor.executed_sql:
            assert "DELETE FROM news_articles " not in sql


# ---------------------------------------------------------------------------
# Config field
# ---------------------------------------------------------------------------

class TestConfig:
    def test_retention_enabled_default_true(self, monkeypatch):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        from config import Settings
        s = Settings()
        assert s.retention_enabled is True

    def test_retention_enabled_override_false(self, monkeypatch):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        monkeypatch.setenv("RETENTION_ENABLED", "false")
        from config import Settings
        s = Settings()
        assert s.retention_enabled is False
