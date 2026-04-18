"""Volume Confirmation module -- Sprint 6b.

Computes daily volume confirmation signals per symbol, derived from the
existing price_history table (no separate API fetch needed).

Core question answered: "Did the price move have enough participation
behind it to be trusted?"  A rally on rising volume is confirmed; a
rally on shrinking volume is suspicious.

Signal labels (5):
  STRONG_BULLISH : price up >= 0.1% AND volume_ratio_20d >= STRONG_VOL_RATIO (2.0)
  BULLISH        : price up >= 0.1% AND volume_ratio_20d >= HIGH_VOL_RATIO (1.5)
  STRONG_BEARISH : price down >= 0.1% AND volume_ratio_20d >= STRONG_VOL_RATIO
  BEARISH        : price down >= 0.1% AND volume_ratio_20d >= HIGH_VOL_RATIO
  NEUTRAL        : flat day, low-volume move, or insufficient history

Derived metrics stored:
  - volume_ratio_20d : volume / avg_volume(prior 20d)   -> drives label
  - volume_ratio_10d : volume / avg_volume(prior 10d)   -> display only
  - price_change_pct : (close - prev_close) / prev_close * 100
  - streak_days      : consecutive same-direction confirmations (+/-)

Pattern mirrors modules/foreign_flow.py (Sprint 6a).
"""

import logging
import math
import time
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from modules.auth import get_db_connection

logger = logging.getLogger(__name__)

# Constants ────────────────────────────────────────────────────────────────

PRICE_CHANGE_NOISE_PCT = 0.1   # |%change| < 0.1% -> treat as flat -> NEUTRAL
LOOKBACK_DAYS = 30             # calendar days back from target (gives ~22 trading days)
AVG_WINDOW_PRIMARY = 20        # 20-day baseline (drives signal_label)
AVG_WINDOW_DISPLAY = 10        # 10-day baseline (display only)
HIGH_VOL_RATIO_DEFAULT = 1.5
STRONG_VOL_RATIO_DEFAULT = 2.0
SIGNAL_HISTORY_DAYS = 30       # history window for streak computation


# ── Public API ───────────────────────────────────────────────────────────────

