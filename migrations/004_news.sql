-- Sprint 4a: news articles table
-- Run order: after 003_signals.sql

CREATE TABLE IF NOT EXISTS news_articles (
    id              BIGSERIAL PRIMARY KEY,
    symbol          VARCHAR(10),
    title           TEXT          NOT NULL,
    source_site     VARCHAR(50)   NOT NULL,
    url             TEXT          NOT NULL,
    published_at    TIMESTAMPTZ,
    fetched_at      TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
    summary         TEXT,
    content         TEXT,
    category        VARCHAR(100),
    author          VARCHAR(200),
    UNIQUE (url)
);

CREATE INDEX IF NOT EXISTS idx_news_articles_symbol
    ON news_articles (symbol, published_at DESC);

CREATE INDEX IF NOT EXISTS idx_news_articles_published
    ON news_articles (published_at DESC);

ALTER TABLE news_articles OWNER TO vnstock;
