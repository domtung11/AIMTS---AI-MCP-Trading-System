"""
EOD (End-of-Day) fetch job — shared logic.

Imported by:
  - scheduler.py  (APScheduler automated run at 15:00 ICT)
  - server.py     (trigger_eod_fetch MCP tool for manual runs)

v2 changes:
  - Holiday check before fetching (skips VN public holidays)
  - Pipeline fetch (parallel, Gold only) with fallback to sequential loop
"""

import logging
import time
from datetime import date, datetime, timedelta, timezone

from modules.auth import get_db_connection
from modules.fetcher import fetch_price_history
from modules.storage import upsert_price_history
from modules.watchlist import get_symbols, get_source
from modules.holiday import is_trading_day

logger = logging.getLogger(__name__)

# Calendar days to look back for missing data gaps
GAP_LOOKBACK_DAYS = 7


def run_eod_job(triggered_by: str = "scheduler", force: bool = False) -> dict:
    """
    Fetch today's EOD price for every symbol in watchlist.json.

    Args:
        triggered_by: 'scheduler' (automatic) or 'manual' (via MCP tool)
        force: If True, skip holiday/weekend check and fetch anyway.
               Useful for manual backfill after a missed day.

    Returns:
        dict with keys: status, date, triggered_by, symbols_total,
                        symbols_success, symbols_failed, success, failed,
                        duration_ms, reason (if skipped)
    """
    today = date.today()
    logger.info(
        f"EOD job starting — triggered_by={triggered_by}, "
        f"date={today}, force={force}"
    )

    # ── Holiday / weekend check ────────────────────────────────────────────
    if not force:
        trading, reason = is_trading_day(today)
        if not trading:
            logger.info(f"EOD job skipped — {reason}")
            _log_run(
                triggered_by=triggered_by,
                total=0, success=0, failed=0,
                duration_ms=0, status="skipped",
                error_message=reason,
            )
            return {
                "status": "skipped",
                "reason": reason,
                "date": today.isoformat(),
                "triggered_by": triggered_by,
                "symbols_total": 0,
                "symbols_success": 0,
                "symbols_failed": 0,
            }

    # ── Watchlist ──────────────────────────────────────────────────────────
    symbols = get_symbols()
    source = get_source()

    if not symbols:
        logger.warning("Watchlist is empty — EOD job skipped")
        _log_run(
            triggered_by=triggered_by,
            total=0, success=0, failed=0,
            duration_ms=0, status="skipped",
            error_message="Watchlist is empty",
        )
        return {
            "status": "skipped",
            "reason": "Watchlist is empty",
            "date": today.isoformat(),
            "triggered_by": triggered_by,
            "symbols_total": 0,
            "symbols_success": 0,
            "symbols_failed": 0,
        }

    # ── Gap-fill: backfill missing data from last 7 days ─────────────────
    gap_result = {"filled": 0, "failed": 0, "details": []}
    try:
        gap_info = _detect_gaps(symbols)
        if gap_info:
            total_gaps = sum(len(d) for d in gap_info.values())
            logger.info(
                "Gap detected: %d symbol(s), %d missing date(s)",
                len(gap_info), total_gaps,
            )
            gap_result = _fill_gaps(gap_info, source)
            logger.info(
                "Gap-fill done: filled=%d, failed=%d",
                gap_result["filled"], gap_result["failed"],
            )
        else:
            logger.info("No gaps in last %d days", GAP_LOOKBACK_DAYS)
    except Exception as gap_exc:
        logger.warning("Gap detection/fill failed (non-critical): %s", gap_exc)

    # ── Fetch (pipeline → fallback to sequential) ──────────────────────────
    t_start = time.time()
    today_str = today.isoformat()

    pipeline_used, success_list, failed_list = _fetch_with_pipeline(
        symbols, today_str, source
    )

    # If pipeline was used but some symbols failed, retry sequentially
    if pipeline_used and failed_list:
        logger.info(
            f"Pipeline failed for {len(failed_list)} symbol(s) "
            f"— retrying sequentially"
        )
        retry_success = []
        retry_failed = []
        for symbol in failed_list:
            ok, _ = _fetch_one(symbol, today_str, source)
            if ok:
                retry_success.append(symbol)
            else:
                retry_failed.append(symbol)
        success_list.extend(retry_success)
        failed_list = retry_failed

    # ── Summarise ──────────────────────────────────────────────────────────
    duration_ms = int((time.time() - t_start) * 1000)
    total = len(symbols)
    n_success = len(success_list)
    n_failed = len(failed_list)

    if n_failed == 0:
        status = "success"
    elif n_success > 0:
        status = "partial"
    else:
        status = "failed"

    logger.info(
        f"EOD job done — {n_success}/{total} success, "
        f"{n_failed} failed, {duration_ms}ms, status={status}"
    )
    signal_results: dict = {}
    if success_list:
        try:
            from modules.analyst import compute_signals
            for symbol in success_list:
                try:
                    sig = compute_signals(symbol, force=True)
                    signal_results[symbol] = sig
                    logger.info(
                        f"Signals OK: {symbol} — {sig.get('summary', 'computed')}"
                    )
                except Exception as sig_exc:
                    logger.error(f"compute_signals({symbol}) failed: {sig_exc}")
                    signal_results[symbol] = {"error": str(sig_exc)}
        except ImportError:
            logger.warning("analyst module not found — skipping signal computation")
    # ── Foreign flow ────────────────────────────────────────────────────────
    foreign_flow_results: dict = {}
    if success_list:
        try:
            from config import get_settings as _get_settings
            _cfg = _get_settings()
            if _cfg.foreign_flow_enabled:
                from modules.foreign_flow import fetch_flow_batch
                logger.info("Fetching foreign flow for %d symbols", len(success_list))
                foreign_flow_results = fetch_flow_batch(
                    success_list, today_str, source
                )
                logger.info(
                    "Foreign flow done -- success=%s, failed=%s",
                    foreign_flow_results.get("success_count", 0),
                    foreign_flow_results.get("failed_count", 0),
                )
        except Exception as ff_exc:
            logger.warning("Foreign flow skipped: %s", ff_exc)

    # ── Volume confirmation ─────────────────────────────────────────────────
    volume_results: dict = {}
    if success_list:
        try:
            from config import get_settings as _get_settings
            _cfg = _get_settings()
            if _cfg.volume_confirm_enabled:
                from modules.volume_confirm import compute_volume_batch
                logger.info("Computing volume signals for %d symbols", len(success_list))
                volume_results = compute_volume_batch(success_list, today_str)
                logger.info(
                    "Volume signals done -- success=%s, failed=%s",
                    volume_results.get("success_count", 0),
                    volume_results.get("failed_count", 0),
                )
        except Exception as vol_exc:
            logger.warning("Volume signals skipped: %s", vol_exc)

    # ── Predictions (TimesFM service) ─────────────────────────────────────
    prediction_results: dict = {}
    if success_list:
        try:
            from config import get_settings as _get_settings
            _cfg = _get_settings()
            if _cfg.timesfm_enabled:
                from modules.predictor import predict_batch
                logger.info("Running TimesFM batch predictions for %d symbols", len(success_list))
                prediction_results = predict_batch(success_list)
                pred_status = prediction_results.get("status", "unknown")
                logger.info(
                    "TimesFM predictions done — status=%s, success=%s, failed=%s",
                    pred_status,
                    prediction_results.get("success", 0),
                    prediction_results.get("failed", 0),
                )
        except Exception as pred_exc:
            logger.warning("TimesFM predictions skipped: %s", pred_exc)

    _log_run(
        triggered_by=triggered_by,
        total=total,
        success=n_success,
        failed=n_failed,
        duration_ms=duration_ms,
        status=status,
    )

    return {
        "status": status,
        "date": today_str,
        "triggered_by": triggered_by,
        "fetch_method": "pipeline" if pipeline_used else "sequential",
        "symbols_total": total,
        "symbols_success": n_success,
        "symbols_failed": n_failed,
        "success": success_list,
        "failed": failed_list,
        "duration_ms": duration_ms,
        "signals": signal_results,
        "foreign_flow": foreign_flow_results,
        "volume": volume_results,
        "predictions": prediction_results,
        "gap_fill": gap_result,
    }