def compute_volume_signals(
    symbol: str,
    target_date: Optional[date] = None,
    *,
    force: bool = False,
    persist: bool = True,
) -> dict:
    """Compute volume confirmation signal for a symbol on target_date.

    Args:
        symbol:      Stock ticker
        target_date: Date to compute for (default: today)
        force:       If True, skip DB stale-check (used by EOD job)
        persist:     If True, write row to volume_signals table

    Returns:
        Dict with signal_label, streak_days, volume_ratio_20d, volume_ratio_10d,
        avg_volume_20d, avg_volume_10d, volume, close, price_change_pct,
        from_cache flag.
    """
    sym = symbol.upper()
    target = target_date or date.today()

    # ── Stale-check: return cached if today's signal already computed ───
    if not force:
        cached = _get_cached_from_db(sym, target)
        if cached:
            logger.info("Cache hit (DB): %s volume signal on %s", sym, target)
            return cached

    # ── Load recent OHLCV (need 21+ rows: 20d baseline + today) ─────────
    ohlcv = _load_recent_ohlcv(sym, target, lookback_days=LOOKBACK_DAYS)
    if not ohlcv or len(ohlcv) < 2:
        logger.info("Insufficient OHLCV for %s on %s -- returning NEUTRAL", sym, target)
        return _empty_response(sym, target)

    # Find the row matching target_date (rows sorted ASC by date)
    target_idx = -1
    for i, r in enumerate(ohlcv):
        rd = r.get("date")
        if rd == target:
            target_idx = i
            break
    if target_idx == -1:
        # No row for target_date -- use most recent available row
        target_idx = len(ohlcv) - 1
    if target_idx == 0:
        # No prior row to compute price_change against
        logger.info("No prior OHLCV row for %s on %s -- returning NEUTRAL", sym, target)
        return _empty_response(sym, target)

    today_row = ohlcv[target_idx]
    prev_row = ohlcv[target_idx - 1]

    today_close = _safe_float(today_row.get("close"))
    prev_close = _safe_float(prev_row.get("close"))
    today_volume = _safe_int(today_row.get("volume"))
    actual_date = today_row.get("date") or target

    if today_close is None or prev_close is None or prev_close == 0:
        return _empty_response(sym, target)

    price_change_pct = round((today_close - prev_close) / prev_close * 100, 4)

    # ── Compute baselines from rows STRICTLY BEFORE target_idx ─────────
    historical_ohlcv = ohlcv[:target_idx]  # all rows before today
    avg_20d, avg_10d = _compute_avg_volumes(historical_ohlcv)

    ratio_20d = (
        round(today_volume / avg_20d, 4)
        if today_volume is not None and avg_20d and avg_20d > 0
        else None
    )
    ratio_10d = (
        round(today_volume / avg_10d, 4)
        if today_volume is not None and avg_10d and avg_10d > 0
        else None
    )

    # ── Determine signal label ──────────────────────────────────────────
    label = _label_from_ratio_and_change(ratio_20d, price_change_pct)

    # ── Compute streak: prior signals + today's label ───────────────────
    historical_signals = _load_recent_signals(sym, actual_date, days=SIGNAL_HISTORY_DAYS)
    streak = _compute_streak(label, historical_signals)

    # ── Persist ─────────────────────────────────────────────────────────
    if persist:
        _upsert_volume_row(
            symbol=sym,
            signal_date=actual_date,
            volume=today_volume,
            close=today_close,
            price_change_pct=price_change_pct,
            avg_volume_20d=avg_20d,
            avg_volume_10d=avg_10d,
            volume_ratio_20d=ratio_20d,
            volume_ratio_10d=ratio_10d,
            signal_label=label,
            streak_days=streak,
        )

    return {
        "symbol": sym,
        "signal_date": str(actual_date),
        "volume": today_volume,
        "close": today_close,
        "price_change_pct": price_change_pct,
        "avg_volume_20d": avg_20d,
        "avg_volume_10d": avg_10d,
        "volume_ratio_20d": ratio_20d,
        "volume_ratio_10d": ratio_10d,
        "signal_label": label,
        "streak_days": streak,
        "from_cache": False,
    }


def get_latest_volume(symbol: str, days: int = 30) -> list[dict]:
    """Read recent volume_signals rows from DB.

    Args:
        symbol: Stock ticker
        days:   Number of calendar days to look back

    Returns:
        List of dicts sorted by signal_date DESC.
    """
    sql = """
        SELECT symbol, signal_date,
               volume, close, price_change_pct,
               avg_volume_20d, avg_volume_10d,
               volume_ratio_20d, volume_ratio_10d,
               signal_label, streak_days, computed_at
        FROM volume_signals
        WHERE symbol = %s
          AND signal_date >= CURRENT_DATE - INTERVAL '%s days'
        ORDER BY signal_date DESC
        LIMIT 200
    """
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (symbol.upper(), days))
                rows = cur.fetchall()
        return [dict(r) for r in rows]
    except Exception as exc:
        logger.error("get_latest_volume(%s) failed: %s", symbol, exc)
        return []


