import os
from pydantic_settings import BaseSettings, SettingsConfigDict
from functools import lru_cache

_ENV_FILE = os.path.join(os.path.dirname(__file__), ".env")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ENV_FILE,
        env_file_encoding="utf-8",
    )

    # Vnstock
    vnstock_api_key: str

    # PostgreSQL
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "vnstock_mcp"
    postgres_user: str = "vnstock"
    postgres_password: str

    # MCP Server
    mcp_host: str = "0.0.0.0"
    mcp_port: int = 8000

    # App
    default_source: str = "VCI"
    log_level: str = "INFO"

    # Cache TTL (minutes)
    ohlcv_cache_ttl_minutes: int = 60
    price_cache_ttl_minutes: int = 60

    # Scheduler times (HH:MM format, ICT timezone)
    scheduler_eod_time: str = "15:00"
    scheduler_cache_clear_time: str = "09:00"

    # DB keepalive interval (minutes) -- 0 = disabled
    db_keepalive_interval_minutes: int = 30

    # News module (Sprint 4a)
    news_fetch_enabled: bool = True
    news_cache_ttl_minutes: int = 120
    news_max_articles_per_symbol: int = 20
    news_retention_days: int = 30

    # Telegram alerts (Sprint 4b)
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    telegram_enabled: bool = True

    # TimesFM prediction service (Sprint 5a)
    timesfm_enabled: bool = True
    timesfm_service_url: str = "http://localhost:8100"
    timesfm_forecast_horizon: int = 5
    timesfm_request_timeout: int = 30
    # Interval keepalive: scheduler probes /health every N min and respawns
    # the subprocess if dead. Runs all week (including weekends), so TimesFM
    # is always available for ad-hoc predictions (e.g. onboarding). 0 = disabled.
    timesfm_keepalive_interval_minutes: int = 15

    # Foreign Flow (Sprint 6a)
    foreign_flow_enabled: bool = True

    # Volume Confirmation (Sprint 6b)
    volume_confirm_enabled: bool = True
    volume_high_ratio: float = 1.5      # ratio >= 1.5x avg => BULLISH/BEARISH
    volume_strong_ratio: float = 2.0    # ratio >= 2.0x avg => STRONG_BULLISH/STRONG_BEARISH

    # Retention cleanup (post-Sprint 5b.5 tech-debt cleanup tier 1)
    # Weekly Sunday 04:00 ICT job that prunes derived-signal + audit-log tables.
    # Per-table retention values live in modules/retention.RETENTION_DAYS.
    # price_history and news_articles are NOT pruned by this job.
    retention_enabled: bool = True

    # -- Convenience properties -----------------------------------------------

    @property
    def postgres_dsn(self) -> str:
        return (
            f"postgresql://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


@lru_cache()
def get_settings() -> Settings:
    return Settings()
