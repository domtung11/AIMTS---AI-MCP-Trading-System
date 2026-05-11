import sys
import os
import logging
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from logging.handlers import RotatingFileHandler
from modules.watchlist import (
    add_symbol,
    remove_symbol,
    load_watchlist,
    get_symbols,
    get_special_interest,
    add_special_interest as _add_special_interest,
    remove_special_interest as _remove_special_interest,
)
from modules.eod_job import run_eod_job
from modules.holiday import get_upcoming_holidays
from modules.analyst import get_latest_signals, get_latest_price, compute_signals, _price_cache
from modules.storage import fetch_ohlcv as _fetch_ohlcv
from modules.news import get_news_for_symbol, search_news_articles, run_news_crawl
from modules.alerter import send_telegram_alert
from modules.predictor import (
    predict_symbol as _predict_symbol,
    get_latest_predictions,
    check_service_health as _check_timesfm_health,
)
from modules.foreign_flow import (
    get_latest_flow,
    fetch_and_store as _ff_fetch_and_store,
    compute_flow_signals as _ff_compute_signals,
)
from modules.volume_confirm import (
    get_latest_volume,
    compute_volume_signals as _vol_compute_signals,
)
from modules.scoring import (
    compute_score as _compute_score,
    compute_rr as _compute_rr,
    position_pct_for as _position_pct_for,
    apply_conviction_adjustments as _apply_conviction_adjustments,
    passes_short_gate as _passes_short_gate,
    MIN_ACCEPTABLE_RR as _MIN_ACCEPTABLE_RR,
)
from modules.conflicts import (
    detect_conflicts as _detect_conflicts,
    detect_cross_agent_disagreements as _detect_cross_agent_disagreements,
)
from modules.cleaning import (
    clean_symbol_data as _clean_symbol_data,
    summarize_status as _summarize_status,
)
from modules.news_filter import (
    filter_by_recency as _filter_news_by_recency,
    enforce_source_diversity as _enforce_news_source_diversity,
    format_published_at as _format_published_at,
    attach_matched_symbol as _attach_matched_symbol,
)

# Fix Windows encoding FIRST before anything else.
# `write_through=True` is load-bearing: without it, reconfigure() switches
# stderr to a buffered TextIOWrapper, and logger entries pile up in an 8KB
# buffer that never flushes during normal MCP tool calls (each emit is too
# small to refill the buffer). Result: only startup entries reach Claude
# Desktop's log file, all subsequent tool-call logs disappear into the void
# until process shutdown. Combined with line_buffering=True for print() calls.
os.environ["PYTHONIOENCODING"] = "utf-8"
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', line_buffering=True, write_through=True)
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8', line_buffering=True, write_through=True)

from config import get_settings
from modules.auth import startup
from modules.fetcher import (
    fetch_price_history as _fetch_price,
    fetch_company_info as _fetch_company,
    fetch_financial_report as _fetch_finance,
    fetch_price_board as _fetch_board,
)
from modules.storage import (
    upsert_price_history,
    get_latest_fetch as _get_latest,
    get_cache_status as _get_cache,
    query_db as _query_db,
)
# Sprint 5b.5 — dashboard renderer (data-layer split). Claude emits the
# data dict; the server injects it into renderers/template.html.
from renderers.render_html import render as _render_dashboard_impl

# ── Logging setup ─────────────────────────────────────────────────────────────
# Two handlers (defense in depth):
#   1. stderr  -> captured by Claude Desktop into mcp-server-vnstock.log
#   2. project-side RotatingFileHandler -> logs/mcp-server.log
# The file handler ensures we always have logs even if Claude Desktop's
# stderr pipe reader stalls or its log capture changes between releases.
# Mirrors the proven pattern in scheduler.py.
LOG_DIR = Path(__file__).parent / "logs"
LOG_DIR.mkdir(exist_ok=True)
LOG_FILE = LOG_DIR / "mcp-server.log"

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
_root_logger = logging.getLogger()
_root_logger.setLevel(logging.INFO)