# ── Gap detection and fill ───────────────────────────────────────────────────

def _detect_gaps(
    symbols: list[str],
    lookback_days: int = GAP_LOOKBACK_DAYS,
) -> dict[str, list[date]]:
    """
    Check the last N calendar days for missing price data in the DB.

    Compares expected trading days (excluding weekends/holidays)
    against actual dates in price_history for each symbol.

    Args:
        symbols:       List of stock tickers to check
        lookback_days: Calendar days to look back (default 7)

    Returns:
        Dict of {symbol: [missing_date, ...]}. Only symbols with gaps
        are included. Empty dict means no gaps found.
    """
    from modules.holiday import get_trading_days
    from modules.storage import get_existing_price_dates

    today = date.today()
    start = today - timedelta(days=lookback_days)
    yesterday = today - timedelta(days=1)

    # Expected trading days (exclude today — today's data isn't fetched yet)
    expected = set(get_trading_days(start, yesterday))
    if not expected:
        return {}

    # Actual dates with data in DB
    existing = get_existing_price_dates(symbols, start, yesterday)

    gaps: dict[str, list[date]] = {}
    for symbol in symbols:
        sym = symbol.upper()
        symbol_dates = existing.get(sym, set())
        missing = sorted(expected - symbol_dates)
        if missing:
            gaps[sym] = missing
    return gaps


