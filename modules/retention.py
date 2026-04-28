"""Retention cleanup -- prune old rows from designated tables.

Run weekly via the scheduler (job: ``retention_cleanup``, Sundays at 04:00 ICT).
Closes the "unbounded retention" tech-debt item flagged in the v0.8.5-dev
architecture doc.

What this module does NOT touch:
  - price_history    -- TimesFM uses ~3y lookback; analytics may need more
  - news_articles    -- has its own retention via news.NEWS_RETENTION_DAYS

Profile (Conservative -- chosen 2026-04-28):
  - signals / predictions / foreign_flow / volume_signals : 5 years
  - fetch_log / scheduler_run                              : 1 year

Override per-environment via ``RETENTION_ENABLED=false`` in .env.
"""

import logging
from datetime import datetime, timezone

from config import get_settings
from modules.auth import get_db_connection

logger = logging.getLogger(__name__)


# Per-table retention in days. Tables NOT in this dict are never pruned by
# this job (price_history, news_articles).
#
# Conservative profile: derived signal/prediction tables 5y (re-derivable
# from price_history if ever needed); audit log tables 1y.
RETENTION_DAYS: dict[str, int] = {
    "signals":        1825,  # 5 years
    "predictions":    1825,  # 5 years
    "foreign_flow":   1825,  # 5 years
    "volume_signals": 1825,  # 5 years
    "fetch_log":       365,  # 1 year
    "scheduler_run":   365,  # 1 year
}

# Per-table date column for the WHERE clause.
RETENTION_COLUMN: dict[str, str] = {
    "signals":        "signal_date",     # DATE
    "predictions":    "prediction_date", # DATE
    "foreign_flow":   "flow_date",       # DATE
    "volume_signals": "signal_date",     # DATE
    "fetch_log":      "fetched_at",      # TIMESTAMPTZ
    "scheduler_run":  "run_at",          # TIMESTAMPTZ
}


def prune_old_rows() -> dict:
    """Run DELETE per table for rows older than RETENTION_DAYS[table].

    Each DELETE runs in its own transaction so a failure on one table does
    not roll back others. The function never raises -- per-table errors
    are captured into the result dict.

    Returns:
        dict with keys:
          - status:        'ok' | 'disabled' | 'partial' | 'error'
          - reason:        string (only when status == 'disabled')
          - started_at:    ISO 8601 UTC timestamp
          - duration_ms:   total wall time
          - tables:        {table_name: {deleted, retention_days, status, reason?}}
          - total_deleted: sum of all per-table deletes
    """
    settings = get_settings()
    if not settings.retention_enabled:
        logger.info("Retention cleanup skipped -- RETENTION_ENABLED=false")
        return {
            "status": "disabled",
            "reason": "RETENTION_ENABLED=false",
            "tables": {},
            "total_deleted": 0,
        }

    started = datetime.now(tz=timezone.utc)
    t0 = started.timestamp()
    results: dict[str, dict] = {}
    total_deleted = 0
    any_failed = False
    any_succeeded = False

    for table, days in RETENTION_DAYS.items():
        column = RETENTION_COLUMN[table]
        # Both `table` and `column` come from hard-coded module-level dicts
        # populated above -- no user input -- so f-string interpolation is
        # safe. `days` is also a Python int from the same dict.
        sql = (
            f"DELETE FROM {table} "
            f"WHERE {column} < CURRENT_DATE - INTERVAL '{days} days'"
        )
        try:
            with get_db_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(sql)
                    deleted = cur.rowcount
                conn.commit()
            results[table] = {
                "deleted": deleted,
                "retention_days": days,
                "status": "ok",
            }
            total_deleted += deleted
            any_succeeded = True
            logger.info(
                "Retention prune: %s -> %d rows deleted (older than %d days)",
                table, deleted, days,
            )
        except Exception as exc:
            any_failed = True
            results[table] = {
                "deleted": 0,
                "retention_days": days,
                "status": "error",
                "reason": str(exc),
            }
            logger.error("Retention prune failed for %s: %s", table, exc)

    duration_ms = int((datetime.now(tz=timezone.utc).timestamp() - t0) * 1000)

    if not any_failed:
        status = "ok"
    elif not any_succeeded:
        status = "error"
    else:
        status = "partial"

    return {
        "status": status,
        "started_at": started.isoformat(),
        "duration_ms": duration_ms,
        "tables": results,
        "total_deleted": total_deleted,
    }
