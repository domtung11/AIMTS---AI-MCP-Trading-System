-- Sprint 6a: Foreign Flow (Khoi Ngoai) tracking table
-- Stores daily foreign investor buy/sell data per symbol
-- Source: vnstock_data Trading.foreign_trade() API

CREATE TABLE IF NOT EXISTS foreign_flow (
    id              BIGSERIAL PRIMARY KEY,
    symbol          VARCHAR(10)   NOT NULL,
    flow_date       DATE          NOT NULL,

    -- Raw data (from API)
    buy_volume      BIGINT,                   -- fr_buy_volume_total
    sell_volume     BIGINT,                   -- fr_sell_volume_total
    buy_value       NUMERIC(20,2),            -- fr_buy_value_total
    sell_value      NUMERIC(20,2),            -- fr_sell_value_total
    net_volume      BIGINT,                   -- fr_net_volume_total
    net_value       NUMERIC(20,2),            -- fr_net_value_total

    -- Enhanced metrics
    room_remaining  BIGINT,                   -- fr_current_room
    room_total      BIGINT,                   -- fr_total_room
    room_pct        NUMERIC(8,4),             -- fr_available_percentage * 100
    foreign_pct     NUMERIC(8,4),             -- (buy_vol + sell_vol) / total_market_volume * 100
    relative_mag    NUMERIC(8,4),             -- abs(net_volume) / avg_20d abs(net_volume)

    -- Derived signals
    signal_label    VARCHAR(20),              -- STRONG_INFLOW|INFLOW|OUTFLOW|STRONG_OUTFLOW|NEUTRAL
    streak_days     INT DEFAULT 0,            -- consecutive same-direction days (+inflow, -outflow)
    computed_at     TIMESTAMPTZ DEFAULT NOW(),

    UNIQUE (symbol, flow_date)
);

CREATE INDEX IF NOT EXISTS idx_ff_symbol_date
    ON foreign_flow (symbol, flow_date DESC);

ALTER TABLE foreign_flow OWNER TO vnstock;
