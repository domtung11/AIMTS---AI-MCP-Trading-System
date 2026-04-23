"""scripts/bootstrap.py -- One-shot data bootstrap for a fresh AIMTS machine.

Run ONCE, BEFORE starting scheduler.py / server.py. Populates price history,
foreign flow, volume signals, RSI/MACD, TimesFM predictions and an initial
news crawl for every symbol in watchlist.json.

Idempotent -- safe to re-run. Symbols that already have >= threshold (default
500) rows in price_history are skipped unless --force is given.

Usage (Windows):
    & "C:\\Users\\<you>\\.venv\\Scripts\\python.exe" scripts\\bootstrap.py

Usage (Mac):
    ./.venv/bin/python scripts/bootstrap.py

Common flags:
    --force               Re-onboard symbols that already have >= threshold rows
    --symbols VCB,FPT     Bootstrap a comma-separated subset
    --skip-predictions    Skip the TimesFM prediction step
    --skip-news           Skip the news crawl
    --threshold N         Override the "already bootstrapped" row-count (500)
    --dry-run             Plan only -- no DB writes, no API calls
"""

import os
import sys
import time
import logging
import argparse
from pathlib import Path
from logging.handlers import RotatingFileHandler

# -- Encoding fix (Windows CP1252 -> UTF-8); mirror scheduler.py -----------------
os.environ["PYTHONIOENCODING"] = "utf-8"
sys.stdout.reconfigure(encoding="utf-8", line_buffering=True, write_through=True)
sys.stderr.reconfigure(encoding="utf-8", line_buffering=True, write_through=True)

# -- Add project root so `modules.*` imports work --------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

# -- Log directory ---------------------------------------------------------------
LOG_DIR = PROJECT_ROOT / "logs"
LOG_DIR.mkdir(exist_ok=True)
LOG_FILE = LOG_DIR / "bootstrap.log"

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
LOG_DATE = "%Y-%m-%d %H:%M:%S"

# Configure root logger with stderr + rotating file handlers
_root = logging.getLogger()
_root.setLevel(logging.INFO)
if not _root.handlers:
    _stderr_h = logging.StreamHandler(sys.stderr)
    _stderr_h.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE))
    _root.addHandler(_stderr_h)

    _file_h = RotatingFileHandler(
        LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    _file_h.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE))
    _root.addHandler(_file_h)

logger = logging.getLogger("bootstrap")


# -- Argparse --------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bootstrap.py",
        description=(
            "One-shot data bootstrap for fresh AIMTS deployment. "
            "Loads 1100d price + 100d foreign flow + 100d volume + signals + "
            "TimesFM predictions + one news crawl for every watchlist symbol."
        ),
    )
    parser.add_argument(
        "--force", action="store_true",
        help="Re-onboard symbols that already have >= threshold rows",
    )
    parser.add_argument(
        "--symbols", type=str, default="",
        help="Comma-separated subset (e.g. 'VCB,FPT'). Default: full watchlist.",
    )
    parser.add_argument(
        "--skip-predictions", action="store_true",
        help="Skip the TimesFM prediction step",
    )
    parser.add_argument(
        "--skip-news", action="store_true",
        help="Skip the news crawl",
    )
    parser.add_argument(
        "--threshold", type=int, default=500,
        help="Minimum price_history rows to consider a symbol bootstrapped (default 500)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Plan only -- no DB writes, no API calls",
    )
    return parser