def _fill_gaps(
    gaps: dict[str, list[date]],
    source: str,
) -> dict:
    """
    Backfill missing price data for symbols with gaps.

    For each symbol, fetches the date range from the oldest gap
    to the newest gap. Uses existing fetch_price_history (supports
    date ranges) + upsert. Also backfills foreign_flow if enabled.

    Args:
        gaps:   Dict of {symbol: [missing_date, ...]}
        source: Data source (e.g. 'VCI')

    Returns:
        Summary dict with filled/failed counts and details.
    """
    if not gaps:
        return {"filled": 0, "failed": 0, "details": []}

    filled = 0
    failed = 0
    details = []

    for symbol, missing_dates in gaps.items():
        start_str = min(missing_dates).isoformat()
        end_str = max(missing_dates).isoformat()
        try:
            df = fetch_price_history(symbol, start_str, end_str, source)
            rows = upsert_price_history(df, symbol, source)
            logger.info(
                "Gap-fill OK: %s — %d rows (%s to %s, %d gap dates)",
                symbol, rows, start_str, end_str, len(missing_dates),
            )
            filled += 1
            details.append({
                "symbol": symbol, "rows": rows,
                "gap_dates": len(missing_dates), "status": "ok",
            })
        except Exception as exc:
            logger.warning("Gap-fill FAILED: %s — %s", symbol, exc)
            failed += 1
            details.append({
                "symbol": symbol, "rows": 0,
                "gap_dates": len(missing_dates), "status": "error",
                "error": str(exc),
            })

    # Foreign flow gap-fill (non-critical)
    try:
        from config import get_settings as _gap_settings
        if _gap_settings().foreign_flow_enabled:
            from modules.foreign_flow import fetch_and_store as _ff_gap_store
            for symbol, missing_dates in gaps.items():
                try:
                    _ff_gap_store(
                        symbol,
                        min(missing_dates).isoformat(),
                        max(missing_dates).isoformat(),
                        source,
                    )
                except Exception:
                    pass  # already logged inside fetch_and_store
    except Exception:
        pass

    return {"filled": filled, "failed": failed, "details": details}


# ── Pipeline fetch ───────────────────────────────────────────────────────────

