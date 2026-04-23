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
# GAP_LOOKBACK_DAYS stays at 7 for _detect_ff_gaps (FF has publish-delay concern,
# not outage recovery). _detect_gaps now uses MAX(time) per symbol bounded by
# GAP_MIN_LOOKBACK_DAYS (floor) and GAP_MAX_BACKFILL_DAYS (cap).
GAP_LOOKBACK_DAYS = 7
GAP_MIN_LOOKBACK_DAYS = 7     # floor -- always scan at least this many days
GAP_MAX_BACKFILL_DAYS = 90    # cap -- prevent runaway API calls after long outage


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
            logger.info(
                "No gaps detected (floor=%d, cap=%d days)",
                GAP_MIN_LOOKBACK_DAYS, GAP_MAX_BACKFILL_DAYS,
            )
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
    ff_gap_fill_result: dict = {}
    if success_list:
        try:
            from config import get_settings as _get_settings
            _cfg = _get_settings()
            if _cfg.foreign_flow_enabled:
                # Step 1: realtime snapshot via price_board (covers today).
                # Stable at 15:15 (30min after session close at 14:45). Faster
                # + more reliable than foreign_trade (which publishes hours late).
                from modules.foreign_flow import fetch_realtime_batch
                logger.info("Fetching foreign flow realtime for %d symbols", len(success_list))
                foreign_flow_results = fetch_realtime_batch(
                    success_list, today_str, source
                )
                logger.info(
                    "Foreign flow done -- success=%s, no_data=%s, failed=%s",
                    foreign_flow_results.get("success_count", 0),
                    foreign_flow_results.get("no_data_count", 0),
                    foreign_flow_results.get("failed_count", 0),
                )

                # Step 2: historical gap-fill via foreign_trade (recovers past
                # days missed due to scheduler outage). Option A safety net.
                try:
                    ff_gaps = _detect_ff_gaps(success_list)
                    if ff_gaps:
                        logger.info("Foreign flow historical gaps detected: %d symbols", len(ff_gaps))
                        ff_gap_fill_result = _fill_ff_gaps(ff_gaps, source)
                        logger.info(
                            "Foreign flow gap-fill -- filled=%s, failed=%s",
                            ff_gap_fill_result.get("filled", 0),
                            ff_gap_fill_result.get("failed", 0),
                        )
                    else:
                        logger.info("No foreign flow gaps in last %d days", GAP_LOOKBACK_DAYS)
                except Exception as gap_exc:
                    logger.warning("Foreign flow gap-fill skipped: %s", gap_exc)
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

def _get_last_price_date_per_symbol(symbols: list[str]) -> dict[str, date]:
    """Query MAX(time)::date per symbol from price_history.

    Returns:
        Dict {UPPER(symbol): last_date}. Symbols with zero rows are
        omitted (so callers can detect uninitialized symbols).
    """
    if not symbols:
        return {}

    sql = """
        SELECT symbol, MAX(time)::date AS last_date
        FROM price_history
        WHERE symbol = ANY(%s)
        GROUP BY symbol
    """
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, ([s.upper() for s in symbols],))
                rows = cur.fetchall()
        result: dict[str, date] = {}
        for r in rows:
            # RealDictCursor -> dict; plain cursor -> tuple. Support both.
            if isinstance(r, dict):
                result[r["symbol"]] = r["last_date"]
            else:
                result[r[0]] = r[1]
        return result
    except Exception as exc:
        logger.warning("Last-date query failed: %s", exc)
        return {}


def _detect_gaps(
    symbols: list[str],
    max_backfill_days: int = GAP_MAX_BACKFILL_DAYS,
    min_lookback_days: int = GAP_MIN_LOOKBACK_DAYS,
) -> dict[str, list[date]]:
    """
    Detect per-symbol price_history gaps based on each symbol's last row.

    Replaces the old fixed 7-day rolling window with a last-row-aware
    scan, so outages longer than a week are recovered automatically (up
    to the 90-day cap). Symbols with zero rows are skipped and logged as
    a warning — bootstrap.py should have initialized them.

    Behaviour:
      - No rows for symbol -> log warning, skip.
      - Has rows: start = max(last+1, yesterday - (cap-1)); additionally
        pulled back to yesterday - (floor-1) as a safety floor so small
        recent holes in otherwise up-to-date symbols are still caught.
      - If the true gap exceeds the cap, log ERROR with operator hint
        and still fill the last `max_backfill_days`.

    Args:
        symbols:           Stock tickers to check
        max_backfill_days: Upper bound on gap size we'll fill (default 90)
        min_lookback_days: Lower bound on scan window (default 7)

    Returns:
        Dict of {symbol: [missing_date, ...]}. Only symbols with gaps
        are included. Empty dict means no gaps found.
    """
    from modules.holiday import get_trading_days
    from modules.storage import get_existing_price_dates

    today = date.today()
    yesterday = today - timedelta(days=1)
    last_dates = _get_last_price_date_per_symbol(symbols)

    cap_start = yesterday - timedelta(days=max_backfill_days - 1)
    floor_start = yesterday - timedelta(days=min_lookback_days - 1)

    gaps: dict[str, list[date]] = {}
    for symbol in symbols:
        sym = symbol.upper()
        last = last_dates.get(sym)

        if last is None:
            logger.warning(
                "Gap-detect: %s has no price_history rows -- skipping "
                "(run scripts/bootstrap.py to initialize)",
                sym,
            )
            continue

        raw_start = last + timedelta(days=1)

        if raw_start < cap_start:
            logger.error(
                "Gap-detect: %s last_date=%s is %d days behind yesterday, "
                "capped at %d days (older gaps need manual bootstrap)",
                sym, last.isoformat(), (yesterday - last).days, max_backfill_days,
            )
            start = cap_start
        else:
            start = raw_start

        # Safety floor: always scan at least the last min_lookback_days
        start = min(start, floor_start)

        if start > yesterday:
            continue

        expected = set(get_trading_days(start, yesterday))
        if not expected:
            continue

        existing = get_existing_price_dates([sym], start, yesterday).get(sym, set())
        missing = sorted(expected - existing)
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


