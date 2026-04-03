-- Sprint 1 MVP: chỉ 2 bảng tối thiểu
-- Sprint 6 sẽ thêm 11 bảng còn lại

-- Bảng lưu giá lịch sử OHLCV
CREATE TABLE IF NOT EXISTS price_history (
    symbol      TEXT            NOT NULL,
    time        TIMESTAMPTZ     NOT NULL,
    open        DOUBLE PRECISION,
    high        DOUBLE PRECISION,
    low         DOUBLE PRECISION,
    close       DOUBLE PRECISION,
    volume      BIGINT,
    source      TEXT            NOT NULL DEFAULT 'VCI',
    created_at  TIMESTAMPTZ     NOT NULL DEFAULT NOW(),
    PRIMARY KEY (symbol, time)
);

CREATE INDEX IF NOT EXISTS idx_price_history_symbol ON price_history (symbol);
CREATE INDEX IF NOT EXISTS idx_price_history_time   ON price_history (time DESC);

-- Bảng log mỗi lần fetch
CREATE TABLE IF NOT EXISTS fetch_log (
    id              SERIAL          PRIMARY KEY,
    symbol          TEXT            NOT NULL,
    fetched_at      TIMESTAMPTZ     NOT NULL DEFAULT NOW(),
    status          TEXT            NOT NULL,   -- 'success' | 'error'
    rows_inserted   INT             DEFAULT 0,
    error_message   TEXT,
    source          TEXT            DEFAULT 'VCI',
    duration_ms     INT
);

CREATE INDEX IF NOT EXISTS idx_fetch_log_symbol ON fetch_log (symbol, fetched_at DESC);