def _fetch_with_pipeline(
    symbols: list[str],
    date_str: str,
    source: str,
) -> tuple[bool, list[str], list[str]]:
    """
    Try fetching all symbols via vnstock_pipeline (parallel, Gold only).
    Falls back to sequential loop if pipeline not available.

    Returns:
        (pipeline_was_used, success_list, failed_list)
    """
    try:
        from vnstock_pipeline import Pipeline  # Gold only
        logger.info(f"Using vnstock_pipeline for {len(symbols)} symbols")

        success_list: list[str] = []
        failed_list: list[str] = []

        pipeline = Pipeline(symbols=symbols, source=source)
        results = pipeline.history(start=date_str, end=date_str, interval="1D")
        # results: dict[symbol, DataFrame]
        for symbol, df in results.items():
            try:
                rows = upsert_price_history(df, symbol, source)
                _log_fetch(symbol, "success", rows, None, source)
                success_list.append(symbol)
                logger.info(f"Pipeline OK: {symbol} — {rows} row(s)")
            except Exception as exc:
                _log_fetch(symbol, "error", 0, str(exc), source)
                failed_list.append(symbol)
                logger.error(f"Pipeline upsert FAILED: {symbol} — {exc}")

        return True, success_list, failed_list

    except ImportError:
        logger.info("vnstock_pipeline not available — using sequential fetch")
    except Exception as exc:
        logger.warning(f"Pipeline error ({exc}) — falling back to sequential fetch")

    # Sequential fallback
    success_list, failed_list = _fetch_sequential(symbols, date_str, source)
    return False, success_list, failed_list


def _fetch_sequential(
    symbols: list[str],
    date_str: str,
    source: str,
) -> tuple[list[str], list[str]]:
    """Sequential fetch — one symbol at a time."""
    success_list: list[str] = []
    failed_list: list[str] = []
    for symbol in symbols:
        ok, _ = _fetch_one(symbol, date_str, source)
        if ok:
            success_list.append(symbol)
        else:
            failed_list.append(symbol)
    return success_list, failed_list


def _fetch_one(
    symbol: str,
    date_str: str,
    source: str,
    max_retries: int = 3,
    backoff_seconds: list | None = None,
) -> tuple:
    """
    Fetch and upsert a single symbol with retry logic.

    Retries up to max_retries times on failure, with exponential backoff.
    Default backoff: 5s -> 10s -> 20s.

    Returns (success, error_message).
    """
    if backoff_seconds is None:
        backoff_seconds = [5, 10, 20]

    last_error = None

    for attempt in range(1, max_retries + 1):
        try:
            df = fetch_price_history(symbol, date_str, date_str, source)
            rows = upsert_price_history(df, symbol, source)
            _log_fetch(symbol, "success", rows, None, source)
            logger.info(f"EOD OK: {symbol} -- {rows} row(s) upserted (attempt {attempt})")
            return True, None
        except Exception as exc:
            last_error = str(exc)
            if attempt < max_retries:
                wait = backoff_seconds[attempt - 1]
                logger.warning(
                    f"EOD attempt {attempt}/{max_retries} FAILED: {symbol} -- {last_error} "
                    f"-- retrying in {wait}s"
                )
                time.sleep(wait)
            else:
                logger.error(
                    f"EOD FAILED after {max_retries} attempts: {symbol} -- {last_error}"
                )

    _log_fetch(symbol, "error", 0, last_error, source)
    return False, last_error


# ── Internal helpers ─────────────────────────────────────────────────────────

def _log_fetch(
    symbol: str,
    status: str,
    rows_inserted: int,
    error_message: str | None,
    source: str,
) -> None:
    """Write a row to fetch_log."""
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO fetch_log
                        (symbol, fetched_at, status, rows_inserted,
                         error_message, source, duration_ms)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        symbol.upper(),
                        datetime.now(tz=timezone.utc),
                        status,
                        rows_inserted,
                        error_message,
                        source,
                        0,
                    ),
                )
            conn.commit()
    except Exception as exc:
        logger.error(f"Failed to write fetch_log for {symbol}: {exc}")


def _log_run(
    triggered_by: str,
    total: int,
    success: int,
    failed: int,
    duration_ms: int,
    status: str,
    error_message: str | None = None,
) -> None:
    """Insert a row into scheduler_run table."""
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO scheduler_run
                        (triggered_by, symbols_total, symbols_success,
                         symbols_failed, duration_ms, status, error_message)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (triggered_by, total, success, failed,
                     duration_ms, status, error_message),
                )
            conn.commit()
    except Exception as exc:
        logger.error(f"Failed to insert scheduler_run record: {exc}")
