"""TimesFM model wrapper — load once, predict many times.

Uses the timesfm 1.3.0 API:
  TimesFm(hparams, checkpoint) + model.forecast(inputs, freq)
"""

import json
import logging
import os
from datetime import date, timedelta

import numpy as np
import timesfm

from config import ServiceSettings

logger = logging.getLogger(__name__)

# Module-level model singleton
_model = None
_settings: ServiceSettings | None = None

# Shared holiday calendar (lives at project root, one level up from this file)
_MODULE_DIR = os.path.dirname(os.path.abspath(__file__))
HOLIDAYS_PATH = os.path.join(_MODULE_DIR, "..", "holidays.json")


def _load_holidays(year: int) -> set[str]:
    """Load Vietnamese public holidays for `year` from ../holidays.json.

    Returns a set of YYYY-MM-DD strings. Returns empty set if the file is
    missing, unreadable, or the year is not in the file -- falling back to
    weekend-only skip (preserves previous behaviour on missing-year data).
    """
    try:
        with open(HOLIDAYS_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return set(data.get(str(year), []))
    except Exception as exc:
        logger.warning("Cannot load holidays for %d: %s", year, exc)
        return set()


def _is_trading_day(d: date, holidays: set[str]) -> bool:
    """True if `d` is neither a weekend nor a Vietnamese public holiday."""
    return d.weekday() < 5 and d.isoformat() not in holidays


def _compute_forecast_dates(today: date, horizon: int) -> list[date]:
    """Return the next `horizon` Vietnamese trading days after `today`.

    Skips weekends AND public holidays. Loads holidays for `today.year` and
    `today.year + 1` so long horizons that cross year boundary are covered.
    """
    holidays = _load_holidays(today.year) | _load_holidays(today.year + 1)
    dates: list[date] = []
    cursor = today
    for _ in range(horizon):
        cursor += timedelta(days=1)
        while not _is_trading_day(cursor, holidays):
            cursor += timedelta(days=1)
        dates.append(cursor)
    return dates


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

    # Build per-day forecast objects. `_compute_forecast_dates` advances one
    # trading day at a time (skipping weekends + VN public holidays), so the
    # N returned dates are always distinct and always valid trading days.
    forecast_dates = _compute_forecast_dates(date.today(), horizon)

    forecasts = []
    for day_idx in range(horizon):
        target_date = forecast_dates[day_idx]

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
