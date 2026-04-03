-- Migration 002: scheduler_run table
-- Tracks every EOD job execution (scheduled or manual)

CREATE TABLE IF NOT EXISTS scheduler_run (
    id              SERIAL PRIMARY KEY,
    run_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    triggered_by    VARCHAR(20)  NOT NULL DEFAULT 'scheduler',  -- 'scheduler' | 'manual'
    symbols_total   INTEGER      NOT NULL DEFAULT 0,
    symbols_success INTEGER      NOT NULL DEFAULT 0,
    symbols_failed  INTEGER      NOT NULL DEFAULT 0,
    duration_ms     INTEGER      NOT NULL DEFAULT 0,
    status          VARCHAR(20)  NOT NULL DEFAULT 'unknown',    -- 'success' | 'partial' | 'failed' | 'skipped'
    error_message   TEXT
);

-- Index for recent-run queries
CREATE INDEX IF NOT EXISTS idx_scheduler_run_at ON scheduler_run (run_at DESC);
