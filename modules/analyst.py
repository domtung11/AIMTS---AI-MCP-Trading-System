"""
Technical indicator analyst — Sprint 3 (with cache layer).

Computes RSI(14) and MACD(12,26,9) from price_history stored in PostgreSQL,
then upserts today's signal labels into the signals table.

Signal labels:
  RSI : OVERBOUGHT (>70) | OVERSOLD (<30) | NEUTRAL
  MACD: BULLISH_CROSS | BEARISH_CROSS | NEUTRAL

Cache strategy (Option A):
  1. Stale-check: compute_signals() skips computation if today's signals
     already exist in the DB — reads and returns cached DB values instead.
  2. TTL RAM cache: _load_price_history() caches DataFrames in-process for
     PRICE_CACHE_TTL_SECONDS (1 hour) to avoid repeated DB queries in the
     same session.
"""

import logging
from datetime import date, datetime, timezone, timedelta
from typing import Optional

import pandas as pd

from modules.auth import get_db_connection

from config import get_settings
PRICE_CACHE_TTL_SECONDS = get_settings().price_cache_ttl_minutes * 60

logger = logging.getLogger(__name__)

# ── Constants ────────────────────────────────────────────────────────────────

RSI_PERIOD = 14
MACD_FAST = 12
MACD_SLOW = 26
MACD_SIGNAL = 9

MIN_ROWS_REQUIRED = MACD_SLOW + MACD_SIGNAL + 5   # = 40
LOOKBACK_DAYS = 60


# ── In-process TTL cache for price history ───────────────────────────────────
# Structure: { "SYMBOL": {"df": DataFrame, "cached_at": datetime} }
# Resets automatically on process restart — never stale across days.

_price_cache: dict[str, dict] = {}


# ── Public API ───────────────────────────────────────────────────────────────

def compute_signals(
    symbol: str,
    target_date: Optional[date] = None,
    *,
    force: bool = False,
    persist: bool = True,
) -> dict:
    """
    Compute RSI and MACD for `symbol` as of `target_date` (default: today).

    Cache behaviour:
      - If today's signals already exist in the DB → skip computation,
        read from DB, and return immediately (unless force=True).
      - Price history is loaded via TTL RAM cache (1 hour TTL).

    Args:
        symbol: Stock ticker e.g. 'VCB'
        target_date: Compute signals as of this date (default: today)
        force: If True, skip DB stale-check and always recompute.
               Used by the EOD scheduler to overwrite intraday signals.
        persist: If True (default), upsert computed signals to the DB.
                 Set to False for on-the-fly computations that should not
                 pollute the signals table with potentially incomplete data.

    Returns:
        dict with keys: symbol, signal_date, rsi_value, rsi_label,
                        macd_value, macd_label, summary, rows_used, from_cache
        On failure: returns dict with 'error' key.
    """
    target = target_date or date.today()
    target_str = target.isoformat()

    # ── Stale-check: return cached DB result if signals exist for today ────
    if not force:
        cached = _get_cached_signals_from_db(symbol, target)
        if cached is not None:
            logger.info(f"Cache hit (DB): signals for {symbol} on {target_str} already computed.")
            return cached
    else:
        logger.info(f"Force mode: skipping DB cache check for {symbol} on {target_str}")

    # ── Load price history (TTL RAM cache) ────────────────────────────────
    df = _load_price_history(symbol, lookback=LOOKBACK_DAYS)
    if df is None or len(df) < MIN_ROWS_REQUIRED:
        msg = (
            f"Not enough data for {symbol}: "
            f"need {MIN_ROWS_REQUIRED} rows, got {len(df) if df is not None else 0}"
        )
        logger.warning(msg)
        return {"symbol": symbol, "signal_date": target_str, "error": msg}

    close = df["close"].astype(float)

    # ── RSI ────────────────────────────────────────────────────────────────
    rsi_series = _compute_rsi(close, period=RSI_PERIOD)
    rsi_value = float(rsi_series.iloc[-1])
    rsi_label = _rsi_label(rsi_value)

    # ── MACD ───────────────────────────────────────────────────────────────
    macd_line, signal_line, _ = _compute_macd(
        close, fast=MACD_FAST, slow=MACD_SLOW, signal=MACD_SIGNAL
    )
    macd_value = float(macd_line.iloc[-1])
    macd_label = _macd_label(macd_line, signal_line)

    summary = f"RSI={rsi_value:.1f}({rsi_label}) MACD={macd_value:.4f}({macd_label})"
    logger.info(f"Signals computed for {symbol} on {target_str}: {summary}")

    # ── Upsert into signals table ──────────────────────────────────────────
    if persist:
        _upsert_signal(symbol, target, "RSI", rsi_value, rsi_label)
        _upsert_signal(symbol, target, "MACD", macd_value, macd_label)
    else:
        logger.info(f"persist=False: skipping DB upsert for {symbol} on {target_str}")

    return {
        "symbol": symbol.upper(),
        "signal_date": target_str,
        "rsi_value": round(rsi_value, 4),
        "rsi_label": rsi_label,
        "macd_value": round(macd_value, 6),
        "macd_label": macd_label,
        "summary": summary,
        "rows_used": len(df),
        "from_cache": False,
    }


