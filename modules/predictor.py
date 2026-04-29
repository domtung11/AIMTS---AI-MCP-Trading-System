"""Predictor module — HTTP client to the TimesFM microservice.

Fetches OHLCV from the local DB, sends close prices to the TimesFM
prediction service, and stores results in the predictions table.

Pattern follows modules/alerter.py (httpx calls with graceful degradation).
"""

import logging
from datetime import date, datetime, timedelta, timezone

import httpx

from config import get_settings
from modules.auth import get_db_connection
from modules.storage import fetch_ohlcv, upsert_price_history

logger = logging.getLogger(__name__)

# Number of calendar days of history to send to the model (~3 years of trading)
LOOKBACK_DAYS = 1100
# Minimum rows of OHLCV data required for a meaningful prediction
MIN_ROWS = 100


# ---------------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------------

def check_service_health() -> dict:
    """Check if the TimesFM service is reachable and model is loaded."""
    settings = get_settings()
    if not settings.timesfm_enabled:
        return {"status": "disabled", "reason": "TIMESFM_ENABLED=false"}

    url = f"{settings.timesfm_service_url}/health"
    try:
        resp = httpx.get(url, timeout=5)
        return resp.json()
    except httpx.ConnectError:
        return {"status": "unreachable", "reason": f"Cannot connect to {url}"}
    except Exception as exc:
        return {"status": "error", "reason": str(exc)}


# ---------------------------------------------------------------------------
# Explicit price-history backfill (replaces the old silent auto-backfill
# that lived inside predict_symbol / predict_batch). Predictions no longer
# trigger a fetch — callers (onboarding, ad-hoc CLI flows) call this
# explicitly when they need to populate the DB before predicting.
# ---------------------------------------------------------------------------

