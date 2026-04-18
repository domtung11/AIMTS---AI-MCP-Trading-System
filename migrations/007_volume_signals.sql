-- Sprint 6b: Volume Confirmation tracking table
-- Stores derived daily volume signals per symbol.
-- Raw data source: price_history table (no separate API fetch).

CREATE TABLE IF NOT EXISTS volume_signals (
    id                BIGSERIAL PRIMARY KEY,
    symbol            VARCHAR(10)   NOT NULL,
    signal_date       DATE          NOT NULL,

    -- Raw context (snapshot for audit and dashboard display)
    volume            BIGINT,                   -- today's volume from price_history
    close             NUMERIC(20,4),            -- today's close price
    price_change_pct  NUMERIC(10,4),            -- (close - prev_close) / prev_close * 100

    -- Derived baselines (averaged over the prior N trading days, excluding today)
    avg_volume_20d    NUMERIC(20,2),            -- 20-day average volume (primary baseline)
    avg_volume_10d    NUMERIC(20,2),            -- 10-day average volume (display only)
    volume_ratio_20d  NUMERIC(10,4),            -- volume / avg_volume_20d (drives signal_label)
    volume_ratio_10d  NUMERIC(10,4),            -- volume / avg_volume_10d (display only)

    -- Derived signals
    signal_label      VARCHAR(20),              -- STRONG_BULLISH|BULLISH|NEUTRAL|BEARISH|STRONG_BEARISH
    streak_days       INT DEFAULT 0,            -- consecutive same-direction days (+bullish, -bearish)
    computed_at       TIMESTAMPTZ DEFAULT NOW(),

    UNIQUE (symbol, signal_date)
);

CREATE INDEX IF NOT EXISTS idx_vol_symbol_date
    ON volume_signals (symbol, signal_date DESC);

ALTER TABLE volume_signals OWNER TO vnstock;
