import sys
import os
import logging
import json
from datetime import datetime, timezone, timedelta
from modules.watchlist import add_symbol, remove_symbol, load_watchlist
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

# Fix Windows encoding FIRST before anything else
os.environ["PYTHONIOENCODING"] = "utf-8"
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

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

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stderr,
)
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


def _onboard_symbol(symbol: str, source: str = "VCI") -> dict:
    """Fetch full history for a newly added watchlist symbol.

    Onboarding fetches:
      - 1100 days (~3 years) of OHLCV for TimesFM predictions
      - 100 days of foreign flow for streak/signal computation
      - Initial RSI/MACD signal computation

    All steps are best-effort — failures are logged but do not
    prevent the symbol from being added to the watchlist.

    Args:
        symbol: Stock ticker
        source: Data source (default VCI)

    Returns:
        Dict with price_rows, ff_rows, signals summary.
    """
    from datetime import date, timedelta
    from modules.fetcher import fetch_price_history as _ob_fetch
    from modules.storage import upsert_price_history as _ob_upsert

    today = date.today()
    result = {"symbol": symbol.upper(), "price_rows": 0, "ff_rows": 0, "signals": None}

    # 1. Price history (~3 years for TimesFM)
    start = (today - timedelta(days=1100)).isoformat()
    end = today.isoformat()
    try:
        df = _ob_fetch(symbol, start, end, source)
        rows = _ob_upsert(df, symbol, source)
        result["price_rows"] = rows
        logger.info("Onboard: %s — %d price rows fetched", symbol, rows)
    except Exception as exc:
        logger.warning("Onboard price fetch failed for %s: %s", symbol, exc)

    # 2. Foreign flow (100 days)
    try:
        from config import get_settings as _ob_settings
        if _ob_settings().foreign_flow_enabled:
            from modules.foreign_flow import fetch_and_store as _ob_ff
            ff_start = (today - timedelta(days=100)).isoformat()
            ff = _ob_ff(symbol, ff_start, end, source)
            result["ff_rows"] = ff.get("rows_saved", 0)
            logger.info("Onboard: %s — %d FF rows fetched", symbol, result["ff_rows"])
    except Exception as exc:
        logger.warning("Onboard FF fetch failed for %s: %s", symbol, exc)

    # 3. Initial RSI/MACD signals
    try:
        from modules.analyst import compute_signals as _ob_signals
        sig = _ob_signals(symbol, force=True)
        result["signals"] = sig.get("summary", "computed")
        logger.info("Onboard: %s — signals computed: %s", symbol, result["signals"])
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
            logger.info("Onboard: %s — %d volume signals computed", symbol, vol_count)
    except Exception as exc:
        logger.warning("Onboard volume signals failed for %s: %s", symbol, exc)

    return result


@mcp.tool()
def add_to_watchlist(symbol: str) -> str:
    """
    Add a stock symbol to the watchlist.

    Args:
        symbol: Stock ticker, e.g. 'TCB', 'MWG'

    Returns:
        JSON with status ('added' | 'already_exists'), symbol, and current watchlist.
    """
    result = add_symbol(symbol)
    if result["status"] == "added":
        onboard = _onboard_symbol(symbol)
        result["onboarding"] = onboard
    return json.dumps(result, ensure_ascii=False, default=str)


@mcp.tool()
def remove_from_watchlist(symbol: str) -> str:
    """
    Remove a stock symbol from the watchlist.

    Args:
        symbol: Stock ticker to remove, e.g. 'VIC'

    Returns:
        JSON with status ('removed' | 'not_found'), symbol, and current watchlist.
    """
    result = remove_symbol(symbol)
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


if __name__ == "__main__":
    startup()
    mcp.run()
