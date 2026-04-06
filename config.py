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

    # Cache TTL
    ohlcv_cache_ttl_seconds: int = 3600
    price_cache_ttl_seconds: int = 3600

    # Scheduler
    scheduler_eod_hour: int = 15
    scheduler_eod_minute: int = 0
    scheduler_cache_clear_hour: int = 9
    scheduler_cache_clear_minute: int = 0

    @property
    def postgres_dsn(self) -> str:
        return (
            f"postgresql://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

@lru_cache()
def get_settings() -> Settings:
    return Settings()