# -- Main ------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    """Parse args, run bootstrap, return shell exit code.

    Exit codes:
      0 -- all onboarded successfully (or nothing to do)
      1 -- one or more symbols failed to onboard
    """
    args = _build_parser().parse_args(argv)
    t_start = time.time()

    logger.info("=" * 60)
    logger.info(
        "Bootstrap starting -- force=%s dry_run=%s skip_predictions=%s skip_news=%s threshold=%d",
        args.force, args.dry_run, args.skip_predictions, args.skip_news, args.threshold,
    )

    # Step 1: auth + DB init (runs migrations on fresh machine)
    if not args.dry_run:
        try:
            from modules.auth import startup
            startup()
            logger.info("Auth + DB init done")
        except Exception as exc:
            logger.error("Auth/DB init failed: %s", exc)
            return 2

    # Step 2: build target list
    if args.symbols.strip():
        targets = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
        logger.info("Targets from --symbols: %s", targets)
    else:
        from modules.watchlist import get_symbols
        targets = get_symbols()
        logger.info("Targets from watchlist.json: %d symbols", len(targets))

    if not targets:
        logger.warning("No target symbols -- nothing to do")
        return 0

    # Step 3: per-symbol row-count gate (skip already-bootstrapped)
    from modules.storage import get_cache_status
    needs_onboard: list[str] = []
    skipped: list[dict] = []
    for sym in targets:
        try:
            cache = get_cache_status(sym)
            rows = int(cache.get("rows", 0) or 0)
        except Exception as exc:
            logger.warning("Cache-status check failed for %s: %s -- treating as not bootstrapped", sym, exc)
            rows = 0

        if rows >= args.threshold and not args.force:
            skipped.append({"symbol": sym, "rows": rows})
            logger.info(
                "Skipping %s (rows=%d >= threshold=%d). Use --force to re-onboard.",
                sym, rows, args.threshold,
            )
        else:
            needs_onboard.append(sym)

    logger.info(
        "Onboarding plan: %d symbol(s) to bootstrap, %d already bootstrapped",
        len(needs_onboard), len(skipped),
    )

    # Step 4: onboarding loop
    onboard_results: list[dict] = []
    if args.dry_run:
        for sym in needs_onboard:
            logger.info("[DRY-RUN] Would onboard %s", sym)
    else:
        from modules.onboarding import onboard_symbol
        for i, sym in enumerate(needs_onboard, 1):
            logger.info("[%d/%d] Onboarding %s ...", i, len(needs_onboard), sym)
            try:
                res = onboard_symbol(sym, force=args.force)
                onboard_results.append(res)
                logger.info(
                    "[%d/%d] %s onboarded -- price=%d FF=%d vol=%d signals=%s",
                    i, len(needs_onboard), sym,
                    res.get("price_rows", 0), res.get("ff_rows", 0),
                    res.get("vol_rows", 0), res.get("signals"),
                )
            except Exception as exc:
                logger.error("Onboard failed for %s: %s", sym, exc)
                onboard_results.append({"symbol": sym, "error": str(exc)})

    # Step 5: TimesFM predictions (best-effort)
    prediction_result: dict = {"status": "skipped"}
    if not args.skip_predictions and not args.dry_run:
        try:
            from config import get_settings
            if not get_settings().timesfm_enabled:
                logger.info("TimesFM disabled via config -- skipping predictions")
                prediction_result = {"status": "disabled"}
            else:
                from modules.timesfm_launcher import ensure_timesfm_running
                from modules.predictor import predict_batch

                if not ensure_timesfm_running():
                    logger.warning("TimesFM service unreachable -- skipping predictions")
                    prediction_result = {"status": "unreachable"}
                else:
                    logger.info("Running predict_batch for %d symbols ...", len(targets))
                    prediction_result = predict_batch(targets)
                    logger.info(
                        "Predictions done -- status=%s",
                        prediction_result.get("status"),
                    )
        except Exception as exc:
            logger.warning("Predictions failed (non-critical): %s", exc)
            prediction_result = {"status": "error", "error": str(exc)}
    elif args.dry_run:
        logger.info("[DRY-RUN] Would run predict_batch for %d symbols", len(targets))

    # Step 6: news crawl (best-effort)
    news_result: dict = {"status": "skipped"}
    if not args.skip_news and not args.dry_run:
        try:
            from modules.news import run_news_crawl
            logger.info("Running news crawl for %d symbols ...", len(targets))
            news_result = run_news_crawl(symbols=targets, triggered_by="bootstrap")
            logger.info(
                "News crawl done -- status=%s fetched=%d matched=%d",
                news_result.get("status"),
                news_result.get("articles_fetched", 0),
                news_result.get("articles_matched", 0),
            )
        except Exception as exc:
            logger.warning("News crawl failed (non-critical): %s", exc)
            news_result = {"status": "error", "error": str(exc)}
    elif args.dry_run:
        logger.info("[DRY-RUN] Would run news crawl for %d symbols", len(targets))

    # Step 7: summary
    duration_s = time.time() - t_start
    onboard_errors = [r for r in onboard_results if "error" in r]
    logger.info("=" * 60)
    logger.info("Bootstrap summary")
    logger.info("  targets           : %d", len(targets))
    logger.info("  onboarded         : %d", len(onboard_results) - len(onboard_errors))
    logger.info("  onboard errors    : %d", len(onboard_errors))
    logger.info("  skipped (existing): %d", len(skipped))
    logger.info("  predictions       : %s", prediction_result.get("status"))
    logger.info("  news              : %s", news_result.get("status"))
    logger.info("  duration          : %.1fs", duration_s)
    logger.info("=" * 60)

    return 0 if not onboard_errors else 1


if __name__ == "__main__":
    sys.exit(main())