def ensure_price_history(symbol: str, lookback_days: int = LOOKBACK_DAYS) -> dict:
    """Make sure ``symbol`` has at least MIN_ROWS of OHLCV in price_history.

    If the DB already has enough, this is a cheap row count + return. If not,
    fetches up to ``lookback_days`` of history from vnstock and upserts it,
    then re-counts.

    This is the explicit, named replacement for the silent auto-backfill that
    used to live inside ``predict_symbol`` and ``predict_batch``. Predictions
    are now read-only against price_history; callers that want backfill must
    call this function (or use ``add_to_watchlist`` / ``scripts/bootstrap.py``,
    both of which run the heavier ``onboarding.onboard_symbol`` flow).

    Args:
        symbol:        Stock ticker (e.g. 'VCB').
        lookback_days: Calendar days of history to fetch when backfilling.

    Returns:
        Dict with keys:
          - status: 'ok' (rows_after >= MIN_ROWS),
                    'partial' (some rows but still < MIN_ROWS),
                    'error' (fetch failed).
          - rows_before, rows_after, lookback_days.
          - fetched: True iff a vnstock fetch was attempted.
          - reason (only on 'error' or 'partial').
    """
    rows_before = len(fetch_ohlcv(symbol, days=lookback_days))
    if rows_before >= MIN_ROWS:
        return {
            "status": "ok",
            "rows_before": rows_before,
            "rows_after": rows_before,
            "lookback_days": lookback_days,
            "fetched": False,
        }

    logger.info(
        "ensure_price_history: backfilling %s (%d rows, need %d+)",
        symbol, rows_before, MIN_ROWS,
    )
    try:
        from modules.fetcher import fetch_price_history as _fetch_from_api

        end_date = datetime.now().strftime("%Y-%m-%d")
        start_date = (datetime.now() - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
        df = _fetch_from_api(symbol, start=start_date, end=end_date)
        if df is None or df.empty:
            return {
                "status": "error",
                "reason": f"Vnstock returned empty DataFrame for {symbol}",
                "rows_before": rows_before,
                "rows_after": rows_before,
                "lookback_days": lookback_days,
                "fetched": True,
            }
        upsert_price_history(df, symbol)
        rows_after = len(fetch_ohlcv(symbol, days=lookback_days))
        status = "ok" if rows_after >= MIN_ROWS else "partial"
        result = {
            "status": status,
            "rows_before": rows_before,
            "rows_after": rows_after,
            "lookback_days": lookback_days,
            "fetched": True,
        }
        if status == "partial":
            result["reason"] = (
                f"Backfill loaded {rows_after - rows_before} rows but still "
                f"below MIN_ROWS={MIN_ROWS} (vnstock may not have older history)"
            )
        return result
    except Exception as exc:
        logger.warning("ensure_price_history(%s) fetch failed: %s", symbol, exc)
        return {
            "status": "error",
            "reason": str(exc),
            "rows_before": rows_before,
            "rows_after": rows_before,
            "lookback_days": lookback_days,
            "fetched": False,
        }


# ---------------------------------------------------------------------------
# Single symbol prediction
# ---------------------------------------------------------------------------

def predict_symbol(symbol: str, horizon: int = 0) -> dict:
    """Fetch OHLCV from DB, call TimesFM service, store + return result.

    Read-only with respect to price_history: if the DB does not have at least
    MIN_ROWS of OHLCV for ``symbol``, this returns ``status='insufficient_history'``
    instead of side-effecting a vnstock fetch. To populate the DB explicitly,
    call ``ensure_price_history(symbol)`` or onboard via ``add_to_watchlist``.

    Args:
        symbol: Stock ticker (e.g. 'VCB').
        horizon: Forecast days (0 = use config default).

    Returns:
        Dict with forecasts, direction, confidence — or status dict
        ('disabled' / 'insufficient_history' / 'unreachable' / 'error').
    """
    settings = get_settings()
    if not settings.timesfm_enabled:
        return {"status": "disabled", "reason": "TIMESFM_ENABLED=false"}

    if horizon <= 0:
        horizon = settings.timesfm_forecast_horizon

    rows = fetch_ohlcv(symbol, days=LOOKBACK_DAYS)
    if len(rows) < MIN_ROWS:
        return {
            "status": "insufficient_history",
            "reason": (
                f"Only {len(rows)} OHLCV rows for {symbol}; need {MIN_ROWS}+. "
                f"Run add_to_watchlist (auto-onboards) or call "
                f"ensure_price_history({symbol!r}) first."
            ),
            "rows_found": len(rows),
            "rows_required": MIN_ROWS,
        }

    close_prices = [float(r["close"]) for r in rows]

    # Call microservice
    url = f"{settings.timesfm_service_url}/predict"
    payload = {
        "symbol": symbol.upper(),
        "close_prices": close_prices,
        "horizon": horizon,
    }

    try:
        resp = httpx.post(
            url,
            json=payload,
            timeout=settings.timesfm_request_timeout,
        )
        if resp.status_code != 200:
            detail = resp.json().get("detail", resp.text)
            logger.error("TimesFM /predict error for %s: %s", symbol, detail)
            return {"status": "error", "reason": detail}

        result = resp.json()
        result["status"] = "ok"

        # Store predictions in DB
        _store_predictions(symbol, result)
        return result

    except httpx.ConnectError:
        logger.warning("TimesFM service unreachable — skipping prediction for %s", symbol)
        return {"status": "unreachable", "reason": "TimesFM service not running"}
    except httpx.TimeoutException:
        logger.error("TimesFM prediction timeout for %s (%ds)", symbol, settings.timesfm_request_timeout)
        return {"status": "error", "reason": "Request timeout"}
    except Exception as exc:
        logger.error("predict_symbol(%s) failed: %s", symbol, exc)
        return {"status": "error", "reason": str(exc)}


# ---------------------------------------------------------------------------
# Batch prediction (for EOD job)
# ---------------------------------------------------------------------------

def predict_batch(symbols: list[str], horizon: int = 0) -> dict:
    """Run predictions for multiple symbols via the batch endpoint.

    Returns:
        Dict with predictions list, errors, and counts.
    """
    settings = get_settings()
    if not settings.timesfm_enabled:
        return {"status": "disabled", "predictions": [], "errors": []}

    if horizon <= 0:
        horizon = settings.timesfm_forecast_horizon

    # Build batch payload
    batch_items = []
    skipped = []

    for symbol in symbols:
        rows = fetch_ohlcv(symbol, days=LOOKBACK_DAYS)
        if len(rows) < MIN_ROWS:
            skipped.append({
                "symbol": symbol,
                "reason": f"insufficient_history: {len(rows)} rows, need {MIN_ROWS}+",
            })
            continue
        close_prices = [float(r["close"]) for r in rows]
        batch_items.append({
            "symbol": symbol.upper(),
            "close_prices": close_prices,
            "horizon": horizon,
        })

    if not batch_items:
        return {"status": "skipped", "reason": "No symbols with enough data", "skipped": skipped}

    url = f"{settings.timesfm_service_url}/predict/batch"
    try:
        resp = httpx.post(
            url,
            json={"symbols": batch_items},
            timeout=settings.timesfm_request_timeout * len(batch_items),
        )
        if resp.status_code != 200:
            detail = resp.json().get("detail", resp.text)
            logger.error("TimesFM /predict/batch error: %s", detail)
            return {"status": "error", "reason": detail}

        result = resp.json()

        # Store each prediction
        for pred in result.get("predictions", []):
            _store_predictions(pred["symbol"], pred)

        result["status"] = "ok"
        result["skipped"] = skipped
        return result

    except httpx.ConnectError:
        logger.warning("TimesFM service unreachable — skipping batch prediction")
        return {"status": "unreachable", "reason": "TimesFM service not running"}
    except httpx.TimeoutException:
        logger.error("TimesFM batch prediction timeout")
        return {"status": "error", "reason": "Batch request timeout"}
    except Exception as exc:
        logger.error("predict_batch failed: %s", exc)
        return {"status": "error", "reason": str(exc)}


# ---------------------------------------------------------------------------
# DB storage
# ---------------------------------------------------------------------------

def _store_predictions(symbol: str, result: dict) -> None:
    """Upsert forecast rows into the predictions table."""
    forecasts = result.get("forecasts", [])
    if not forecasts:
        return

    prediction_date = date.today()
    direction = result.get("direction")
    confidence = result.get("confidence")
    model_version = result.get("model_version", "timesfm-2.5-200m")

    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                for fc in forecasts:
                    cur.execute(
                        """
                        INSERT INTO predictions
                            (symbol, prediction_date, target_date, horizon_day,
                             predicted_close, quantile_10, quantile_50, quantile_90,
                             direction, confidence, model_version, computed_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (symbol, prediction_date, target_date)
                        DO UPDATE SET
                            horizon_day     = EXCLUDED.horizon_day,
                            predicted_close = EXCLUDED.predicted_close,
                            quantile_10     = EXCLUDED.quantile_10,
                            quantile_50     = EXCLUDED.quantile_50,
                            quantile_90     = EXCLUDED.quantile_90,
                            direction       = EXCLUDED.direction,
                            confidence      = EXCLUDED.confidence,
                            model_version   = EXCLUDED.model_version,
                            computed_at     = EXCLUDED.computed_at
                        """,
                        (
                            symbol.upper(),
                            prediction_date,
                            fc["date"],
                            fc["day"],
                            fc["predicted_close"],
                            fc.get("q10"),
                            fc.get("q50"),
                            fc.get("q90"),
                            direction,
                            confidence,
                            model_version,
                            datetime.now(tz=timezone.utc),
                        ),
                    )
            conn.commit()
        logger.info("Stored %d prediction rows for %s", len(forecasts), symbol)
    except Exception as exc:
        logger.error("Failed to store predictions for %s: %s", symbol, exc)


# ---------------------------------------------------------------------------
# DB read (for get_predictions MCP tool)
# ---------------------------------------------------------------------------

def get_latest_predictions(symbol: str, days: int = 7) -> list[dict]:
    """Read recent predictions from DB for a symbol.

    Args:
        symbol: Stock ticker.
        days: Look back N calendar days for prediction_date.

    Returns:
        List of prediction dicts, sorted by prediction_date DESC, target_date ASC.
    """
    sql = """
        SELECT
            symbol, prediction_date, target_date, horizon_day,
            predicted_close, quantile_10, quantile_50, quantile_90,
            direction, confidence, model_version, computed_at
        FROM predictions
        WHERE symbol = %s
          AND prediction_date >= CURRENT_DATE - INTERVAL '%s days'
        ORDER BY prediction_date DESC, target_date ASC
    """
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (symbol.upper(), days))
                rows = cur.fetchall()
        return [dict(r) for r in rows]
    except Exception as exc:
        logger.error("get_latest_predictions(%s) error: %s", symbol, exc)
        return []