def compute_volume_batch(symbols: list[str], date_str: str) -> dict:
    """Batch compute volume signals for EOD job.

    For each symbol, computes today's volume signal (force=True to overwrite).
    Reads OHLCV from price_history -- no API fetch.

    Args:
        symbols:  List of stock tickers
        date_str: Today's date YYYY-MM-DD

    Returns:
        Summary dict with success/failed counts and duration.
    """
    start_ms = time.time()
    success_list: list[dict] = []
    failed_list: list[dict] = []

    try:
        target = datetime.strptime(date_str, "%Y-%m-%d").date()
    except (ValueError, TypeError) as exc:
        logger.error("compute_volume_batch: invalid date_str %s: %s", date_str, exc)
        return {
            "status": "failed",
            "success_count": 0,
            "failed_count": len(symbols),
            "success": [],
            "failed": [{"symbol": s, "error": "invalid_date"} for s in symbols],
            "duration_ms": 0,
        }

    for symbol in symbols:
        try:
            sig = compute_volume_signals(symbol, target_date=target, force=True)
            success_list.append({
                "symbol": symbol,
                "signal_label": sig.get("signal_label"),
                "streak_days": sig.get("streak_days"),
                "volume_ratio_20d": sig.get("volume_ratio_20d"),
            })
        except Exception as exc:
            logger.error("Volume batch failed for %s: %s", symbol, exc)
            failed_list.append({"symbol": symbol, "error": str(exc)})

    duration_ms = int((time.time() - start_ms) * 1000)
    status = "ok" if not failed_list else ("partial" if success_list else "failed")

    return {
        "status": status,
        "success_count": len(success_list),
        "failed_count": len(failed_list),
        "success": success_list,
        "failed": failed_list,
        "duration_ms": duration_ms,
    }


# ── Signal logic helpers ─────────────────────────────────────────────────────

def _label_from_ratio_and_change(
    ratio_20d: Optional[float],
    price_change_pct: Optional[float],
) -> str:
    """Map (ratio_20d, price_change_pct) -> 5-enum signal label.

    Reads HIGH and STRONG ratio thresholds from config (lru_cached).
    """
    if ratio_20d is None or price_change_pct is None:
        return "NEUTRAL"

    high, strong = _get_thresholds()

    if abs(price_change_pct) < PRICE_CHANGE_NOISE_PCT:
        return "NEUTRAL"  # flat day

    if price_change_pct > 0:
        if ratio_20d >= strong:
            return "STRONG_BULLISH"
        if ratio_20d >= high:
            return "BULLISH"
        return "NEUTRAL"  # rally on low vol = unconfirmed
    else:  # price_change_pct < 0
        if ratio_20d >= strong:
            return "STRONG_BEARISH"
        if ratio_20d >= high:
            return "BEARISH"
        return "NEUTRAL"  # decline on low vol = no panic


def _label_direction(label: Optional[str]) -> int:
    """Map signal_label -> direction (+1 bullish, -1 bearish, 0 neutral)."""
    if label in ("BULLISH", "STRONG_BULLISH"):
        return 1
    if label in ("BEARISH", "STRONG_BEARISH"):
        return -1
    return 0


def _compute_streak(today_label: str, historical_signals: list[dict]) -> int:
    """Count consecutive same-direction confirmations.

    Args:
        today_label:        Today's just-computed signal_label
        historical_signals: Prior volume_signals rows, sorted DESC by signal_date,
                            EXCLUDING today's row.

    Returns:
        Positive int for bullish streak, negative for bearish streak.
        0 if today is NEUTRAL.
    """
    today_dir = _label_direction(today_label)
    if today_dir == 0:
        return 0

    streak = today_dir  # +1 or -1
    for row in historical_signals:  # DESC: newest first
        prev_dir = _label_direction(row.get("signal_label"))
        if prev_dir == today_dir:
            streak += today_dir
        else:
            break  # direction changed or NEUTRAL day -> streak ends

    return streak


