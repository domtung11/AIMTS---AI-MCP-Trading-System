"""
scheduler.py -- Standalone APScheduler process.

Run this SEPARATELY from server.py:
  python scheduler.py

Jobs:
  - 09:00 ICT Mon-Fri: clear analyst RAM cache (fresh start each trading day)
  - 14:55 ICT Mon-Fri: warm-up job (pre-heat DB connection before EOD)
  - 15:00 ICT Mon-Fri: EOD price fetch + RSI/MACD computation

Results are logged to:
  - logs/scheduler.log  (file, persistent, rotating 5MB x 3)
  - stderr              (terminal, real-time)
  - PostgreSQL          (scheduler_run + fetch_log tables)

NOTE: This process does NOT communicate with server.py via any IPC.
Both processes share the same PostgreSQL database and watchlist.json.
"""

import os
import sys
import logging
from pathlib import Path
from logging.handlers import RotatingFileHandler

# -- Encoding fix (Windows CP1252 -> UTF-8) ------------------------------------
# `write_through=True` is load-bearing: without it, reconfigure() switches
# stderr to a buffered TextIOWrapper that pile up small writes in an 8KB
# buffer. Symmetry with server.py — even though scheduler.py has its own
# RotatingFileHandler (so file logs work either way), the stderr handler
# would otherwise be stuck in buffered mode.
os.environ["PYTHONIOENCODING"] = "utf-8"
sys.stdout.reconfigure(encoding="utf-8", line_buffering=True, write_through=True)
sys.stderr.reconfigure(encoding="utf-8", line_buffering=True, write_through=True)

# -- Add project root so `modules.*` imports work ------------------------------
sys.path.insert(0, str(Path(__file__).parent))

# -- Log directory -------------------------------------------------------------
LOG_DIR = Path(__file__).parent / "logs"
LOG_DIR.mkdir(exist_ok=True)
LOG_FILE = LOG_DIR / "scheduler.log"

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
LOG_DATE   = "%Y-%m-%d %H:%M:%S"

# -- Root logger ---------------------------------------------------------------
root_logger = logging.getLogger()
root_logger.setLevel(logging.INFO)

# Handler 1: stderr (terminal, real-time)
stderr_handler = logging.StreamHandler(sys.stderr)
stderr_handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE))
root_logger.addHandler(stderr_handler)

# Handler 2: rotating file (max 5MB x 3 files = 15MB total)
file_handler = RotatingFileHandler(
    LOG_FILE,
    maxBytes=5 * 1024 * 1024,
    backupCount=3,
    encoding="utf-8",
)
file_handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE))
root_logger.addHandler(file_handler)

logger = logging.getLogger("scheduler")

# -- Imports -------------------------------------------------------------------
from modules.auth import startup  # noqa: E402
from config import get_settings  # noqa: E402

from apscheduler.schedulers.blocking import BlockingScheduler  # noqa: E402
from apscheduler.triggers.cron import CronTrigger             # noqa: E402
import pytz                                                    # noqa: E402

from modules.eod_job import run_eod_job                       # noqa: E402
from modules.watchlist import get_symbols                      # noqa: E402
from modules.analyst import _price_cache                      # noqa: E402
from modules.auth import ping_db                              # noqa: E402

ICT = pytz.timezone("Asia/Ho_Chi_Minh")


def scheduled_db_keepalive():
    """
    Send SELECT 1 to PostgreSQL to prevent idle/zombie TCP connections.
    Runs every DB_KEEPALIVE_INTERVAL_MINUTES (default 30 min).
    Non-critical — failure is logged as warning, never raises.
    """
    logger.info("DB keepalive job triggered")
    ping_db()


def scheduled_cache_clear():
    """
    Clear analyst RAM cache every morning at 09:00 ICT.
    Ensures each trading day starts with fresh data — no stale
    price history carried over from the previous session.
    """
    symbols_cleared = list(_price_cache.keys())
    _price_cache.clear()
    logger.info("=" * 60)
    logger.info("RAM cache auto-cleared at 09:00 ICT")
    logger.info(f"Cleared {len(symbols_cleared)} symbol(s): {symbols_cleared}")
    logger.info("=" * 60)