# ── Foreign flow gap detection and fill (independent of price gaps) ─────────

def _detect_ff_gaps(
    symbols: list[str],
    lookback_days: int = GAP_LOOKBACK_DAYS,
) -> dict[str, list[date]]:
    """
    Check the last N calendar days for missing foreign_flow rows.

    VCI often publishes foreign trade data with a delay (not ready at the
    15:00 EOD cut-off). This means today's fetch can return empty and the row
    is lost forever unless we re-check later. This function catches that by
    scanning the last N trading days.

    Args:
        symbols:       List of stock tickers to check
        lookback_days: Calendar days to look back (default 7)

    Returns:
        Dict of {symbol: [missing_date, ...]}. Only symbols with gaps
        are included. Empty dict means no gaps found.
    """
    from modules.auth import get_db_connection
    from modules.holiday import get_trading_days

    today = date.today()
    start = today - timedelta(days=lookback_days)

    # Include today — if trading day AND API has published, gap-fill recovers it
    expected = set(get_trading_days(start, today))
    if not expected:
        return {}

    sql = """
        SELECT symbol, flow_date
        FROM foreign_flow
        WHERE flow_date >= %s AND flow_date <= %s
          AND symbol = ANY(%s)
    """
    try:
        existing: dict[str, set[date]] = {s.upper(): set() for s in symbols}
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (start, today, [s.upper() for s in symbols]))
                for row in cur.fetchall():
                    existing.setdefault(row["symbol"], set()).add(row["flow_date"])
    except Exception as exc:
        logger.warning("FF gap detection DB query failed: %s", exc)
        return {}

    gaps: dict[str, list[date]] = {}
    for symbol in symbols:
        sym = symbol.upper()
        missing = sorted(expected - existing.get(sym, set()))
        if missing:
            gaps[sym] = missing
    return gaps


def _fill_ff_gaps(
    gaps: dict[str, list[date]],
    source: str,
) -> dict:
    """
    Backfill missing foreign_flow rows via fetch_and_store over [min..max] range.

    One API call per symbol (range query), not per missing date, to minimise
    load. Uses fetch_and_store so no_data/error handling is consistent with
    the main fetch path.

    Args:
        gaps:   Dict of {symbol: [missing_date, ...]}
        source: Data source (typically 'VCI')

    Returns:
        Summary dict with filled/failed counts and per-symbol details.
    """
    if not gaps:
        return {"filled": 0, "failed": 0, "details": []}

    from modules.foreign_flow import fetch_and_store, compute_flow_signals

    filled = 0
    failed = 0
    details: list[dict] = []

    for symbol, missing_dates in gaps.items():
        start_str = min(missing_dates).isoformat()
        end_str = max(missing_dates).isoformat()
        try:
            result = fetch_and_store(symbol, start_str, end_str, source)
            rows_saved = result.get("rows_saved", 0)
            status = result.get("status")
            if rows_saved > 0:
                # Recompute signals for each newly-filled date
                for d in missing_dates:
                    try:
                        compute_flow_signals(symbol, target_date=d, force=True)
                    except Exception as sig_exc:
                        logger.warning("FF gap-fill signal recompute %s %s failed: %s",
                                       symbol, d, sig_exc)
                logger.info(
                    "FF gap-fill OK: %s — %d rows (%s to %s, %d gap dates)",
                    symbol, rows_saved, start_str, end_str, len(missing_dates),
                )
                filled += 1
                details.append({
                    "symbol": symbol, "rows": rows_saved,
                    "gap_dates": len(missing_dates), "status": "ok",
                })
            else:
                # API still empty -> log but don't count as failure (upstream delay)
                logger.info(
                    "FF gap-fill no-data: %s — %s (%s to %s, %d gap dates still open)",
                    symbol, status, start_str, end_str, len(missing_dates),
                )
                details.append({
                    "symbol": symbol, "rows": 0,
                    "gap_dates": len(missing_dates), "status": status or "no_data",
                })
        except Exception as exc:
            logger.warning("FF gap-fill FAILED: %s — %s", symbol, exc)
            failed += 1
            details.append({
                "symbol": symbol, "rows": 0,
                "gap_dates": len(missing_dates), "status": "error",
                "error": str(exc),
            })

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