def _compute_avg_volumes(
    historical_ohlcv: list[dict],
) -> tuple[Optional[float], Optional[float]]:
    """Compute (avg_20d, avg_10d) from historical OHLCV rows.

    Args:
        historical_ohlcv: List of OHLCV dicts sorted ASC by date,
                          EXCLUDING today's row.

    Returns:
        (avg_volume_20d, avg_volume_10d). Either may be None if
        insufficient data.
    """
    if not historical_ohlcv:
        return None, None

    # Take the LAST N rows (most recent prior days)
    last_20 = historical_ohlcv[-AVG_WINDOW_PRIMARY:]
    last_10 = historical_ohlcv[-AVG_WINDOW_DISPLAY:]

    valid_20 = [_safe_int(r.get("volume")) for r in last_20]
    valid_20 = [v for v in valid_20 if v is not None and v >= 0]
    valid_10 = [_safe_int(r.get("volume")) for r in last_10]
    valid_10 = [v for v in valid_10 if v is not None and v >= 0]

    avg_20 = round(sum(valid_20) / len(valid_20), 2) if len(valid_20) >= AVG_WINDOW_PRIMARY else None
    avg_10 = round(sum(valid_10) / len(valid_10), 2) if len(valid_10) >= AVG_WINDOW_DISPLAY else None

    return avg_20, avg_10


# ── DB helpers ───────────────────────────────────────────────────────────────

def _load_recent_ohlcv(
    symbol: str,
    target: date,
    lookback_days: int = LOOKBACK_DAYS,
) -> list[dict]:
    """Load OHLCV rows for symbol from (target - lookback_days) up to target.

    Returns rows sorted ASC by date. Each row has keys:
        date, open, high, low, close, volume.
    """
    sql = """
        SELECT
            time::date AS date,
            open, high, low, close, volume
        FROM price_history
        WHERE symbol = %s
          AND time::date >= %s
          AND time::date <= %s
        ORDER BY time ASC
    """
    start_date = target - timedelta(days=lookback_days)
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (symbol.upper(), start_date, target))
                rows = cur.fetchall()
        return [dict(r) for r in rows]
    except Exception as exc:
        logger.error("_load_recent_ohlcv(%s, %s) failed: %s", symbol, target, exc)
        return []


def _load_recent_signals(
    symbol: str,
    before_date: date,
    days: int = SIGNAL_HISTORY_DAYS,
) -> list[dict]:
    """Load prior volume_signals rows STRICTLY BEFORE before_date.

    Returns rows sorted DESC by signal_date (newest first).
    """
    sql = """
        SELECT signal_date, signal_label, streak_days
        FROM volume_signals
        WHERE symbol = %s
          AND signal_date < %s
          AND signal_date >= %s::date - INTERVAL '%s days'
        ORDER BY signal_date DESC
        LIMIT 200
    """
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (symbol.upper(), before_date, before_date, days))
                rows = cur.fetchall()
        return [dict(r) for r in rows]
    except Exception as exc:
        logger.error("_load_recent_signals(%s) failed: %s", symbol, exc)
        return []


def _upsert_volume_row(
    symbol: str,
    signal_date: date,
    volume: Optional[int],
    close: Optional[float],
    price_change_pct: Optional[float],
    avg_volume_20d: Optional[float],
    avg_volume_10d: Optional[float],
    volume_ratio_20d: Optional[float],
    volume_ratio_10d: Optional[float],
    signal_label: str,
    streak_days: int,
) -> None:
    """Upsert one row into the volume_signals table."""
    sql = """
        INSERT INTO volume_signals
            (symbol, signal_date,
             volume, close, price_change_pct,
             avg_volume_20d, avg_volume_10d,
             volume_ratio_20d, volume_ratio_10d,
             signal_label, streak_days, computed_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (symbol, signal_date)
        DO UPDATE SET
            volume            = EXCLUDED.volume,
            close             = EXCLUDED.close,
            price_change_pct  = EXCLUDED.price_change_pct,
            avg_volume_20d    = EXCLUDED.avg_volume_20d,
            avg_volume_10d    = EXCLUDED.avg_volume_10d,
            volume_ratio_20d  = EXCLUDED.volume_ratio_20d,
            volume_ratio_10d  = EXCLUDED.volume_ratio_10d,
            signal_label      = EXCLUDED.signal_label,
            streak_days       = EXCLUDED.streak_days,
            computed_at       = EXCLUDED.computed_at
    """
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (
                    symbol.upper(),
                    signal_date,
                    volume,
                    close,
                    price_change_pct,
                    avg_volume_20d,
                    avg_volume_10d,
                    volume_ratio_20d,
                    volume_ratio_10d,
                    signal_label,
                    streak_days,
                    datetime.now(tz=timezone.utc),
                ))
            conn.commit()
        logger.info(
            "Volume signal stored: %s %s label=%s streak=%d ratio_20d=%s",
            symbol, signal_date, signal_label, streak_days, volume_ratio_20d,
        )
    except Exception as exc:
        logger.error("_upsert_volume_row(%s, %s) failed: %s", symbol, signal_date, exc)
        raise


