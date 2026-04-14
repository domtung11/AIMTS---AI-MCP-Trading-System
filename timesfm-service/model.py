"""TimesFM model wrapper — load once, predict many times.

Uses the timesfm 1.3.0 API:
  TimesFm(hparams, checkpoint) + model.forecast(inputs, freq)
"""

import logging
from datetime import date, timedelta

import numpy as np
import timesfm

from config import ServiceSettings

logger = logging.getLogger(__name__)

# Module-level model singleton
_model = None
_settings: ServiceSettings | None = None


def load_model(settings: ServiceSettings) -> None:
    """Load TimesFM model into GPU/CPU memory. Called once at startup."""
    global _model, _settings
    _settings = settings

    logger.info(
        "Loading TimesFM model: %s (device=%s)",
        settings.model_id,
        settings.device,
    )

    backend = "gpu" if settings.device == "cuda" else "cpu"

    _model = timesfm.TimesFm(
        hparams=timesfm.TimesFmHparams(
            context_len=settings.max_context,
            horizon_len=settings.max_horizon,
            backend=backend,
            per_core_batch_size=32,
            quantiles=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9],
        ),
        checkpoint=timesfm.TimesFmCheckpoint(
            version="torch",
            huggingface_repo_id=settings.model_id,
        ),
    )
    logger.info("TimesFM model loaded successfully")


def is_ready() -> bool:
    """Check if model is loaded and ready for inference."""
    return _model is not None


def predict(
    symbol: str,
    close_prices: list[float],
    horizon: int = 5,
) -> dict:
    """Run TimesFM inference for a single symbol.

    Args:
        symbol: Stock ticker (for labelling only).
        close_prices: Historical daily close prices (oldest first).
        horizon: Number of trading days to forecast.

    Returns:
        Dict with forecasts, direction, confidence.
    """
    if _model is None:
        raise RuntimeError("Model not loaded — call load_model() first")

    input_array = np.array(close_prices, dtype=np.float64)
    current_close = float(input_array[-1])

    # forecast() returns:
    #   mean_forecast:     (batch, horizon)
    #   quantile_forecast: (batch, horizon, 1 + num_quantiles)
    #     column 0 = mean, 1 = P10, 2 = P20, ..., 9 = P90
    mean_forecast, quantile_forecast = _model.forecast(
        inputs=[input_array],
        freq=[0],  # 0 = daily/high frequency
    )

    points = mean_forecast[0, :horizon].tolist()
    quantiles = quantile_forecast[0, :horizon, :]  # shape: (horizon, 10)

    # Build per-day forecast objects
    today = date.today()
    forecasts = []
    for day_idx in range(horizon):
        target_date = today + timedelta(days=day_idx + 1)
        # Skip weekends naively (shift forward)
        while target_date.weekday() >= 5:
            target_date += timedelta(days=1)

        q_row = quantiles[day_idx].tolist()
        # q_row: [mean, P10, P20, P30, P40, P50, P60, P70, P80, P90]
        forecasts.append({
            "day": day_idx + 1,
            "date": target_date.isoformat(),
            "predicted_close": round(points[day_idx], 2),
            "q10": round(q_row[1], 2) if len(q_row) > 1 else None,
            "q50": round(q_row[5], 2) if len(q_row) > 5 else None,
            "q90": round(q_row[9], 2) if len(q_row) > 9 else None,
        })

    # Direction + confidence from final day
    predicted_day_n = points[-1]
    pct_change = (predicted_day_n - current_close) / current_close * 100

    if pct_change > _settings.bullish_threshold_pct:
        direction = "BULLISH"
    elif pct_change < _settings.bearish_threshold_pct:
        direction = "BEARISH"
    else:
        direction = "NEUTRAL"

    # Confidence: narrower quantile spread = higher confidence
    q10_final = quantiles[-1][1] if quantiles.shape[1] > 1 else predicted_day_n
    q90_final = quantiles[-1][9] if quantiles.shape[1] > 9 else predicted_day_n
    spread_pct = (float(q90_final) - float(q10_final)) / current_close * 100
    confidence = round(max(0.0, min(100.0, 100.0 - spread_pct * 3)), 1)

    return {
        "symbol": symbol.upper(),
        "horizon": horizon,
        "current_close": current_close,
        "forecasts": forecasts,
        "direction": direction,
        "confidence": confidence,
        "pct_change_5d": round(pct_change, 2),
        "model_version": _settings.model_id.split("/")[-1] if _settings else "timesfm-200m",
    }
