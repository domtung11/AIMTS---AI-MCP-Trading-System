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
from datetime import date, datetime, timezone

from modules.auth import get_db_connection
from modules.fetcher import fetch_price_history
from modules.storage import upsert_price_history
from modules.watchlist import get_symbols, get_source
from modules.holiday import is_trading_day

logger = logging.getLogger(__name__)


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
        "predictions": prediction_results,
    }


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