def _get_cached_from_db(symbol: str, target_date: date) -> Optional[dict]:
    """Check if today's volume signal is already computed."""
    sql = """
        SELECT symbol, signal_date,
               volume, close, price_change_pct,
               avg_volume_20d, avg_volume_10d,
               volume_ratio_20d, volume_ratio_10d,
               signal_label, streak_days
        FROM volume_signals
        WHERE symbol = %s AND signal_date = %s
          AND signal_label IS NOT NULL
    """
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (symbol.upper(), target_date))
                row = cur.fetchone()
        if row:
            r = dict(row)
            return {
                "symbol": r["symbol"],
                "signal_date": str(r["signal_date"]),
                "volume": r.get("volume"),
                "close": float(r["close"]) if r.get("close") is not None else None,
                "price_change_pct": float(r["price_change_pct"]) if r.get("price_change_pct") is not None else None,
                "avg_volume_20d": float(r["avg_volume_20d"]) if r.get("avg_volume_20d") is not None else None,
                "avg_volume_10d": float(r["avg_volume_10d"]) if r.get("avg_volume_10d") is not None else None,
                "volume_ratio_20d": float(r["volume_ratio_20d"]) if r.get("volume_ratio_20d") is not None else None,
                "volume_ratio_10d": float(r["volume_ratio_10d"]) if r.get("volume_ratio_10d") is not None else None,
                "signal_label": r["signal_label"],
                "streak_days": r.get("streak_days", 0),
                "from_cache": True,
            }
        return None
    except Exception as exc:
        logger.error("_get_cached_from_db(%s) failed: %s", symbol, exc)
        return None


# ── Internal helpers ─────────────────────────────────────────────────────────

def _empty_response(symbol: str, target: date) -> dict:
    """Return a NEUTRAL response when data is insufficient."""
    return {
        "symbol": symbol.upper(),
        "signal_date": str(target),
        "volume": None,
        "close": None,
        "price_change_pct": None,
        "avg_volume_20d": None,
        "avg_volume_10d": None,
        "volume_ratio_20d": None,
        "volume_ratio_10d": None,
        "signal_label": "NEUTRAL",
        "streak_days": 0,
        "from_cache": False,
    }


def _get_thresholds() -> tuple[float, float]:
    """Return (high_ratio, strong_ratio) from config or defaults."""
    try:
        from config import get_settings
        s = get_settings()
        high = getattr(s, "volume_high_ratio", HIGH_VOL_RATIO_DEFAULT)
        strong = getattr(s, "volume_strong_ratio", STRONG_VOL_RATIO_DEFAULT)
        return float(high), float(strong)
    except Exception:
        return HIGH_VOL_RATIO_DEFAULT, STRONG_VOL_RATIO_DEFAULT


# ── Value conversion helpers ─────────────────────────────────────────────────

def _safe_int(val) -> Optional[int]:
    """Convert to int, return None for NaN/None."""
    if val is None:
        return None
    try:
        f = float(val)
        if math.isnan(f):
            return None
        return int(f)
    except (ValueError, TypeError):
        return None


def _safe_float(val) -> Optional[float]:
    """Convert to float, return None for NaN/None."""
    if val is None:
        return None
    try:
        f = float(val)
        if math.isnan(f):
            return None
        return f
    except (ValueError, TypeError):
        return None
