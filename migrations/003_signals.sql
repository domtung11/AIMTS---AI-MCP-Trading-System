-- Sprint 3: technical indicator signals table
-- Run order: after 001_init.sql and 002_scheduler.sql

CREATE TABLE IF NOT EXISTS signals (
    id           BIGSERIAL PRIMARY KEY,
    symbol       VARCHAR(10)   NOT NULL,
    signal_date  DATE          NOT NULL,
    indicator    VARCHAR(20)   NOT NULL,   -- 'RSI' | 'MACD'
    value        NUMERIC(20,6),            -- RSI value, or MACD line value
    signal_label VARCHAR(20),              -- see labels below
    computed_at  TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
    UNIQUE (symbol, signal_date, indicator)
);

-- signal_label values:
--   RSI:  OVERBOUGHT (>70) | OVERSOLD (<30) | NEUTRAL
--   MACD: BULLISH_CROSS | BEARISH_CROSS | NEUTRAL

CREATE INDEX IF NOT EXISTS idx_signals_symbol_date
    ON signals (symbol, signal_date DESC);