def get_latest_signals(symbol: str, days: int = 30) -> list[dict]:
    """
    Return the most recent signal rows for `symbol` from the signals table.

    Args:
        symbol: Stock ticker
        days: Number of calendar days to look back (default 30)

    Returns:
        List of dicts: symbol, signal_date, indicator, value, signal_label, computed_at
    """
    sql = """
        SELECT symbol, signal_date, indicator, value, signal_label, computed_at
        FROM signals
        WHERE symbol = %s
          AND signal_date >= CURRENT_DATE - INTERVAL '%s days'
        ORDER BY signal_date DESC, indicator
        LIMIT 200
    """
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (symbol.upper(), days))
                rows = cur.fetchall()
        return [dict(r) for r in rows]
    except Exception as exc:
        logger.error(f"get_latest_signals({symbol}) failed: {exc}")
        return []


def get_latest_price(symbol: str) -> dict:
    """Return the most recent price row for `symbol` from price_history."""
    sql = """
        SELECT symbol, time::date AS date, open, high, low, close, volume, source
        FROM price_history
        WHERE symbol = %s
        ORDER BY time DESC
        LIMIT 1
    """
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (symbol.upper(),))
                row = cur.fetchone()
        return dict(row) if row else {}
    except Exception as exc:
        logger.error(f"get_latest_price({symbol}) failed: {exc}")
        return {}


# ── Internal: cache helpers ──────────────────────────────────────────────────

def _get_cached_signals_from_db(symbol: str, target: date) -> Optional[dict]:
    """
    Check if RSI + MACD signals for (symbol, target) already exist in DB.
    If both rows exist, read and return them as a result dict (from_cache=True).
    Returns None if signals are not yet computed for today.
    """
    sql = """
        SELECT indicator, value, signal_label
        FROM signals
        WHERE symbol = %s
          AND signal_date = %s
          AND indicator IN ('RSI', 'MACD')
        ORDER BY indicator
    """
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (symbol.upper(), target))
                rows = cur.fetchall()

        if len(rows) < 2:
            # Signals not fully computed yet for today
            return None

        data = {row["indicator"]: row for row in rows}
        rsi_value = float(data["RSI"]["value"])
        rsi_label = data["RSI"]["signal_label"]
        macd_value = float(data["MACD"]["value"])
        macd_label = data["MACD"]["signal_label"]
        summary = f"RSI={rsi_value:.1f}({rsi_label}) MACD={macd_value:.4f}({macd_label})"

        return {
            "symbol": symbol.upper(),
            "signal_date": target.isoformat(),
            "rsi_value": round(rsi_value, 4),
            "rsi_label": rsi_label,
            "macd_value": round(macd_value, 6),
            "macd_label": macd_label,
            "summary": summary,
            "rows_used": None,
            "from_cache": True,
        }
    except Exception as exc:
        logger.error(f"_get_cached_signals_from_db({symbol}) failed: {exc}")
        return None


def _is_price_cache_valid(symbol: str) -> bool:
    """Return True if the RAM cache entry for symbol exists and is within TTL."""
    entry = _price_cache.get(symbol.upper())
    if entry is None:
        return False
    age = (datetime.now(tz=timezone.utc) - entry["cached_at"]).total_seconds()
    return age < PRICE_CACHE_TTL_SECONDS


# ── Internal: DB helpers ─────────────────────────────────────────────────────