# Avoid duplicate handlers if module is re-imported (e.g. via start_with_timesfm.py)
if not any(isinstance(h, RotatingFileHandler) for h in _root_logger.handlers):
    _stderr_handler = logging.StreamHandler(sys.stderr)
    _stderr_handler.setFormatter(logging.Formatter(LOG_FORMAT))
    _root_logger.addHandler(_stderr_handler)

    _file_handler = RotatingFileHandler(
        LOG_FILE,
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    _file_handler.setFormatter(logging.Formatter(LOG_FORMAT))
    _root_logger.addHandler(_file_handler)

logger = logging.getLogger(__name__)
settings = get_settings()

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:
    from fastmcp import FastMCP

mcp = FastMCP("vnstock-mcp")

# ── OHLCV RAM cache ───────────────────────────────────────────────────────────
# Structure: { "VCB_30": {"data": list[dict], "cached_at": datetime} }
# Key format: f"{symbol}_{days}"
# TTL: 1 hour — auto-expires, resets on process restart

OHLCV_CACHE_TTL_SECONDS = get_settings().ohlcv_cache_ttl_minutes * 60
_ohlcv_cache: dict[str, dict] = {}


def _ohlcv_cache_key(symbol: str, days: int) -> str:
    return f"{symbol.upper()}_{days}"


def _is_ohlcv_cache_valid(key: str) -> bool:
    entry = _ohlcv_cache.get(key)
    if entry is None:
        return False
    age = (datetime.now(tz=timezone.utc) - entry["cached_at"]).total_seconds()
    return age < OHLCV_CACHE_TTL_SECONDS


# ── MCP Tools ─────────────────────────────────────────────────────────────────

@mcp.tool()
def fetch_price_history(symbol: str, start: str, end: str, source: str = "VCI") -> dict:
    """Get historical OHLCV price data and save to PostgreSQL.
    Args:
        symbol: Stock ticker e.g. 'VCB', 'ACB'
        start: Start date YYYY-MM-DD
        end: End date YYYY-MM-DD
        source: Data source VCI or KBS
    """
    df = _fetch_price(symbol, start, end, source)
    if df.empty:
        return {"symbol": symbol, "rows": 0, "message": "No data"}
    rows = upsert_price_history(df, symbol, source)
    latest_close = float(df["close"].iloc[-1]) if "close" in df.columns else None
    return {
        "symbol": symbol.upper(),
        "rows_saved": rows,
        "date_from": str(df["time"].min())[:10] if "time" in df.columns else start,
        "date_to": str(df["time"].max())[:10] if "time" in df.columns else end,
        "latest_close": latest_close,
        "source": source,
    }


@mcp.tool()
def fetch_company_info(symbol: str, source: str = "VCI") -> dict:
    """Get company overview information.
    Args:
        symbol: Stock ticker
        source: Data source
    """
    info = _fetch_company(symbol, source)
    return info if info else {"symbol": symbol, "message": "Not found"}


@mcp.tool()
def fetch_financial_report(symbol: str, report: str = "income", period: str = "year", source: str = "VCI") -> dict:
    """Get financial report data.
    Args:
        symbol: Stock ticker
        report: income | balance | cashflow
        period: year | quarter
        source: Data source
    """
    df = _fetch_finance(symbol, report, period, source)
    if df.empty:
        return {"symbol": symbol, "report": report, "rows": 0}
    return {
        "symbol": symbol.upper(),
        "report": report,
        "period": period,
        "rows": len(df),
        "data": df.to_dict(orient="records"),
    }


@mcp.tool()
def fetch_price_board(symbols: list[str], source: str = "VCI") -> dict:
    """Get realtime price board for multiple symbols.
    Args:
        symbols: List of tickers e.g. ['VCB', 'ACB', 'TCB']
        source: Data source
    """
    df = _fetch_board(symbols, source)
    if df.empty:
        return {"symbols": symbols, "rows": 0}
    return {
        "symbols": [s.upper() for s in symbols],
        "rows": len(df),
        "data": df.to_dict(orient="records"),
    }


@mcp.tool()
def get_latest_fetch(symbol: str) -> dict:
    """Get info about the last fetch for a symbol.
    Args:
        symbol: Stock ticker
    """
    return _get_latest(symbol)


@mcp.tool()
def get_cache_status(symbol: str) -> dict:
    """Check existing price_history data for a symbol.
    Args:
        symbol: Stock ticker
    """
    return _get_cache(symbol)


@mcp.tool()
def query_db(sql: str) -> dict:
    """Run a SELECT query on PostgreSQL. Only SELECT allowed.
    Args:
        sql: SELECT statement only
    """
    rows = _query_db(sql)
    return {"rows": len(rows), "data": rows}


@mcp.tool()
def get_ohlcv(symbol: str, days: int = 30) -> str:
    """
    Return OHLCV price data for a symbol from the last N days.

    Results are cached in RAM for 1 hour — repeated calls within the same
    session return instantly without hitting the database.

    Use this instead of query_db when you need price history for analysis,
    charting, or dashboard display.

    Args:
        symbol: Stock ticker e.g. 'VCB', 'ACB'
        days:   Number of calendar days to look back (default 30)

    Returns:
        JSON with OHLCV rows sorted by date ascending, row count,
        and whether the result came from RAM cache or database.
    """
    sym = symbol.upper()
    key = _ohlcv_cache_key(sym, days)

    # ── RAM cache hit ──────────────────────────────────────────────────────
    if _is_ohlcv_cache_valid(key):
        logger.info(f"Cache hit (RAM): OHLCV for {sym} days={days}")
        entry = _ohlcv_cache[key]
        return json.dumps(
            {
                "symbol": sym,
                "days": days,
                "rows": len(entry["data"]),
                "from_cache": True,
                "data": entry["data"],
            },
            ensure_ascii=False,
            default=str,
        )

    # ── DB query + populate RAM cache ──────────────────────────────────────
    logger.info(f"Cache miss (RAM): loading OHLCV for {sym} days={days} from DB")
    data = _fetch_ohlcv(sym, days)

    _ohlcv_cache[key] = {
        "data": data,
        "cached_at": datetime.now(tz=timezone.utc),
    }
    logger.info(f"Cached OHLCV for {sym} days={days} — {len(data)} rows, TTL {OHLCV_CACHE_TTL_SECONDS}s")

    return json.dumps(
        {
            "symbol": sym,
            "days": days,
            "rows": len(data),
            "from_cache": False,
            "data": data,
        },
        ensure_ascii=False,
        default=str,
    )


@mcp.tool()
def clear_ohlcv_cache(symbol: str = "") -> str:
    """
    Manually clear the OHLCV RAM cache.

    If symbol is provided, clears only that symbol's cache entries.
    If symbol is empty, clears the entire OHLCV cache.

    Args:
        symbol: Stock ticker to clear (optional). Leave empty to clear all.

    Returns:
        JSON with number of entries cleared.
    """
    if symbol:
        sym = symbol.upper()
        keys_cleared = [k for k in _ohlcv_cache if k.startswith(f"{sym}_")]
        for k in keys_cleared:
            del _ohlcv_cache[k]
        logger.info(f"OHLCV RAM cache cleared for {sym}: {keys_cleared}")
        return json.dumps(
            {
                "status": "cleared",
                "symbol": sym,
                "entries_cleared": len(keys_cleared),
                "keys": keys_cleared,
            },
            ensure_ascii=False,
        )
    else:
        keys_cleared = list(_ohlcv_cache.keys())
        _ohlcv_cache.clear()
        logger.info(f"OHLCV RAM cache fully cleared: {len(keys_cleared)} entries")
        return json.dumps(
            {
                "status": "cleared",
                "symbol": "all",
                "entries_cleared": len(keys_cleared),
                "keys": keys_cleared,
            },
            ensure_ascii=False,
        )


def _onboard_symbol(symbol: str, source: str = "VCI", include_predictions: bool = False) -> dict:
    """Thin wrapper over modules.onboarding.onboard_symbol.

    Preserves the old name/location so existing tests that patch
    `server._onboard_symbol` continue to work. Real implementation lives
    in modules/onboarding.py so scripts/bootstrap.py can reuse it.
    """
    from modules.onboarding import onboard_symbol as _onboard_symbol_impl
    return _onboard_symbol_impl(
        symbol, source, force=False, include_predictions=include_predictions,
    )


@mcp.tool()
def add_to_watchlist(symbol: str, include_predictions: bool = False) -> str:
    """
    Add a stock symbol to the watchlist.

    Args:
        symbol: Stock ticker, e.g. 'TCB', 'MWG'
        include_predictions: If True, run a TimesFM prediction for the
            symbol after onboarding completes. Uses a health probe -- if
            TimesFM service is down, prediction is skipped (the scheduler's
            daily prediction job will pick it up next run).

    Returns:
        JSON with status ('added' | 'already_exists'), symbol, and current watchlist.
    """
    result = add_symbol(symbol)
    if result["status"] == "added":
        onboard = _onboard_symbol(symbol, include_predictions=include_predictions)
        result["onboarding"] = onboard
        # Auto-fetch today's data for the newly-added symbol so it has
        # current signals immediately (the next scheduled EOD run may be
        # 24h away). Best-effort — failures are logged but non-blocking.
        try:
            from datetime import date as _date
            from modules.holiday import is_trading_day as _is_td
            _td_ok, _ = _is_td(_date.today())
            if _td_ok:
                from modules.fetcher import fetch_price_history as _fph
                from modules.storage import upsert_price_history as _uph
                from modules.analyst import compute_signals as _cs
                _t = _date.today().isoformat()
                _source = result.get("source", "VCI")
                _df = _fph(symbol, _t, _t, _source)
                if len(_df) > 0:
                    _uph(_df, symbol, _source)
                    _cs(symbol, force=True)
                    # Also fetch today's foreign flow + volume signals
                    from config import get_settings as _cfg
                    if _cfg().foreign_flow_enabled:
                        from modules.foreign_flow import fetch_realtime_batch as _ff
                        _ff([symbol], _t, _source)
                    if _cfg().volume_confirm_enabled:
                        from modules.volume_confirm import compute_volume_batch as _vol
                        _vol([symbol], _t)
                    result["today_fetch"] = "ok"
                    logger.info("add_to_watchlist: fetched today data for %s", symbol)
        except Exception as _exc:
            logger.warning("add_to_watchlist: today_fetch skipped for %s: %s", symbol, _exc)
            result["today_fetch"] = str(_exc)
    return json.dumps(result, ensure_ascii=False, default=str)


@mcp.tool()
def remove_from_watchlist(symbol: str) -> str:
    """
    Remove a stock symbol from the watchlist.

    If the symbol was also flagged as special_interest, that flag is
    cascaded (dropped automatically) to preserve the subset invariant.

    Args:
        symbol: Stock ticker to remove, e.g. 'VIC'

    Returns:
        JSON with status ('removed' | 'not_found'), symbol, current watchlist,
        and optional cascaded_from_special_interest flag.
    """
    result = remove_symbol(symbol)
    return json.dumps(result, ensure_ascii=False)


@mcp.tool()
def add_to_special_interest(symbol: str) -> str:
    """
    Flag a watchlist symbol for the deep-dive section at the bottom of
    the dashboard.

    The symbol must already be in the main watchlist -- use add_to_watchlist
    first if needed. Special-interest symbols get a ~10-sentence Vietnamese
    narrative (technical + fundamental + TimesFM + news) plus a trade setup
    card shown regardless of score (low-score setups are flagged as
    informational-only rather than hidden).

    Soft cap: 5 symbols (logs a warning above that; still allowed).

    Args:
        symbol: Stock ticker e.g. 'FPT', 'VCB'

    Returns:
        JSON with status ('added' | 'already_special' | 'not_in_watchlist'),
        symbol, and current special_interest list.
    """
    result = _add_special_interest(symbol)
    return json.dumps(result, ensure_ascii=False)


@mcp.tool()
def get_special_interest_cache(symbol: str, max_age_hours: float = 24.0) -> str:
    """
    Read cached Special Interest deep-dive bundle for a symbol.

    Orchestrator calls this at the start of v2 Step 9.5 / v4 Section 6.8.
    Cache hit -> skip both API fetch AND WebSearch fallback for this symbol.
    Cache miss or expired -> caller must rebuild the bundle from
    fetch_company_info + fetch_financial_report + WebSearch (for fields the
    API returns empty), then persist via save_special_interest_cache.

    TTL defaults to 24 hours — tune via max_age_hours if needed.

    Args:
        symbol: Stock ticker (echoed back in response).
        max_age_hours: Max cache age in hours. Default 24.

    Returns:
        JSON {hit: true, symbol, bundle: {fundamental, related_news}} on fresh hit,
        or {hit: false, symbol} on miss / expired / corrupted cache.
    """
    from modules.si_cache import read_cache
    bundle = read_cache(symbol, max_age_hours=max_age_hours)
    sym = symbol.upper().strip()
    if bundle is None:
        return json.dumps({"hit": False, "symbol": sym}, ensure_ascii=False)
    return json.dumps(
        {"hit": True, "symbol": sym, "bundle": bundle},
        ensure_ascii=False,
        default=str,
    )


@mcp.tool()
def save_special_interest_cache(symbol: str, bundle_json: str) -> str:
    """
    Persist a Special Interest deep-dive bundle to the 24h cache.

    Call after assembling {fundamental: {...}, related_news: [...]} from
    API (fetch_company_info + fetch_financial_report) plus any WebSearch
    fallback. Next dashboard run within 24 hours will skip both.

    Args:
        symbol: Stock ticker.
        bundle_json: JSON string with shape
                     {"fundamental": {...}, "related_news": [...]}.
                     The cache stores whatever structure you pass — schema
                     agreement is a contract between orchestrator and
                     dashboard prompt (see §6.8 / Step 9.5).

    Returns:
        JSON {status: 'saved', symbol, path} on success, or
        {status: 'error', error: '...'} on JSON parse failure.
    """
    from modules.si_cache import write_cache
    try:
        if isinstance(bundle_json, (dict, list)):
            bundle = bundle_json
        else:
            bundle = json.loads(bundle_json)
    except (TypeError, json.JSONDecodeError) as exc:
        return json.dumps(
            {"status": "error", "symbol": symbol.upper(), "error": f"bundle_json parse failed: {exc}"},
            ensure_ascii=False,
        )
    path = write_cache(symbol, bundle)
    return json.dumps(
        {"status": "saved", "symbol": symbol.upper(), "path": str(path)},
        ensure_ascii=False,
    )


@mcp.tool()
def get_special_interest_bundle(symbol: str, max_age_hours: float = 24.0) -> str:
    """
    Build a complete Special Interest deep-dive bundle for one symbol.

    Replaces the manual 6-step flow from orchestrator Section 6.8:
    cache check -> web fetch -> fundamental parse -> news query ->
    trade setup (allow_low_score=True) -> narrative -> cache save.

    One call per Special Interest symbol instead of ~6-8 manual calls.

    Args:
        symbol: Stock ticker e.g. 'FPT', 'VCB'.
        max_age_hours: Cache TTL for fundamental + news data. Default 24.

    Returns:
        JSON with full SPECIAL_INTEREST_DATA entry (orchestrator Section 6.8.1 schema).
        On error: {symbol, error: "..."}.
    """
    from modules.si_bundle import build_si_bundle
    try:
        # Build the technical bundle first (we're inside server.py, so this is direct)
        bundle = _bundle_for_symbol(symbol)
        entry = build_si_bundle(symbol, bundle=bundle, max_age_hours=max_age_hours)
        return json.dumps(entry, ensure_ascii=False, default=str)
    except Exception as exc:
        logger.error("get_special_interest_bundle(%s) failed: %s", symbol, exc)
        return json.dumps(
            {"symbol": symbol.upper(), "error": str(exc)},
            ensure_ascii=False,
        )


@mcp.tool()
def remove_from_special_interest(symbol: str) -> str:
    """
    Unflag a symbol from the deep-dive section.

    Does NOT remove from the main watchlist -- the symbol continues to
    appear in the signals table, top-10 OHLCV charts, and regular trade
    setups (subject to the usual score >= 7 gate).

    Args:
        symbol: Stock ticker to unflag.

    Returns:
        JSON with status ('removed' | 'not_special'), symbol, and
        current special_interest list.
    """
    result = _remove_special_interest(symbol)
    return json.dumps(result, ensure_ascii=False)


@mcp.tool()
def trigger_eod_fetch(force: bool = False) -> str:
    """
    Manually trigger the EOD price fetch for all symbols in the watchlist.

    Fetches today's OHLCV data for every symbol, upserts into price_history,
    and logs the run to scheduler_run table.

    Args:
        force: If True, fetch even on weekends or public holidays.
               Use this for manual backfill if the scheduler missed a day.
               Default is False (respects the trading calendar).

    Returns:
        JSON summary with status, fetch_method (pipeline/sequential),
        per-symbol success/fail lists, and duration.
    """
    result = run_eod_job(triggered_by="manual", force=force)
    return json.dumps(result, ensure_ascii=False, default=str)


@mcp.tool()
def get_scheduler_status(limit: int = 10) -> str:
    """
    Show recent EOD scheduler run history and upcoming market closures.

    Args:
        limit: Number of recent runs to return (default 10, max 50)

    Returns:
        JSON with:
          - watchlist: current symbols and source
          - recent_runs: last N scheduler_run records (newest first)
          - upcoming_holidays: public holidays in the next 30 days
    """
    limit = min(max(1, limit), 50)

    watchlist = load_watchlist()
    upcoming = get_upcoming_holidays(days_ahead=30)

    try:
        from modules.auth import get_db_connection
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        id,
                        run_at AT TIME ZONE 'Asia/Ho_Chi_Minh' AS run_at_ict,
                        triggered_by,
                        symbols_total,
                        symbols_success,
                        symbols_failed,
                        duration_ms,
                        status,
                        error_message
                    FROM scheduler_run
                    ORDER BY run_at DESC
                    LIMIT %s
                    """,
                    (limit,),
                )
                rows = cur.fetchall()
        recent_runs = [dict(r) for r in rows]
    except Exception as exc:
        recent_runs = []
        logger.warning(f"Could not query scheduler_run: {exc}")

    return json.dumps(
        {
            "watchlist": watchlist,
            "recent_runs": recent_runs,
            "total_runs_shown": len(recent_runs),
            "upcoming_holidays": upcoming,
        },
        ensure_ascii=False,
        default=str,
    )


@mcp.tool()
def get_signals(symbol: str, days: int = 30) -> str:
    """
    Return RSI and MACD signals stored in the database for a symbol.

    Args:
        symbol: Stock ticker e.g. 'VCB', 'ACB'
        days:   Number of calendar days to look back (default 30)

    Returns:
        JSON with signal rows: date, indicator, value, signal_label
    """
    rows = get_latest_signals(symbol, days=days)
    return json.dumps(
        {
            "symbol": symbol.upper(),
            "days": days,
            "count": len(rows),
            "signals": rows,
        },
        ensure_ascii=False,
        default=str,
    )


@mcp.tool()
def analyze_symbol(symbol: str) -> str:
    """
    Return a combined analysis snapshot for a symbol:
    latest price + most recent RSI and MACD signals.

    If signals are missing (e.g. first run before EOD job), computes them
    on-the-fly from price_history.

    Args:
        symbol: Stock ticker e.g. 'VCB', 'HPG'

    Returns:
        JSON with price summary and signal labels ready for reporting.
    """
    price = get_latest_price(symbol)
    signals_rows = get_latest_signals(symbol, days=7)

    signal_map: dict = {}
    for row in signals_rows:
        ind = row.get("indicator", "")
        if ind not in signal_map:
            signal_map[ind] = row

    if not signal_map:
        logger.info(f"No signals in DB for {symbol} — computing on-the-fly")
        try:
            fresh = compute_signals(symbol, persist=False)
            signal_map["RSI"] = {
                "indicator": "RSI",
                "value": fresh.get("rsi_value"),
                "signal_label": fresh.get("rsi_label"),
                "signal_date": fresh.get("signal_date"),
            }
            signal_map["MACD"] = {
                "indicator": "MACD",
                "value": fresh.get("macd_value"),
                "signal_label": fresh.get("macd_label"),
                "signal_date": fresh.get("signal_date"),
            }
        except Exception as exc:
            logger.error(f"on-the-fly compute_signals({symbol}) failed: {exc}")

    rsi = signal_map.get("RSI", {})
    macd = signal_map.get("MACD", {})

    # Prediction data (from DB — no microservice call)
    prediction_block = None
    try:
        pred_rows = get_latest_predictions(symbol, days=1)
        if pred_rows:
            closes = [float(r["predicted_close"]) for r in pred_rows if r.get("predicted_close")]
            q10s = [float(r["quantile_10"]) for r in pred_rows if r.get("quantile_10")]
            q90s = [float(r["quantile_90"]) for r in pred_rows if r.get("quantile_90")]
            prediction_block = {
                "direction":    pred_rows[0].get("direction", "N/A"),
                "confidence":   float(pred_rows[0]["confidence"]) if pred_rows[0].get("confidence") is not None else None,
                "forecast_5d":  closes,
                "range_5d":     {"low": min(q10s) if q10s else None, "high": max(q90s) if q90s else None},
                "model":        pred_rows[0].get("model_version", "N/A"),
                "computed_at":  str(pred_rows[0].get("computed_at", "N/A")),
            }
    except Exception as pred_exc:
        logger.debug("No prediction data for %s: %s", symbol, pred_exc)

    pred_summary = ""
    if prediction_block and prediction_block.get("direction") != "N/A":
        pred_summary = (
            f" | TimesFM={prediction_block['direction']}"
            f"({prediction_block.get('confidence', '?')}%)"
        )

    # Foreign flow data (from DB — no API call)
    foreign_flow_block = None
    try:
        ff_rows = get_latest_flow(symbol, days=7)
        if ff_rows:
            latest_ff = ff_rows[0]
            foreign_flow_block = {
                "net_volume":   latest_ff.get("net_volume"),
                "net_value":    float(latest_ff["net_value"]) if latest_ff.get("net_value") is not None else None,
                "signal_label": latest_ff.get("signal_label", "N/A"),
                "streak_days":  latest_ff.get("streak_days", 0),
                "room_pct":     float(latest_ff["room_pct"]) if latest_ff.get("room_pct") is not None else None,
                "foreign_pct":  float(latest_ff["foreign_pct"]) if latest_ff.get("foreign_pct") is not None else None,
                "relative_mag": float(latest_ff["relative_mag"]) if latest_ff.get("relative_mag") is not None else None,
                "flow_date":    str(latest_ff.get("flow_date", "N/A")),
                "stale":        bool(latest_ff.get("stale", False)),
            }
    except Exception as ff_exc:
        logger.debug("No foreign flow data for %s: %s", symbol, ff_exc)

    ff_summary = ""
    if foreign_flow_block and foreign_flow_block.get("signal_label") != "N/A":
        ff_summary = (
            f" | FF={foreign_flow_block['signal_label']}"
            f"({foreign_flow_block.get('streak_days', 0)}d)"
        )

    # Volume confirmation data (from DB -- no recompute)
    volume_block = None
    try:
        vol_rows = get_latest_volume(symbol, days=7)
        if vol_rows:
            latest_vol = vol_rows[0]
            volume_block = {
                "signal_label":     latest_vol.get("signal_label", "N/A"),
                "streak_days":      latest_vol.get("streak_days", 0),
                "volume_ratio_20d": float(latest_vol["volume_ratio_20d"]) if latest_vol.get("volume_ratio_20d") is not None else None,
                "volume_ratio_10d": float(latest_vol["volume_ratio_10d"]) if latest_vol.get("volume_ratio_10d") is not None else None,
                "avg_volume_20d":   float(latest_vol["avg_volume_20d"]) if latest_vol.get("avg_volume_20d") is not None else None,
                "price_change_pct": float(latest_vol["price_change_pct"]) if latest_vol.get("price_change_pct") is not None else None,
                "signal_date":      str(latest_vol.get("signal_date", "N/A")),
            }
    except Exception as vol_exc:
        logger.debug("No volume signal data for %s: %s", symbol, vol_exc)

    vol_summary = ""
    if volume_block and volume_block.get("signal_label") != "N/A":
        ratio = volume_block.get("volume_ratio_20d")
        ratio_str = f"{ratio:.2f}x" if ratio is not None else "?"
        vol_summary = (
            f" | Vol={volume_block['signal_label']}"
            f"({ratio_str})"
        )

    result = {
        "symbol": symbol.upper(),
        "price": {
            "date":   str(price.get("date", "N/A")),
            "close":  float(price["close"]) if price.get("close") else None,
            "open":   float(price["open"])  if price.get("open")  else None,
            "high":   float(price["high"])  if price.get("high")  else None,
            "low":    float(price["low"])   if price.get("low")   else None,
            "volume": int(price["volume"])  if price.get("volume") else None,
        },
        "rsi": {
            "value":        rsi.get("value"),
            "label":        rsi.get("signal_label", "N/A"),
            "signal_date":  str(rsi.get("signal_date", "N/A")),
        },
        "macd": {
            "value":        macd.get("value"),
            "label":        macd.get("signal_label", "N/A"),
            "signal_date":  str(macd.get("signal_date", "N/A")),
        },
        "prediction": prediction_block,
        "foreign_flow": foreign_flow_block,
        "volume": volume_block,
        "summary": (
            f"{symbol.upper()} close={price.get('close', '?')} | "
            f"RSI={rsi.get('value', '?')}({rsi.get('signal_label', '?')}) | "
            f"MACD={macd.get('signal_label', '?')}"
            f"{pred_summary}"
            f"{ff_summary}"
            f"{vol_summary}"
        ),
    }

    return json.dumps(result, ensure_ascii=False, default=str)


@mcp.tool()
def clear_analyst_cache() -> str:
    """
    Manually clear the in-process RAM cache for price history (analyst module).

    Use this if you suspect stale data is being served from memory,
    or after a remote deployment where the cache may be inconsistent.

    The cache will be rebuilt automatically on the next analyze_symbol call.

    Returns:
        JSON with number of symbols cleared and their names.
    """
    symbols_cleared = list(_price_cache.keys())
    _price_cache.clear()
    logger.info(f"Analyst RAM cache manually cleared — {len(symbols_cleared)} symbol(s): {symbols_cleared}")
    return json.dumps(
        {
            "status": "cleared",
            "symbols_cleared": len(symbols_cleared),
            "symbols": symbols_cleared,
            "message": "RAM cache cleared. Will be rebuilt on next analyze_symbol call.",
        },
        ensure_ascii=False,
    )


@mcp.tool()
def trigger_news_crawl() -> str:
    """
    Manually trigger the news crawler to fetch articles from financial news sites.

    Crawls cafef, vietstock, vneconomy for recent articles, matches them
    to watchlist symbols by title, and stores in the news_articles table.

    Use this to populate the news database before calling get_news or search_news.

    Returns:
        JSON summary with status, articles_fetched, articles_matched, and duration.
    """
    result = run_news_crawl(triggered_by="manual")
    return json.dumps(result, ensure_ascii=False, default=str)


@mcp.tool()
def get_news(symbol: str, days: int = 7) -> str:
    """
    Return news articles related to a stock symbol from the last N days.

    Articles are matched to symbols by checking if the stock ticker or company
    name appears in the article title.

    Args:
        symbol: Stock ticker e.g. 'VCB', 'FPT'.
        days:   Number of days to look back (default 7).

    Returns:
        JSON with news articles for the symbol.
    """
    articles = get_news_for_symbol(symbol, days=days)
    return json.dumps(
        {
            "symbol": symbol.upper(),
            "days": days,
            "count": len(articles),
            "articles": articles,
        },
        ensure_ascii=False,
        default=str,
    )


@mcp.tool()
def search_news(keywords: str, limit: int = 10) -> str:
    """
    Search news articles by keyword in title or summary.

    Searches across all crawled articles regardless of symbol matching.

    Args:
        keywords: Search query string.
        limit:    Maximum number of results (default 10, max 50).

    Returns:
        JSON with matching news articles.
    """
    articles = search_news_articles(keywords, limit=min(limit, 50))
    return json.dumps(
        {
            "keywords": keywords,
            "count": len(articles),
            "articles": articles,
        },
        ensure_ascii=False,
        default=str,
    )


@mcp.tool()
def predict_symbol(symbol: str, horizon: int = 5) -> str:
    """
    Generate a 5-day price forecast for a symbol using TimesFM AI model.

    Calls the TimesFM prediction microservice with ~1 year of historical
    close prices.  Returns predicted closes, P10/P50/P90 quantiles,
    direction (BULLISH/BEARISH/NEUTRAL), and confidence score.

    Results are automatically stored in the predictions table.

    Requires the TimesFM service to be running (timesfm-service/).

    Args:
        symbol:  Stock ticker e.g. 'VCB', 'FPT'
        horizon: Number of trading days to forecast (default 5, max 30)
    """
    result = _predict_symbol(symbol, horizon=horizon)
    return json.dumps(result, ensure_ascii=False, default=str)


@mcp.tool()
def get_predictions(symbol: str, days: int = 7) -> str:
    """
    Get stored TimesFM price predictions for a symbol.

    Reads from the predictions table — no microservice call needed.
    Shows forecast trajectories, confidence intervals, and direction.

    Args:
        symbol: Stock ticker e.g. 'VCB'
        days:   Look back N days for prediction history (default 7)
    """
    rows = get_latest_predictions(symbol, days=days)
    return json.dumps(
        {
            "symbol": symbol.upper(),
            "days": days,
            "count": len(rows),
            "predictions": rows,
        },
        ensure_ascii=False,
        default=str,
    )


@mcp.tool()
def get_foreign_flow(symbol: str, days: int = 30) -> str:
    """
    Return foreign flow data for a symbol from the last N days.

    Shows daily foreign buy/sell volumes, net flow, signal labels
    (STRONG_INFLOW/INFLOW/OUTFLOW/STRONG_OUTFLOW/NEUTRAL),
    streak days, room %, and relative magnitude.

    Args:
        symbol: Stock ticker e.g. 'VCB', 'FPT'
        days:   Number of days to look back (default 30)
    """
    rows = get_latest_flow(symbol, days=days)
    return json.dumps(
        {
            "symbol": symbol.upper(),
            "days": days,
            "count": len(rows),
            "flows": rows,
        },
        ensure_ascii=False,
        default=str,
    )


@mcp.tool()
def fetch_foreign_flow_history(
    symbol: str, start: str, end: str, source: str = "VCI",
) -> str:
    """
    Fetch and store historical foreign flow data for a symbol.

    Retrieves daily foreign buy/sell data from vnstock API and saves
    to the foreign_flow table. Then computes signal labels for the
    most recent date. Use for initial backfill or manual data refresh.

    Args:
        symbol: Stock ticker e.g. 'VCB'
        start:  Start date YYYY-MM-DD
        end:    End date YYYY-MM-DD
        source: Data source (VCI or CAFEF; KBS unsupported)
    """
    result = _ff_fetch_and_store(symbol, start, end, source)
    if result.get("rows_saved", 0) > 0:
        sig = _ff_compute_signals(symbol, force=True)
        result["signal"] = sig
    return json.dumps(result, ensure_ascii=False, default=str)


@mcp.tool()
def get_volume_signals(symbol: str, days: int = 30) -> str:
    """
    Return volume confirmation signals for a symbol from the last N days.

    Each row shows daily volume vs 20-day average (volume_ratio_20d) and
    10-day average (volume_ratio_10d), price change %, signal label
    (STRONG_BULLISH/BULLISH/NEUTRAL/BEARISH/STRONG_BEARISH), and the
    consecutive same-direction streak.

    A "BULLISH" label means price moved up >= 0.1% with at least 1.5x
    average volume -- the move is confirmed by participation.

    Args:
        symbol: Stock ticker e.g. 'VCB', 'FPT'
        days:   Number of days to look back (default 30)
    """
    rows = get_latest_volume(symbol, days=days)
    return json.dumps(
        {
            "symbol": symbol.upper(),
            "days": days,
            "count": len(rows),
            "signals": rows,
        },
        ensure_ascii=False,
        default=str,
    )


@mcp.tool()
def compute_volume_history(symbol: str, days: int = 100) -> str:
    """
    Backfill volume signals for the last N trading days.

    Iterates over trading days (skipping weekends/holidays) and computes
    a fresh volume signal for each, persisting to volume_signals table.
    Use this for new symbols or after a long data gap.

    Reads OHLCV from price_history -- no API fetch needed. Make sure
    price history is already populated for the requested range.

    Args:
        symbol: Stock ticker e.g. 'VCB'
        days:   Calendar days to look back (default 100, max 365)
    """
    from datetime import date as _date, timedelta as _td
    from modules.holiday import get_trading_days as _trading_days

    days = min(max(1, days), 365)
    today = _date.today()
    start = today - _td(days=days)
    target_days = _trading_days(start, today)

    rows_computed = 0
    rows_failed = 0
    latest_signal = None
    for d in target_days:
        try:
            sig = _vol_compute_signals(symbol, target_date=d, force=True)
            rows_computed += 1
            latest_signal = sig
        except Exception as exc:
            logger.warning("compute_volume_history(%s, %s) failed: %s", symbol, d, exc)
            rows_failed += 1

    return json.dumps(
        {
            "symbol": symbol.upper(),
            "days_requested": days,
            "trading_days_in_range": len(target_days),
            "rows_computed": rows_computed,
            "rows_failed": rows_failed,
            "latest_signal": latest_signal,
        },
        ensure_ascii=False,
        default=str,
    )


@mcp.tool()
def send_telegram(message: str) -> str:
    """
    Send a text message to the configured Telegram group.

    Use this after generating a daily analysis or dashboard to send a
    Vietnamese summary to the team.  Supports Telegram HTML formatting:
    <b>bold</b>, <i>italic</i>, <code>code</code>.

    Args:
        message: Summary text to send to Telegram.
    """
    result = send_telegram_alert(message=message)
    return json.dumps(result, ensure_ascii=False, default=str)


# ── Sprint 7 — Calculation Offload tools ──────────────────────────────────────
# Move dashboard math out of Claude prompts into local Python (modules/scoring,
# conflicts, cleaning, news_filter). Saves tokens; keeps Claude focused on
# narrative + judgment.

def _to_float(v):
    """Coerce DB Decimal/int/None to float (or pass through None).

    psycopg returns decimal.Decimal for NUMERIC columns. Scoring/cleaning
    expect plain floats. Coerce at the ingestion boundary.
    """
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _build_signal_data(symbol: str) -> dict:
    """Internal helper: gather raw signal data for one symbol (no JSON wrap).

    Calls module-level helpers directly (NOT analyze_symbol) to skip the
    json.dumps round-trip per Plan-agent F2. Same data, half the cost.
    """
    symbol = symbol.upper()

    price = get_latest_price(symbol) or {}
    signals_rows = get_latest_signals(symbol, days=7)

    signal_map: dict = {}
    for row in signals_rows:
        ind = row.get("indicator", "")
        if ind not in signal_map:
            signal_map[ind] = row

    # On-the-fly compute if DB has no signal row (matches analyze_symbol behavior)
    if not signal_map:
        try:
            fresh = compute_signals(symbol, persist=False)
            signal_map["RSI"] = {
                "indicator": "RSI",
                "value": fresh.get("rsi_value"),
                "signal_label": fresh.get("rsi_label"),
            }
            signal_map["MACD"] = {
                "indicator": "MACD",
                "value": fresh.get("macd_value"),
                "signal_label": fresh.get("macd_label"),
            }
        except Exception as exc:
            logger.warning("on-the-fly compute_signals(%s) failed: %s", symbol, exc)

    rsi = signal_map.get("RSI", {})
    macd = signal_map.get("MACD", {})

    # Prediction
    pred_dir = None
    pred_conf = None
    pred_forecast = None
    pred_low = None
    pred_high = None
    pred_model = None
    try:
        pred_rows = get_latest_predictions(symbol, days=1)
        if pred_rows:
            closes = [
                float(r["predicted_close"]) for r in pred_rows
                if r.get("predicted_close") is not None
            ]
            q10s = [
                float(r["quantile_10"]) for r in pred_rows
                if r.get("quantile_10") is not None
            ]
            q90s = [
                float(r["quantile_90"]) for r in pred_rows
                if r.get("quantile_90") is not None
            ]
            pred_dir = pred_rows[0].get("direction", "N/A")
            pred_conf = (
                float(pred_rows[0]["confidence"])
                if pred_rows[0].get("confidence") is not None else None
            )
            pred_forecast = closes if closes else None
            pred_low = min(q10s) if q10s else None
            pred_high = max(q90s) if q90s else None
            pred_model = pred_rows[0].get("model_version", "N/A")
    except Exception as exc:
        logger.debug("No prediction data for %s: %s", symbol, exc)

    # Foreign flow
    ff_label = None
    ff_streak = None
    ff_net_volume = None
    ff_room_pct = None
    ff_foreign_pct = None
    ff_relative_mag = None
    ff_stale = False
    ff_date = None
    try:
        ff_rows = get_latest_flow(symbol, days=7)
        if ff_rows:
            latest_ff = ff_rows[0]
            ff_label = latest_ff.get("signal_label")
            ff_streak = latest_ff.get("streak_days")
            ff_net_volume = latest_ff.get("net_volume")
            ff_room_pct = (
                float(latest_ff["room_pct"])
                if latest_ff.get("room_pct") is not None else None
            )
            ff_foreign_pct = (
                float(latest_ff["foreign_pct"])
                if latest_ff.get("foreign_pct") is not None else None
            )
            ff_relative_mag = (
                float(latest_ff["relative_mag"])
                if latest_ff.get("relative_mag") is not None else None
            )
            ff_stale = bool(latest_ff.get("stale", False))
            ff_date = str(latest_ff["flow_date"]) if latest_ff.get("flow_date") else None
    except Exception as exc:
        logger.debug("No foreign flow data for %s: %s", symbol, exc)

    # Volume
    vol_label = None
    vol_streak = None
    vol_ratio_20d = None
    vol_ratio_10d = None
    vol_change_pct = None
    avg_volume_20d = None
    try:
        vol_rows = get_latest_volume(symbol, days=7)
        if vol_rows:
            latest_vol = vol_rows[0]
            vol_label = latest_vol.get("signal_label")
            vol_streak = latest_vol.get("streak_days")
            vol_ratio_20d = (
                float(latest_vol["volume_ratio_20d"])
                if latest_vol.get("volume_ratio_20d") is not None else None
            )
            vol_ratio_10d = (
                float(latest_vol["volume_ratio_10d"])
                if latest_vol.get("volume_ratio_10d") is not None else None
            )
            vol_change_pct = (
                float(latest_vol["price_change_pct"])
                if latest_vol.get("price_change_pct") is not None else None
            )
            avg_volume_20d = (
                float(latest_vol["avg_volume_20d"])
                if latest_vol.get("avg_volume_20d") is not None else None
            )
    except Exception as exc:
        logger.debug("No volume signal data for %s: %s", symbol, exc)

    # All numeric fields coerced to float (psycopg returns Decimal for NUMERIC)
    return {
        "symbol":           symbol,
        "date":             str(price.get("date", "N/A")),
        "close":            _to_float(price.get("close")),
        "rsi_value":        _to_float(rsi.get("value")),
        "rsi_label":        rsi.get("signal_label"),
        "macd_value":       _to_float(macd.get("value")),
        "macd_label":       macd.get("signal_label"),
        "pred_direction":   pred_dir,
        "pred_confidence":  _to_float(pred_conf),
        "pred_forecast_5d": pred_forecast,
        "pred_range_low":   _to_float(pred_low),
        "pred_range_high":  _to_float(pred_high),
        "pred_model":       pred_model,
        "ff_label":         ff_label,
        "ff_streak":        int(ff_streak) if isinstance(ff_streak, (int, float)) else ff_streak,
        "ff_net_volume":    ff_net_volume,
        "ff_room_pct":      _to_float(ff_room_pct),
        "ff_foreign_pct":   _to_float(ff_foreign_pct),
        "ff_relative_mag":  _to_float(ff_relative_mag),
        "ff_date":          ff_date,
        "ff_stale":         ff_stale,
        "vol_label":        vol_label,
        "vol_streak":       int(vol_streak) if isinstance(vol_streak, (int, float)) else vol_streak,
        "vol_ratio_20d":    _to_float(vol_ratio_20d),
        "vol_ratio_10d":    _to_float(vol_ratio_10d),
        "vol_change_pct":   _to_float(vol_change_pct),
        "avg_volume_20d":   _to_float(avg_volume_20d),
    }


def _bundle_for_symbol(symbol: str) -> dict:
    """Build the full dashboard bundle for one symbol (returns dict, not JSON)."""
    try:
        signal_data = _build_signal_data(symbol)
    except Exception as exc:
        logger.error("get_dashboard_bundle(%s) data fetch failed: %s", symbol, exc)
        return {
            "symbol": symbol.upper(),
            "raw": None,
            "derived": None,
            "conflicts": [],
            "validation_status": "errored",
            "error": str(exc),
        }

    # Clean (CHECK 2 + 3)
    cleaned, log = _clean_symbol_data(signal_data)
    status = _summarize_status(log)

    # Score
    score_result = _compute_score(cleaned)

    # Conflicts (CHECK 5 rules 1-13; rule 14 is multi-symbol)
    conflict_list = _detect_conflicts(cleaned)

    # Technical pre-check for SHORT gate (news_negative_count is supplied
    # later by orchestrator). Plan-agent F6.
    rsi_val = cleaned.get("rsi_value")
    short_gate_tech = (
        rsi_val is not None
        and rsi_val > 70
        and cleaned.get("macd_label") == "BEARISH_CROSS"
    )

    return {
        "symbol": cleaned.get("symbol", symbol.upper()),
        "raw": {
            "date":             cleaned.get("date"),
            "close":            cleaned.get("close"),
            "rsi_value":        cleaned.get("rsi_value"),
            "rsi_label":        cleaned.get("rsi_label"),
            "macd_value":       cleaned.get("macd_value"),
            "macd_label":       cleaned.get("macd_label"),
            "pred_direction":   cleaned.get("pred_direction"),
            "pred_confidence":  cleaned.get("pred_confidence"),
            "pred_forecast_5d": cleaned.get("pred_forecast_5d"),
            "pred_range_low":   cleaned.get("pred_range_low"),
            "pred_range_high":  cleaned.get("pred_range_high"),
            "pred_model":       cleaned.get("pred_model"),
            "ff_label":         cleaned.get("ff_label"),
            "ff_streak":        cleaned.get("ff_streak"),
            "ff_net_volume":    cleaned.get("ff_net_volume"),
            "ff_room_pct":      cleaned.get("ff_room_pct"),
            "ff_foreign_pct":   cleaned.get("ff_foreign_pct"),
            "ff_relative_mag":  cleaned.get("ff_relative_mag"),
            "ff_date":          cleaned.get("ff_date"),
            "ff_stale":         cleaned.get("ff_stale", False),
            "vol_label":        cleaned.get("vol_label"),
            "vol_streak":       cleaned.get("vol_streak"),
            "vol_ratio_20d":    cleaned.get("vol_ratio_20d"),
            "vol_ratio_10d":    cleaned.get("vol_ratio_10d"),
            "vol_change_pct":   cleaned.get("vol_change_pct"),
            "avg_volume_20d":   cleaned.get("avg_volume_20d"),
        },
        "derived": {
            "pred_target_5d":  cleaned.get("pred_target_5d"),
            "pred_change_pct": cleaned.get("pred_change_pct"),
            "score":           score_result["total"],
            "score_breakdown": {
                "rsi":       score_result["rsi_score"],
                "macd":      score_result["macd_score"],
                "pred":      score_result["pred_score"],
                "ff":        score_result["ff_score"],
                "vol":       score_result["vol_score"],
                "alignment": score_result["alignment_score"],
            },
            "alignment_detail": score_result["alignment_detail"],
        },
        "conflicts":              conflict_list,
        "validation_status":      status,
        "validation_log":         log,
        "short_gate_tech_pass":   short_gate_tech,
    }


@mcp.tool()
def get_dashboard_bundle(symbol: str) -> str:
    """
    Return the full per-symbol dashboard bundle in a single call.

    Bundles raw signal data + derived score (0-100) + conflict detection +
    validation status. Replaces the manual scoring + CHECK 2/3/5 work that
    the dashboard prompts used to ask Claude to do.

    Score components: RSI 0-25 + MACD 0-15 + Pred 0-20 + FF 0-15 + Vol 0-10
    + Alignment 0-15 = max 100. See modules/scoring.py for formula.

    Conflicts: 13 per-symbol rules from v4 CHECK 5. Logged only, non-blocking.

    Args:
        symbol: Stock ticker e.g. 'VCB', 'FPT'
    """
    bundle = _bundle_for_symbol(symbol)
    return json.dumps(bundle, ensure_ascii=False, default=str)


@mcp.tool()
def rank_watchlist(top_k: int = 10) -> str:
    """
    Rank the full watchlist by composite dashboard score and return top K.

    Internally calls get_dashboard_bundle() for every watchlist symbol,
    sorts by derived.score descending, and returns the top K. Also surfaces
    cross-agent direction disagreements (CHECK 5 rule 14) — though for this
    single-process tool, the field will always be empty.

    The response also includes `special_interest` (the current list from
    watchlist.json) so the orchestrator knows which symbols need the
    deep-dive dashboard section without an extra get_scheduler_status call.

    Args:
        top_k: Number of top-ranked symbols to return (default 10).
    """
    symbols = get_symbols()
    special_interest = get_special_interest()
    if not symbols:
        return json.dumps(
            {
                "top_k": top_k,
                "count": 0,
                "ranked": [],
                "errored": [],
                "cross_agent_conflicts": [],
                "special_interest": special_interest,
            },
            ensure_ascii=False,
        )

    bundles: list = []
    errored: list = []
    for sym in symbols:
        b = _bundle_for_symbol(sym)
        if b.get("validation_status") == "errored" or b.get("derived") is None:
            errored.append(b)
        else:
            bundles.append(b)

    bundles.sort(key=lambda b: b["derived"]["score"], reverse=True)
    ranked = bundles[: max(0, int(top_k))]

    # Cross-agent conflicts: build from the merged set; for single-process
    # this is always empty unless a future caller passes pre-merged batches.
    flat = [{"symbol": b["symbol"], "pred_direction": b["raw"]["pred_direction"]} for b in bundles]
    cross_agent = _detect_cross_agent_disagreements(flat)

    return json.dumps(
        {
            "top_k":                 top_k,
            "count":                 len(ranked),
            "total_scored":          len(bundles),
            "ranked":                ranked,
            "errored":               errored,
            "cross_agent_conflicts": cross_agent,
            "special_interest":      special_interest,
        },
        ensure_ascii=False,
        default=str,
    )


@mcp.tool()
def select_news_for_dashboard(limit: int = 10) -> str:
    """
    Apply the v2 Step 5 mechanical filters to the latest news articles.

    Pass 1 (recency): expand 48h -> 72h -> 7d window until enough articles.
    Pass 2 (source diversity): cap at max 4 articles per source_site.
    Also: format published_at as 'DD/MM/YYYY HH:MM' and attach matched_symbol.

    Claude still does the final 'impact level' / 'watchlist relevance'
    judgment on the returned pool — this tool only handles the deterministic
    filters per user decision #3.

    Args:
        limit: Target article count for recency expansion (default 10).
    """
    sql = (
        "SELECT id, symbol, title, source_site, url, published_at, summary, category "
        "FROM news_articles "
        "ORDER BY published_at DESC NULLS LAST "
        "LIMIT 60"
    )
    try:
        rows = _query_db(sql)
    except Exception as exc:
        logger.error("select_news_for_dashboard query_db failed: %s", exc)
        return json.dumps(
            {"limit": limit, "count": 0, "articles": [], "window_used": None, "error": str(exc)},
            ensure_ascii=False,
        )

    if not rows:
        return json.dumps(
            {"limit": limit, "count": 0, "articles": [], "window_used": None},
            ensure_ascii=False,
        )

    # Pass 1: recency expansion
    filtered, window = _filter_news_by_recency(rows, target_count=limit)

    # Pass 2: source diversity cap
    diverse = _enforce_news_source_diversity(filtered, max_per_source=4)

    # Trim to requested limit
    selected = diverse[:limit]

    # Attach matched_symbol via news regex
    watchlist = get_symbols()
    enriched = _attach_matched_symbol(selected, watchlist)

    # Format published_at + add rank
    final: list = []
    for i, a in enumerate(enriched, start=1):
        final.append(
            {
                "rank":         i,
                "title":        a.get("title"),
                "source_site":  a.get("source_site"),
                "url":          a.get("url"),
                "published_at": _format_published_at(a.get("published_at")),
                "summary":      a.get("summary"),
                "category":     a.get("category"),
                "symbol":       a.get("symbol"),  # original DB symbol
                "matched_symbol": a.get("matched_symbol"),
            }
        )

    return json.dumps(
        {"limit": limit, "count": len(final), "window_used": window, "articles": final},
        ensure_ascii=False,
        default=str,
    )


@mcp.tool()
def compute_trade_setup_metrics(
    symbol: str,
    direction: str,
    entry: float,
    sl: float,
    tp1: float,
    tp2: float,
    base_conviction: int,
    pred_direction: str = None,
    pred_confidence: float = None,
    ff_label: str = None,
    ff_relative_mag: float = None,
    vol_label: str = None,
    vol_ratio_20d: float = None,
    rsi_value: float = None,
    rsi_label: str = None,
    macd_label: str = None,
    news_negative_count: int = 0,
    allow_low_score: bool = False,
) -> str:
    """
    Validate a trade setup and compute R:R + adjusted conviction + position size.

    Claude picks symbol, direction, entry, sl, tp1, tp2, and base_conviction
    (1-10) from price action and S/R judgment. This tool runs the deterministic
    math: R:R formula, conviction adjustments (Pred/FF/Vol deltas),
    position bracket lookup, SHORT gate validation. See v2 Step 9.

    Returns valid=false (with error_msg) when:
      - entry == sl, or wrong sign for direction
      - R:R < 1.2
      - SHORT setup fails the gate (RSI > 70, MACD = BEARISH_CROSS, >=1 NEGATIVE news)
      - adjusted_score < 7 (no qualifying position bracket) -- UNLESS
        allow_low_score=True (see below)

    Args:
        symbol: Ticker symbol (echoed back in response).
        direction: 'LONG' or 'SHORT'.
        entry, sl, tp1, tp2: Trade levels (numbers).
        base_conviction: Integer 1-10 picked by Claude before adjustments.
        pred_direction, pred_confidence: From bundle.raw — used for ±1 adjust.
        ff_label, ff_relative_mag: From bundle.raw — used for FF adjust + dot bien note.
        vol_label, vol_ratio_20d: From bundle.raw — used for Vol adjust + dot bien note.
        rsi_value, rsi_label, macd_label: From bundle.raw — for SHORT gate + unconfirmed-vol note.
        news_negative_count: How many recent news for this symbol have NEGATIVE sentiment
                            (Claude classifies; default 0 means SHORT gate fails).
        allow_low_score: When True (used by the Special Interest deep-dive section),
                         ALL gates are bypassed — R:R minimum, SHORT gate, and score
                         minimum. The tool always returns valid=true with position_pct=0
                         and low_score_override=true. conviction_notes carry specific
                         warnings about which gates would have failed under normal rules.
                         Default False preserves the existing Trade Setups behavior.
    """
    direction = direction.upper()

    # Step 1: R:R + level validation
    rr_valid, rr_str, rr_value, rr_err = _compute_rr(entry, sl, tp1, direction)

    # ── allow_low_score gateway: bypass ALL structural/financial gates ──────
    # When True (Special Interest section), every setup card is shown regardless
    # of quality. All failures are downgraded to conviction_notes warnings.
    if allow_low_score and not rr_valid:
        # R:R computation itself failed (entry==sl or wrong sign).
        # Still produce a card — mark R:R as "N/A" and flag the reason.
        rr_str = "N/A"
        rr_value = 0.0
        rr_valid = True  # pretend the math succeeded so we can continue

    passes_min_rr = rr_value >= _MIN_ACCEPTABLE_RR

    # Step 2: TP2 sanity (must be beyond TP1 in same direction)
    tp2_valid = (
        (direction == "LONG"  and tp2 > tp1)
        or (direction == "SHORT" and tp2 < tp1)
    )

    # Step 3: SHORT gate (only for SHORT direction)
    if direction == "SHORT":
        gate_pass = _passes_short_gate(rsi_value, macd_label, news_negative_count)
    else:
        gate_pass = None

    # Step 4: conviction adjustments
    adjusted, notes = _apply_conviction_adjustments(
        base_score=int(base_conviction),
        direction=direction,
        pred_dir=pred_direction,
        pred_confidence=pred_confidence,
        ff_label=ff_label,
        ff_relative_mag=ff_relative_mag,
        vol_label=vol_label,
        vol_ratio_20d=vol_ratio_20d,
        rsi_label=rsi_label,
        macd_label=macd_label,
    )

    position_pct = _position_pct_for(adjusted)

    # Low-score override for Special Interest section:
    # When caller opted in, ALL failed gates are downgraded to conviction_notes
    # warnings instead of returning valid=false. position_pct is forced to 0
    # and low_score_override=true whenever ANY gate would have failed.
    # If the setup passes ALL gates naturally (healthy setup), normal behavior
    # is preserved — no override, normal position_pct.
    low_score_override = False
    if allow_low_score:
        bypass_notes: list = []
        if rr_err:
            bypass_notes.append(f"levels invalid ({rr_err}) — informational only")
        if not passes_min_rr:
            bypass_notes.append(f"R:R {rr_value} < {_MIN_ACCEPTABLE_RR} — informational only")
        if not tp2_valid:
            bypass_notes.append("tp2 direction invalid — informational only")
        if direction == "SHORT" and not gate_pass:
            bypass_notes.append(
                "SHORT gate failed (need RSI>70, MACD=BEARISH_CROSS, >=1 NEGATIVE news) "
                "— informational only"
            )
        if position_pct is None:
            bypass_notes.append(f"low_score_override: adjusted {adjusted} < 7 — informational only")

        if bypass_notes:
            low_score_override = True
            position_pct = 0
            notes = notes + bypass_notes

    # Step 5: aggregate validity
    invalid_reasons: list = []
    if not allow_low_score:
        if not passes_min_rr:
            invalid_reasons.append(f"R:R {rr_value} < {_MIN_ACCEPTABLE_RR}")
        if not tp2_valid:
            invalid_reasons.append("tp2 must be beyond tp1 in same direction")
        if direction == "SHORT" and not gate_pass:
            invalid_reasons.append(
                "SHORT gate failed (need RSI>70, MACD=BEARISH_CROSS, >=1 NEGATIVE news)"
            )
        if position_pct is None:
            invalid_reasons.append(f"adjusted score {adjusted} below 7 — no position bracket")

    is_valid = len(invalid_reasons) == 0

    return json.dumps(
        {
            "symbol":             symbol.upper(),
            "direction":          direction,
            "valid":              is_valid,
            "error_msg":          "; ".join(invalid_reasons) if invalid_reasons else None,
            "rr":                 rr_str,
            "rr_value":           rr_value,
            "passes_min_rr":      passes_min_rr,
            "passes_short_gate":  gate_pass,
            "tp2_valid":          tp2_valid,
            "base_conviction":    int(base_conviction),
            "adjusted_score":     adjusted,
            "position_pct":       position_pct,
            "conviction_notes":   notes,
            "allow_low_score":    allow_low_score,
            "low_score_override": low_score_override,
        },
        ensure_ascii=False,
        default=str,
    )


@mcp.tool()
def compute_score_only(signal_data: dict) -> str:
    """
    Compute the composite score for a hypothetical signal dict.

    Use this for what-if analysis when you have a custom signal_data dict
    (not necessarily a real symbol). For a real symbol, prefer
    get_dashboard_bundle(symbol) which also runs cleaning + conflict detection.

    Args:
        signal_data: dict with keys rsi_value, macd_label, pred_direction,
                     pred_change_pct, pred_confidence, pred_range_low,
                     pred_range_high, close, ff_label, vol_label.
                     Missing keys treated as None (zero contribution).
    """
    if not isinstance(signal_data, dict):
        return json.dumps(
            {"error": "signal_data must be a dict", "score": None},
            ensure_ascii=False,
        )
    return json.dumps(_compute_score(signal_data), ensure_ascii=False, default=str)


# ── Sprint 5b.5 — Dashboard Rendering ────────────────────────────────────────

@mcp.tool()
def render_dashboard(data: dict, output_path: str = "") -> str:
    """Render the AIMTS dashboard HTML file from a data dict.

    Replaces the v2/v4 pattern where Claude emitted a full ~88KB HTML code
    block each run. Now Claude assembles only the 10 required data
    constants (~5KB) and the server injects them into the pre-built
    renderers/template.html. Saves ~23K output tokens per run.

    The data dict MUST contain all 10 required keys: SYMBOLS_DATA,
    OHLCV_DATA, SCHEDULER_STATUS, NEWS_DATA, NEWS_SENTIMENT,
    TECHNICAL_SUMMARY, COMBINED_INSIGHTS, TRADE_SETUPS,
    SPECIAL_INTEREST_DATA, DASHBOARD_DATE. See renderers/SCHEMA.md for
    the authoritative field-level schema.

    Escaping is NOT your responsibility. Pass Vietnamese prose as plain
    Python strings (UTF-8). The server runs json.dumps(ensure_ascii=False)
    internally and escapes every JS-hostile byte — so no manual \\", \\\\,
    \\u201c, \\u201d, or backtick escapes. This eliminates the #1 cause of
    v2-era dashboard crashes.

    Args:
        data: dict with the 10 required top-level keys.
        output_path: optional explicit HTML output path; empty string
                     triggers auto-naming as .dashboards/aimts_dashboard_<today>.html.
                     Collision suffix "_v2" / "_v3" / ... / "_v99" is applied
                     automatically if the target file already exists.

    Returns:
        JSON string with fields:
          status            - "success" or "error"
          html_path         - absolute path of written HTML (empty on error)
          json_archive_path - absolute path of JSON archive (empty on error)
          bytes_written     - HTML byte count (0 on error)
          errors            - list of validation / IO errors (empty on success)
          warnings          - informational (e.g. "TRADE_SETUPS empty - ...")
    """
    result = _render_dashboard_impl(data, output_path)
    return json.dumps(result, ensure_ascii=False)


if __name__ == "__main__":
    startup()
    mcp.run()