def scheduled_warmup():
    """
    Warm-up job: runs 5 minutes before EOD to wake up DB connection
    and vnstock auth — prevents cold-start timeout on the EOD fetch.
    Also pre-flights the TimesFM microservice (starts it if down) so the
    EOD and prediction jobs don't hit an unreachable service when Claude
    Desktop is closed.
    """
    logger.info("=" * 60)
    logger.info("Warm-up job triggered -- pre-heating DB connection")
    try:
        from modules.storage import get_cache_status
        result = get_cache_status("VCB")
        logger.info(f"Warm-up OK -- DB responded, VCB cache status: has_data={result.get('has_data')}")
    except Exception as exc:
        logger.warning(f"Warm-up failed (non-critical): {exc}")

    if get_settings().timesfm_enabled:
        try:
            from modules.timesfm_launcher import ensure_timesfm_running
            if ensure_timesfm_running():
                logger.info("TimesFM pre-flight OK")
            else:
                logger.warning("TimesFM pre-flight failed (non-critical) -- prediction jobs will skip")
        except Exception as exc:
            logger.warning(f"TimesFM pre-flight raised (non-critical): {exc}")

    logger.info("=" * 60)


def scheduled_eod():
    """Wrapper called by APScheduler -- triggered_by='scheduler'."""
    symbols = get_symbols()
    logger.info("=" * 60)
    logger.info("EOD job triggered by scheduler")
    logger.info(f"Watchlist: {len(symbols)} symbols -- {', '.join(symbols)}")
    logger.info("=" * 60)

    try:
        result = run_eod_job(triggered_by="scheduler")

        logger.info("-" * 60)
        logger.info(f"Date        : {result.get('date')}")
        logger.info(f"Status      : {result.get('status', '').upper()}")
        logger.info(f"Method      : {result.get('fetch_method', 'sequential')}")
        logger.info(f"Total       : {result.get('symbols_total')} symbols")
        logger.info(f"Success ({result.get('symbols_success'):>2}) : {result.get('success', [])}")
        logger.info(f"Failed  ({result.get('symbols_failed'):>2}) : {result.get('failed', [])}")
        logger.info(f"Duration    : {result.get('duration_ms')} ms")

        if result.get("status") == "skipped":
            logger.info(f"Skip reason : {result.get('reason')}")

        logger.info("-" * 60)

    except Exception as exc:
        logger.error(f"Scheduled EOD job raised an exception: {exc}", exc_info=True)


def scheduled_prediction():
    """Post-EOD TimesFM prediction for watchlist symbols."""
    logger.info("=" * 60)
    logger.info("TimesFM prediction job triggered by scheduler")
    logger.info("=" * 60)
    try:
        # Backup pre-flight: warmup normally started TimesFM 10 minutes ago,
        # but if the scheduler started late or the service died since then,
        # this is our last chance to bring it up before predict_batch fires.
        from modules.timesfm_launcher import ensure_timesfm_running
        ensure_timesfm_running()

        from modules.predictor import predict_batch
        symbols = get_symbols()
        result = predict_batch(symbols)
        logger.info("-" * 60)
        logger.info(f"Status      : {result.get('status', '').upper()}")
        logger.info(f"Success     : {result.get('success', 0)} symbols")
        logger.info(f"Failed      : {result.get('failed', 0)} symbols")
        logger.info(f"Skipped     : {len(result.get('skipped', []))} symbols")
        logger.info(f"Duration    : {result.get('duration_ms', 0)} ms")
        if result.get("errors"):
            logger.warning(f"Errors      : {result['errors']}")
        logger.info("-" * 60)
    except Exception as exc:
        logger.error(f"Scheduled prediction raised an exception: {exc}", exc_info=True)


def scheduled_timesfm_keepalive():
    """Ensure TimesFM service is running (interval-based, runs all week).

    Complements the Mon-Fri warmup job by covering weekends and the
    window between scheduler boot and 15:10. Idempotent: if the service
    is already up, this is just a cheap HTTP /health probe. If the
    service is down, ensure_timesfm_running() respawns the subprocess.
    """
    try:
        from modules.timesfm_launcher import ensure_timesfm_running
        if ensure_timesfm_running():
            logger.debug("TimesFM keepalive OK")
        else:
            logger.warning("TimesFM keepalive failed -- service unreachable")
    except Exception as exc:
        logger.warning(f"TimesFM keepalive raised (non-critical): {exc}")


def scheduled_news_crawl():
    """Post-EOD news crawl for watchlist symbols."""
    logger.info("=" * 60)
    logger.info("News crawl job triggered by scheduler")
    logger.info("=" * 60)
    try:
        from modules.news import run_news_crawl
        result = run_news_crawl(triggered_by="scheduler")
        logger.info("-" * 60)
        logger.info(f"Status      : {result.get('status', '').upper()}")
        logger.info(f"Fetched     : {result.get('articles_fetched', 0)} articles")
        logger.info(f"Matched     : {result.get('articles_matched', 0)} to symbols")
        logger.info(f"Sites       : {result.get('sites_crawled', [])}")
        logger.info(f"Duration    : {result.get('duration_ms')} ms")
        if result.get("errors"):
            logger.warning(f"Errors      : {result['errors']}")
        logger.info("-" * 60)
    except Exception as exc:
        logger.error(f"Scheduled news crawl raised an exception: {exc}", exc_info=True)