def _load_price_history(symbol: str, lookback: int = 60) -> Optional[pd.DataFrame]:
    """
    Fetch the last `lookback` trading rows for `symbol` from price_history.

    TTL RAM cache: if a valid cache entry exists (within 1 hour), return it
    directly without querying the DB. Otherwise fetch from DB and cache result.

    Returns a DataFrame sorted by time ascending, or None on error.
    """
    sym = symbol.upper()

    # ── RAM cache hit ──────────────────────────────────────────────────────
    if _is_price_cache_valid(sym):
        logger.info(f"Cache hit (RAM): price history for {sym}")
        return _price_cache[sym]["df"]

    # ── DB fetch ───────────────────────────────────────────────────────────
    sql = """
        SELECT time, close
        FROM price_history
        WHERE symbol = %s
        ORDER BY time DESC
        LIMIT %s
    """
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (sym, lookback))
                rows = cur.fetchall()
        if not rows:
            return None
        df = pd.DataFrame([dict(r) for r in rows])
        df = df.sort_values("time").reset_index(drop=True)

        # ── Store in RAM cache ─────────────────────────────────────────────
        _price_cache[sym] = {
            "df": df,
            "cached_at": datetime.now(tz=timezone.utc),
        }
        logger.info(f"Cache miss (RAM): loaded {len(df)} rows for {sym} from DB, cached for {PRICE_CACHE_TTL_SECONDS}s")
        return df

    except Exception as exc:
        logger.error(f"_load_price_history({symbol}) failed: {exc}")
        return None


def _upsert_signal(
    symbol: str,
    signal_date: date,
    indicator: str,
    value: float,
    label: str,
) -> None:
    """Upsert one row into the signals table."""
    sql = """
        INSERT INTO signals
            (symbol, signal_date, indicator, value, signal_label, computed_at)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (symbol, signal_date, indicator)
        DO UPDATE SET
            value        = EXCLUDED.value,
            signal_label = EXCLUDED.signal_label,
            computed_at  = EXCLUDED.computed_at
    """
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    sql,
                    (
                        symbol.upper(),
                        signal_date,
                        indicator,
                        value,
                        label,
                        datetime.now(tz=timezone.utc),
                    ),
                )
            conn.commit()
        logger.info(f"Upserted signal: {symbol} {indicator}={label} on {signal_date}")
    except Exception as exc:
        logger.error(f"_upsert_signal({symbol}, {indicator}) failed: {exc}")
        raise


# ── Internal: indicator math ─────────────────────────────────────────────────

def _compute_rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """
    Wilder's RSI using EWM (exponential weighted moving average).
    Returns a Series of RSI values (0–100), NaN for the first `period` rows.
    """
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)

    avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()

    rs = avg_gain / avg_loss.replace(0, float("nan"))
    rsi = 100 - (100 / (1 + rs))
    rsi[avg_loss == 0] = 100.0
    rsi[avg_gain == 0] = 0.0
    return rsi


def _compute_macd(
    close: pd.Series,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """
    Standard MACD computation.
    Returns: (macd_line, signal_line, histogram)
    """
    ema_fast = close.ewm(span=fast, adjust=False).mean()
    ema_slow = close.ewm(span=slow, adjust=False).mean()
    macd_line = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=signal, adjust=False).mean()
    histogram = macd_line - signal_line
    return macd_line, signal_line, histogram


def _rsi_label(rsi_value: float) -> str:
    if rsi_value > 70:
        return "OVERBOUGHT"
    if rsi_value < 30:
        return "OVERSOLD"
    return "NEUTRAL"


def _macd_label(macd_line: pd.Series, signal_line: pd.Series) -> str:
    """
    Detect crossover using the last two rows + return current posture.

    BULLISH_CROSS : MACD crossed above signal line this bar.
    BEARISH_CROSS : MACD crossed below signal line this bar.
    BULLISH       : MACD is above signal line (no cross this bar).
    BEARISH       : MACD is below signal line (no cross this bar).
    NEUTRAL       : Not enough data (first bar).
    """
    if len(macd_line) < 2:
        return "NEUTRAL"

    prev_diff = float(macd_line.iloc[-2]) - float(signal_line.iloc[-2])
    curr_diff = float(macd_line.iloc[-1]) - float(signal_line.iloc[-1])

    if prev_diff < 0 and curr_diff >= 0:
        return "BULLISH_CROSS"
    if prev_diff > 0 and curr_diff <= 0:
        return "BEARISH_CROSS"
    # No cross — return current posture
    if curr_diff > 0:
        return "BULLISH"
    if curr_diff < 0:
        return "BEARISH"
    return "NEUTRAL"
