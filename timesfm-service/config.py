"""TimesFM microservice configuration — loaded from .env via pydantic-settings."""

import os
from pydantic_settings import BaseSettings, SettingsConfigDict

_ENV_FILE = os.path.join(os.path.dirname(__file__), ".env")


class ServiceSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ENV_FILE,
        env_file_encoding="utf-8",
    )

    # Server
    host: str = "0.0.0.0"
    port: int = 8100

    # Model
    model_id: str = "google/timesfm-2.5-200m-pytorch"
    device: str = "cuda"  # "cuda" or "cpu"

    # Inference defaults
    default_horizon: int = 5
    max_context: int = 768
    max_horizon: int = 128

    # Direction thresholds
    bullish_threshold_pct: float = 1.0
    bearish_threshold_pct: float = -1.0