def scheduled_retention_cleanup():
    """Weekly DB retention prune. Runs Sundays at 04:00 ICT.

    Prunes derived-signal + audit-log tables according to
    modules.retention.RETENTION_DAYS. price_history and news_articles are
    NOT touched (price_history is intrinsic; news has its own retention).
    """
    logger.info("=" * 60)
    logger.info("Retention cleanup job triggered by scheduler")
    logger.info("=" * 60)
    try:
        from modules.retention import prune_old_rows
        result = prune_old_rows()
        logger.info("-" * 60)
        logger.info(f"Status        : {result.get('status', '').upper()}")
        logger.info(f"Total deleted : {result.get('total_deleted', 0)} rows")
        logger.info(f"Duration      : {result.get('duration_ms', 0)} ms")
        for table, info in result.get("tables", {}).items():
            logger.info(
                f"  {table:<16}: {info.get('deleted', 0):>7d} rows  "
                f"(retain {info.get('retention_days', '?')}d, {info.get('status', '?')})"
            )
        logger.info("-" * 60)
    except Exception as exc:
        logger.error(f"Scheduled retention cleanup raised an exception: {exc}", exc_info=True)


if __name__ == "__main__":
    logger.info("=" * 60)
    logger.info("VnStock Scheduler starting")
    logger.info(f"Log file    : {LOG_FILE}")
    logger.info("=" * 60)

    # Auth + DB init (runs all migrations via init_db -> glob('*.sql'))
    startup()

    # Fix 1: Start TimesFM on scheduler boot so it's available all day,
    # not just after the 15:10 warmup. Closes the "scheduler up since
    # 08:00, TimesFM not running until 15:10" gap. Non-blocking on failure.
    if get_settings().timesfm_enabled:
        try:
            from modules.timesfm_launcher import ensure_timesfm_running
            if ensure_timesfm_running():
                logger.info("TimesFM started at scheduler boot")
            else:
                logger.warning("TimesFM boot-time start failed (non-critical) -- keepalive will retry")
        except Exception as exc:
            logger.warning(f"TimesFM boot-time start raised (non-critical): {exc}")

    # Load settings + parse HH:MM times
    _settings = get_settings()
    _eod_hour, _eod_minute = [int(x) for x in _settings.scheduler_eod_time.split(":")]
    _clear_hour, _clear_minute = [int(x) for x in _settings.scheduler_cache_clear_time.split(":")]

    # Log watchlist on startup
    symbols = get_symbols()
    logger.info(f"Watchlist   : {len(symbols)} symbols -- {', '.join(symbols)}")
    logger.info(f"Cache clear scheduled -- runs Mon-Fri at {_settings.scheduler_cache_clear_time} ICT")
    logger.info(f"Warm-up job scheduled -- runs Mon-Fri at {_eod_hour:02d}:{max(0, _eod_minute - 5):02d} ICT")
    logger.info(f"EOD job scheduled    -- runs Mon-Fri at {_settings.scheduler_eod_time} ICT")
    _news_minute = _eod_minute + 2
    _news_hour = _eod_hour
    if _news_minute >= 60:
        _news_minute -= 60
        _news_hour += 1
    logger.info(f"News crawl scheduled -- runs Mon-Fri at {_news_hour:02d}:{_news_minute:02d} ICT")
    _pred_minute = _eod_minute + 5
    _pred_hour = _eod_hour
    if _pred_minute >= 60:
        _pred_minute -= 60
        _pred_hour += 1
    if _settings.timesfm_enabled:
        logger.info(f"Prediction scheduled -- runs Mon-Fri at {_pred_hour:02d}:{_pred_minute:02d} ICT")
    else:
        logger.info("Prediction job disabled (TIMESFM_ENABLED=false)")
    if _settings.db_keepalive_interval_minutes > 0:
        logger.info(f"DB keepalive scheduled -- every {_settings.db_keepalive_interval_minutes} min")
    else:
        logger.info("DB keepalive disabled (DB_KEEPALIVE_INTERVAL_MINUTES=0)")
    if _settings.timesfm_enabled and _settings.timesfm_keepalive_interval_minutes > 0:
        logger.info(
            f"TimesFM keepalive scheduled -- every {_settings.timesfm_keepalive_interval_minutes} min (all week)"
        )
    elif _settings.timesfm_enabled:
        logger.info("TimesFM keepalive disabled (TIMESFM_KEEPALIVE_INTERVAL_MINUTES=0)")
    if _settings.retention_enabled:
        logger.info("Retention cleanup scheduled -- runs Sun 04:00 ICT")
    else:
        logger.info("Retention cleanup disabled (RETENTION_ENABLED=false)")
    logger.info("Press Ctrl+C to stop")

    # Build scheduler
    scheduler = BlockingScheduler(timezone=ICT)

    # Job 1: Clear RAM cache every trading day
    scheduler.add_job(
        scheduled_cache_clear,
        trigger=CronTrigger(
            hour=_clear_hour,
            minute=_clear_minute,
            timezone=ICT,
            day_of_week="mon-fri",
        ),
        id="cache_clear",
        name="RAM Cache Clear",
        misfire_grace_time=3600,
        coalesce=True,
    )

    # Job 2: Warm-up -- 5 minutes before EOD to pre-heat DB connection
    warmup_minute = _eod_minute - 5
    warmup_hour = _eod_hour
    if warmup_minute < 0:
        warmup_minute += 60
        warmup_hour -= 1

    scheduler.add_job(
        scheduled_warmup,
        trigger=CronTrigger(
            hour=warmup_hour,
            minute=warmup_minute,
            timezone=ICT,
            day_of_week="mon-fri",
        ),
        id="warmup",
        name="Pre-EOD Warm-up",
        misfire_grace_time=120,
        coalesce=True,
    )

    # Job 3: EOD price fetch every trading day
    scheduler.add_job(
        scheduled_eod,
        trigger=CronTrigger(
            hour=_eod_hour,
            minute=_eod_minute,
            timezone=ICT,
            day_of_week="mon-fri",
        ),
        id="eod_fetch",
        name="EOD Price Fetch",
        misfire_grace_time=3600,
        coalesce=True,
    )

    # Job 5: Post-EOD news crawl (2 minutes after EOD)
    scheduler.add_job(
        scheduled_news_crawl,
        trigger=CronTrigger(
            hour=_news_hour,
            minute=_news_minute,
            timezone=ICT,
            day_of_week="mon-fri",
        ),
        id="news_crawl",
        name="Post-EOD News Crawl",
        misfire_grace_time=3600,
        coalesce=True,
    )

    # Job 6: TimesFM predictions (5 minutes after EOD)
    if _settings.timesfm_enabled:
        scheduler.add_job(
            scheduled_prediction,
            trigger=CronTrigger(
                hour=_pred_hour,
                minute=_pred_minute,
                timezone=ICT,
                day_of_week="mon-fri",
            ),
            id="prediction",
            name="TimesFM Prediction",
            misfire_grace_time=3600,
            coalesce=True,
        )

    # Job 4: DB keepalive -- interval-based, runs all week
    if _settings.db_keepalive_interval_minutes > 0:
        scheduler.add_job(
            scheduled_db_keepalive,
            trigger="interval",
            minutes=_settings.db_keepalive_interval_minutes,
            id="db_keepalive",
            name="DB Keepalive",
            misfire_grace_time=60,
            coalesce=True,
        )

    # Job 7: TimesFM keepalive -- interval-based, runs all week (incl. weekends)
    # Closes the crash-recovery gap between Mon-Fri warmup runs; ensures
    # ad-hoc predictions (e.g. include_predictions=True in onboarding) find
    # a live service whenever the scheduler process is up.
    if _settings.timesfm_enabled and _settings.timesfm_keepalive_interval_minutes > 0:
        scheduler.add_job(
            scheduled_timesfm_keepalive,
            trigger="interval",
            minutes=_settings.timesfm_keepalive_interval_minutes,
            id="timesfm_keepalive",
            name="TimesFM Keepalive",
            misfire_grace_time=60,
            coalesce=True,
        )

    # Job 8: Retention cleanup -- weekly Sunday 04:00 ICT.
    # Prunes derived-signal + audit-log tables per modules.retention.RETENTION_DAYS.
    # Sunday 04:00 = low-traffic; misfire grace 1h handles weekend power blips.
    if _settings.retention_enabled:
        scheduler.add_job(
            scheduled_retention_cleanup,
            trigger=CronTrigger(
                hour=4,
                minute=0,
                timezone=ICT,
                day_of_week="sun",
            ),
            id="retention_cleanup",
            name="Retention Cleanup",
            misfire_grace_time=3600,
            coalesce=True,
        )

    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Scheduler stopped by user")
        logger.info("=" * 60)
