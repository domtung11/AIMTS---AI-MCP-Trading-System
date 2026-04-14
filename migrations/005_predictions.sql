-- 005_predictions.sql — TimesFM price prediction storage (Sprint 5a)
-- Stores 5-day forecast trajectories with quantile confidence intervals.

CREATE TABLE IF NOT EXISTS predictions (
    id              BIGSERIAL PRIMARY KEY,
    symbol          VARCHAR(10) NOT NULL,
    prediction_date DATE NOT NULL,          -- date the prediction was made
    target_date     DATE NOT NULL,          -- date being predicted
    horizon_day     INT NOT NULL,           -- 1-5 (which day in the forecast)
    predicted_close NUMERIC(20,2),          -- point forecast
    quantile_10     NUMERIC(20,2),          -- P10 lower bound
    quantile_50     NUMERIC(20,2),          -- P50 median
    quantile_90     NUMERIC(20,2),          -- P90 upper bound
    direction       VARCHAR(10),            -- BULLISH / BEARISH / NEUTRAL
    confidence      NUMERIC(5,2),           -- 0-100 confidence score
    model_version   VARCHAR(50) DEFAULT 'timesfm-2.5-200m',
    computed_at     TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE (symbol, prediction_date, target_date)
);

CREATE INDEX IF NOT EXISTS idx_predictions_symbol_date
    ON predictions (symbol, prediction_date DESC);

ALTER TABLE predictions OWNER TO vnstock;
