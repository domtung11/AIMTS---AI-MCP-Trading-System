"""Symbol onboarding — shared entry point for both the MCP add_to_watchlist
tool and the standalone scripts/bootstrap.py CLI.

Fetches the full history a new symbol needs to be useful in AIMTS:
  - 1100 days (~3 years) of OHLCV for TimesFM predictions
  - 100 days of foreign flow for streak/signal computation
  - 100 trading days of volume confirmation signals
  - Initial RSI(14) + MACD(12,26,9) signals

Lazy imports are kept inside the function body intentionally so that the
standalone bootstrap CLI doesn't pull in optional heavy deps unless the
relevant config flag is enabled, and so existing test patches that target
the source modules (e.g. `modules.fetcher.fetch_price_history`) keep
working without modification.
"""

import logging

logger = logging.getLogger(__name__)


def onboard_symbol(
    symbol: str,
    source: str = "VCI",
    *,
    force: bool = False,
    include_predictions: bool = False,
) -> dict:
    """Fetch full history + compute initial signals for a symbol.

    Used by both `server._onboard_symbol` (MCP add_to_watchlist flow) and
    `scripts/bootstrap.py` (fresh-deployment CLI).

    Args:
        symbol: Stock ticker (e.g. 'VCB').
        source: Data source for vnstock calls (default 'VCI').
        force: If True, always fetch 1100d of price history even when the
            DB already has ample rows. If False (default), skip the price
            fetch when `get_cache_status(symbol).rows >= 500` and still
            refresh FF, volume and signals.
        include_predictions: If True, attempt a single TimesFM forecast
            after signals are computed. Uses a health PROBE (not start)
            so a down service skips silently rather than blocking the
            caller for up to 90s. The scheduler's keepalive job is the
            one responsible for keeping TimesFM alive.

    Returns:
        Dict with keys: symbol, price_rows, ff_rows, vol_rows, signals,
        skipped (bool — True when price fetch was bypassed via the
        already-bootstrapped shortcut), and prediction (dict) when
        include_predictions=True.

    All steps are best-effort — per-step failures are logged and the
    function returns whatever was successfully computed.
    """
    from datetime import date, timedelta
    from modules.fetcher import fetch_price_history as _ob_fetch
    from modules.storage import upsert_price_history as _ob_upsert
    from modules.storage import get_cache_status as _ob_cache_status

    today = date.today()
    result = {
        "symbol": symbol.upper(),
        "price_rows": 0,
        "ff_rows": 0,
        "signals": None,
        "skipped": False,
    }

    # 1. Price history (~3 years for TimesFM) -- skip if already bootstrapped
    existing_rows = 0
    try:
        cache = _ob_cache_status(symbol)
        existing_rows = int(cache.get("rows", 0) or 0)
    except Exception as exc:
        logger.warning("Onboard cache-status check failed for %s: %s", symbol, exc)

    if not force and existing_rows >= 500:
        logger.info(
            "Onboard: %s already bootstrapped (rows=%d) -- skipping price fetch",
            symbol, existing_rows,
        )
        result["price_rows"] = existing_rows
        result["skipped"] = True
    else:
        start = (today - timedelta(days=1100)).isoformat()
        end = today.isoformat()
        try:
            df = _ob_fetch(symbol, start, end, source)
            rows = _ob_upsert(df, symbol, source)
            result["price_rows"] = rows
            logger.info("Onboard: %s -- %d price rows fetched", symbol, rows)
        except Exception as exc:
            logger.warning("Onboard price fetch failed for %s: %s", symbol, exc)

    # 2. Foreign flow (100 days)
    try:
        from config import get_settings as _ob_settings
        if _ob_settings().foreign_flow_enabled:
            from modules.foreign_flow import fetch_and_store as _ob_ff
            ff_start = (today - timedelta(days=100)).isoformat()
            ff_end = today.isoformat()
            ff = _ob_ff(symbol, ff_start, ff_end, source)
            result["ff_rows"] = ff.get("rows_saved", 0)
            logger.info("Onboard: %s -- %d FF rows fetched", symbol, result["ff_rows"])
    except Exception as exc:
        logger.warning("Onboard FF fetch failed for %s: %s", symbol, exc)

    # 3. Initial RSI/MACD signals
    try:
        from modules.analyst import compute_signals as _ob_signals
        sig = _ob_signals(symbol, force=True)
        result["signals"] = sig.get("summary", "computed")
        logger.info("Onboard: %s -- signals computed: %s", symbol, result["signals"])
    except Exception as exc:
        logger.warning("Onboard signals failed for %s: %s", symbol, exc)

    # 4. Initial 100d volume signals
    try:
        from config import get_settings as _ob_settings_v
        if _ob_settings_v().volume_confirm_enabled:
            from modules.volume_confirm import compute_volume_signals as _ob_vol
            from modules.holiday import get_trading_days as _ob_trading_days
            vol_start = today - timedelta(days=140)
            tdays = _ob_trading_days(vol_start, today)
            target_days = tdays[-100:] if len(tdays) > 100 else tdays
            vol_count = 0
            for d in target_days:
                try:
                    _ob_vol(symbol, target_date=d, force=True)
                    vol_count += 1
                except Exception:
                    continue  # already logged inside compute
            result["vol_rows"] = vol_count
            logger.info("Onboard: %s -- %d volume signals computed", symbol, vol_count)
    except Exception as exc:
        logger.warning("Onboard volume signals failed for %s: %s", symbol, exc)

    # 5. Optional single-symbol TimesFM prediction (opt-in).
    # Uses is_timesfm_running() PROBE (fast, ~50ms) -- never ensure_timesfm_running
    # (which could block up to 90s waiting for cold start). Scheduler keepalive
    # keeps the service alive; if it's down at onboarding time we simply skip.
    if include_predictions:
        try:
            from config import get_settings as _ob_settings_p
            if not _ob_settings_p().timesfm_enabled:
                logger.info("Onboard: %s -- predictions disabled via config, skipping", symbol)
            else:
                from modules.timesfm_launcher import is_timesfm_running
                if is_timesfm_running():
                    from modules.predictor import predict_symbol as _ob_predict
                    pred = _ob_predict(symbol)
                    result["prediction"] = pred
                    logger.info(
                        "Onboard: %s -- prediction done: direction=%s confidence=%s",
                        symbol,
                        pred.get("direction"),
                        pred.get("confidence"),
                    )
                else:
                    logger.info(
                        "Onboard: %s -- TimesFM not running, skipping prediction "
                        "(will be picked up by next scheduler prediction job)",
                        symbol,
                    )
                    result["prediction"] = {"status": "skipped_service_down"}
        except Exception as exc:
            logger.warning("Onboard prediction failed for %s: %s", symbol, exc)
            result["prediction"] = {"status": "error", "error": str(exc)}

    return result
