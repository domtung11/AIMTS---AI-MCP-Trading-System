"""Foreign Flow (Khoi Ngoai) module — Sprint 6a.

Fetches daily foreign investor buy/sell data per symbol via
vnstock_data Trading.foreign_trade() API, stores in the foreign_flow
table, and computes flow signals (STRONG_INFLOW, INFLOW, etc.).

Enhanced metrics:
  - room_pct:      % of foreign ownership room still available
  - foreign_pct:   foreign trading volume as % of total market volume
  - relative_mag:  today's |net_volume| vs 20-day average (>2.0 = unusual)

Signal labels:
  STRONG_INFLOW  : net_volume > 0 for >= STREAK_THRESHOLD consecutive trading days
  INFLOW         : net_volume > 0 today (streak < STREAK_THRESHOLD)
  STRONG_OUTFLOW : net_volume < 0 for >= STREAK_THRESHOLD consecutive trading days
  OUTFLOW        : net_volume < 0 today (streak < STREAK_THRESHOLD)
  NEUTRAL        : no data or net_volume ~ 0

Pattern follows modules/analyst.py (signal computation + DB upsert)
and modules/predictor.py (batch processing + DB read).
"""

import logging
import math
import time
from datetime import date, datetime, timedelta, timezone
from typing import Optional

import pandas as pd

from modules.auth import get_db_connection

logger = logging.getLogger(__name__)

# ── Constants ────────────────────────────────────────────────────────────────

STREAK_THRESHOLD = 3        # days for STRONG_INFLOW / STRONG_OUTFLOW
LOOKBACK_DAYS = 30           # for streak + relative magnitude computation
RELATIVE_MAG_WINDOW = 20    # days for computing average net volume
NET_VOLUME_NOISE_FLOOR = 100  # ignore tiny net volumes as noise


# ── Public API ───────────────────────────────────────────────────────────────

def fetch_and_store(
    symbol: str,
    start: str,
    end: str,
    source: str = "VCI",
) -> dict:
    """Fetch foreign trade data from API and upsert into foreign_flow table.

    Args:
        symbol: Stock ticker e.g. 'VCB'
        start:  Start date YYYY-MM-DD
        end:    End date YYYY-MM-DD
        source: Data source (VCI or CAFEF only; KBS unsupported)

    Returns:
        Dict with symbol, rows_saved, status.
    """
    from modules.fetcher import fetch_foreign_trade

    try:
        df = fetch_foreign_trade(symbol, start, end, source)
        if df is None or df.empty:
            return {"symbol": symbol.upper(), "rows_saved": 0, "status": "no_data"}

        rows_saved = 0
        for _, row in df.iterrows():
            flow_date = pd.Timestamp(row["trading_date"]).date()

            buy_vol = _safe_int(row.get("fr_buy_volume_total"))
            sell_vol = _safe_int(row.get("fr_sell_volume_total"))
            buy_val = _safe_float(row.get("fr_buy_value_total"))
            sell_val = _safe_float(row.get("fr_sell_value_total"))
            net_vol = _safe_int(row.get("fr_net_volume_total"))
            net_val = _safe_float(row.get("fr_net_value_total"))
            room_remaining = _safe_int(row.get("fr_current_room"))
            room_total = _safe_int(row.get("fr_total_room"))

            # room_pct from API (fr_available_percentage is 0-1 ratio)
            avail_pct_raw = row.get("fr_available_percentage")
            room_pct = round(float(avail_pct_raw) * 100, 4) if _is_valid(avail_pct_raw) else None

            _upsert_flow_row(
                symbol=symbol,
                flow_date=flow_date,
                buy_volume=buy_vol,
                sell_volume=sell_vol,
                buy_value=buy_val,
                sell_value=sell_val,
                net_volume=net_vol,
                net_value=net_val,
                room_remaining=room_remaining,
                room_total=room_total,
                room_pct=room_pct,
            )
            rows_saved += 1

        logger.info("Stored %d foreign flow rows for %s", rows_saved, symbol)
        return {"symbol": symbol.upper(), "rows_saved": rows_saved, "status": "ok"}

    except Exception as exc:
        logger.error("fetch_and_store(%s) failed: %s", symbol, exc)
        return {"symbol": symbol.upper(), "rows_saved": 0, "status": "error", "error": str(exc)}


def compute_flow_signals(
    symbol: str,
    target_date: Optional[date] = None,
    *,
    force: bool = False,
    persist: bool = True,
) -> dict:
    """Compute foreign flow signal for a symbol as of target_date.

    Args:
        symbol:      Stock ticker
        target_date: Date to compute for (default: today)
        force:       If True, skip DB stale-check (used by EOD job)
        persist:     If True, write derived fields to DB (False = on-the-fly)

    Returns:
        Dict with signal_label, streak_days, enhanced metrics, from_cache flag.
    """
    sym = symbol.upper()
    target = target_date or date.today()

    # ── Stale-check: return cached if today's signal already computed ────
    if not force:
        cached = _get_cached_from_db(sym, target)
        if cached:
            logger.info("Cache hit (DB): %s foreign flow on %s", sym, target)
            return cached

    # ── Load recent rows for streak + relative magnitude ────────────────
    rows = _load_recent_rows(sym, days=LOOKBACK_DAYS)
    if not rows:
        logger.info("No foreign flow data in DB for %s — returning NEUTRAL", sym)
        return {
            "symbol": sym,
            "flow_date": str(target),
            "net_volume": None,
            "net_value": None,
            "signal_label": "NEUTRAL",
            "streak_days": 0,
            "room_pct": None,
            "foreign_pct": None,
            "relative_mag": None,
            "from_cache": False,
        }

    # Find today's row (or most recent)
    today_row = None
    for r in rows:
        if r["flow_date"] == target:
            today_row = r
            break
    if today_row is None:
        today_row = rows[0]  # most recent available

    net_vol = today_row.get("net_volume") or 0

    # ── Compute streak ──────────────────────────────────────────────────
    streak = _compute_streak(rows)

    # ── Signal label ────────────────────────────────────────────────────
    if abs(net_vol) <= NET_VOLUME_NOISE_FLOOR:
        label = "NEUTRAL"
    elif net_vol > 0:
        label = "STRONG_INFLOW" if streak >= STREAK_THRESHOLD else "INFLOW"
    else:
        label = "STRONG_OUTFLOW" if abs(streak) >= STREAK_THRESHOLD else "OUTFLOW"

    # ── Enhanced: relative magnitude ────────────────────────────────────
    relative_mag = _compute_relative_mag(rows)

    # ── Enhanced: foreign_pct (foreign volume / total market volume) ────
    foreign_pct = _compute_foreign_pct(sym, today_row)

    # ── Gather room_pct from DB row ─────────────────────────────────────
    room_pct = float(today_row["room_pct"]) if today_row.get("room_pct") is not None else None

    # ── Persist derived fields ──────────────────────────────────────────
    if persist:
        _update_derived_fields(
            symbol=sym,
            flow_date=today_row["flow_date"],
            signal_label=label,
            streak_days=streak,
            foreign_pct=foreign_pct,
            relative_mag=relative_mag,
        )

    return {
        "symbol": sym,
        "flow_date": str(today_row["flow_date"]),
        "net_volume": today_row.get("net_volume"),
        "net_value": float(today_row["net_value"]) if today_row.get("net_value") is not None else None,
        "signal_label": label,
        "streak_days": streak,
        "room_pct": room_pct,
        "foreign_pct": foreign_pct,
        "relative_mag": relative_mag,
        "from_cache": False,
    }


def get_latest_flow(symbol: str, days: int = 30) -> list[dict]:
    """Read recent foreign flow rows from DB.

    Args:
        symbol: Stock ticker
        days:   Number of calendar days to look back

    Returns:
        List of dicts sorted by flow_date DESC.
    """
    sql = """
        SELECT symbol, flow_date, buy_volume, sell_volume,
               buy_value, sell_value, net_volume, net_value,
               room_remaining, room_total, room_pct,
               foreign_pct, relative_mag,
               signal_label, streak_days, computed_at
        FROM foreign_flow
        WHERE symbol = %s
          AND flow_date >= CURRENT_DATE - INTERVAL '%s days'
        ORDER BY flow_date DESC
        LIMIT 200
    """
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (symbol.upper(), days))
                rows = cur.fetchall()
        return [dict(r) for r in rows]
    except Exception as exc:
        logger.error("get_latest_flow(%s) failed: %s", symbol, exc)
        return []


def fetch_flow_batch(
    symbols: list[str],
    date_str: str,
    source: str = "VCI",
) -> dict:
    """Batch fetch + compute for EOD job.

    For each symbol:
      1. Fetch today's foreign trade data
      2. Compute flow signal (force=True to overwrite)

    Args:
        symbols:  List of stock tickers
        date_str: Today's date YYYY-MM-DD
        source:   Data source

    Returns:
        Summary dict with success/failed counts and duration.
    """
    start_ms = time.time()
    success_list = []
    failed_list = []

    for symbol in symbols:
        try:
            # Fetch a small window so we can compute streak from existing DB data
            result = fetch_and_store(symbol, date_str, date_str, source)
            if result.get("status") == "error":
                failed_list.append({"symbol": symbol, "error": result.get("error", "unknown")})
                continue

            sig = compute_flow_signals(symbol, force=True)
            success_list.append({
                "symbol": symbol,
                "signal_label": sig.get("signal_label"),
                "streak_days": sig.get("streak_days"),
            })
        except Exception as exc:
            logger.error("Foreign flow batch failed for %s: %s", symbol, exc)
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


# ── Private helpers ──────────────────────────────────────────────────────────

def _upsert_flow_row(
    symbol: str,
    flow_date: date,
    buy_volume: Optional[int],
    sell_volume: Optional[int],
    buy_value: Optional[float],
    sell_value: Optional[float],
    net_volume: Optional[int],
    net_value: Optional[float],
    room_remaining: Optional[int] = None,
    room_total: Optional[int] = None,
    room_pct: Optional[float] = None,
) -> None:
    """Upsert one raw data row into the foreign_flow table."""
    sql = """
        INSERT INTO foreign_flow
            (symbol, flow_date,
             buy_volume, sell_volume, buy_value, sell_value,
             net_volume, net_value,
             room_remaining, room_total, room_pct,
             computed_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (symbol, flow_date)
        DO UPDATE SET
            buy_volume     = EXCLUDED.buy_volume,
            sell_volume    = EXCLUDED.sell_volume,
            buy_value      = EXCLUDED.buy_value,
            sell_value     = EXCLUDED.sell_value,
            net_volume     = EXCLUDED.net_volume,
            net_value      = EXCLUDED.net_value,
            room_remaining = EXCLUDED.room_remaining,
            room_total     = EXCLUDED.room_total,
            room_pct       = EXCLUDED.room_pct,
            computed_at    = EXCLUDED.computed_at
    """
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (
                    symbol.upper(),
                    flow_date,
                    buy_volume,
                    sell_volume,
                    buy_value,
                    sell_value,
                    net_volume,
                    net_value,
                    room_remaining,
                    room_total,
                    room_pct,
                    datetime.now(tz=timezone.utc),
                ))
            conn.commit()
    except Exception as exc:
        logger.error("_upsert_flow_row(%s, %s) failed: %s", symbol, flow_date, exc)
        raise


def _update_derived_fields(
    symbol: str,
    flow_date: date,
    signal_label: str,
    streak_days: int,
    foreign_pct: Optional[float],
    relative_mag: Optional[float],
) -> None:
    """Update computed fields on an existing foreign_flow row."""
    sql = """
        UPDATE foreign_flow
        SET signal_label = %s,
            streak_days  = %s,
            foreign_pct  = %s,
            relative_mag = %s,
            computed_at  = %s
        WHERE symbol = %s AND flow_date = %s
    """
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (
                    signal_label,
                    streak_days,
                    foreign_pct,
                    relative_mag,
                    datetime.now(tz=timezone.utc),
                    symbol.upper(),
                    flow_date,
                ))
            conn.commit()
        logger.info("Updated flow signals: %s %s=%s streak=%d",
                     symbol, signal_label, signal_label, streak_days)
    except Exception as exc:
        logger.error("_update_derived_fields(%s) failed: %s", symbol, exc)
        raise


def _get_cached_from_db(symbol: str, target_date: date) -> Optional[dict]:
    """Check if today's flow already has a computed signal_label."""
    sql = """
        SELECT symbol, flow_date, net_volume, net_value,
               signal_label, streak_days,
               room_pct, foreign_pct, relative_mag
        FROM foreign_flow
        WHERE symbol = %s AND flow_date = %s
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
                "flow_date": str(r["flow_date"]),
                "net_volume": r.get("net_volume"),
                "net_value": float(r["net_value"]) if r.get("net_value") is not None else None,
                "signal_label": r["signal_label"],
                "streak_days": r.get("streak_days", 0),
                "room_pct": float(r["room_pct"]) if r.get("room_pct") is not None else None,
                "foreign_pct": float(r["foreign_pct"]) if r.get("foreign_pct") is not None else None,
                "relative_mag": float(r["relative_mag"]) if r.get("relative_mag") is not None else None,
                "from_cache": True,
            }
        return None
    except Exception as exc:
        logger.error("_get_cached_from_db(%s) failed: %s", symbol, exc)
        return None


def _load_recent_rows(symbol: str, days: int = 30) -> list[dict]:
    """Load recent foreign_flow rows sorted by flow_date DESC."""
    sql = """
        SELECT symbol, flow_date, buy_volume, sell_volume,
               net_volume, net_value, room_pct
        FROM foreign_flow
        WHERE symbol = %s
          AND flow_date >= CURRENT_DATE - INTERVAL '%s days'
        ORDER BY flow_date DESC
        LIMIT 200
    """
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (symbol.upper(), days))
                rows = cur.fetchall()
        return [dict(r) for r in rows]
    except Exception as exc:
        logger.error("_load_recent_rows(%s) failed: %s", symbol, exc)
        return []


def _compute_streak(rows: list[dict]) -> int:
    """Count consecutive same-direction days from most recent row.

    Returns:
        Positive int for inflow streak, negative for outflow streak.
        0 if no clear direction.
    """
    if not rows:
        return 0

    streak = 0
    direction = None  # 1 = inflow, -1 = outflow

    for row in rows:  # rows are sorted DESC (newest first)
        net = row.get("net_volume") or 0
        if abs(net) <= NET_VOLUME_NOISE_FLOOR:
            break  # streak broken by neutral day

        current_dir = 1 if net > 0 else -1
        if direction is None:
            direction = current_dir
            streak = current_dir
        elif current_dir == direction:
            streak += current_dir  # accumulate (+1 or -1)
        else:
            break  # direction changed, streak ends

    return streak


def _compute_relative_mag(rows: list[dict]) -> Optional[float]:
    """Compute |today's net_volume| / avg(|net_volume|) over last 20 days.

    Returns:
        Ratio (e.g. 2.3 means 2.3x the average). None if insufficient data.
    """
    if not rows:
        return None

    today_net = abs(rows[0].get("net_volume") or 0)
    if today_net == 0:
        return 0.0

    # Use rows[1:] for the historical average (exclude today)
    historical = [abs(r.get("net_volume") or 0) for r in rows[1:RELATIVE_MAG_WINDOW + 1]]
    if not historical:
        return None

    avg_net = sum(historical) / len(historical)
    if avg_net == 0:
        return None

    return round(today_net / avg_net, 4)


def _compute_foreign_pct(symbol: str, today_row: dict) -> Optional[float]:
    """Compute foreign trading volume as % of total market volume.

    Gets total_volume from price_history table for the same date.

    Returns:
        Percentage (e.g. 12.5 = 12.5%). None if data unavailable.
    """
    buy_vol = today_row.get("buy_volume") or 0
    sell_vol = today_row.get("sell_volume") or 0
    foreign_total = buy_vol + sell_vol

    if foreign_total == 0:
        return 0.0

    flow_date = today_row.get("flow_date")
    if not flow_date:
        return None

    sql = """
        SELECT volume
        FROM price_history
        WHERE symbol = %s AND time::date = %s
        LIMIT 1
    """
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (symbol.upper(), flow_date))
                row = cur.fetchone()
        if row and row["volume"] and row["volume"] > 0:
            return round(foreign_total / float(row["volume"]) * 100, 4)
        return None
    except Exception as exc:
        logger.error("_compute_foreign_pct(%s) failed: %s", symbol, exc)
        return None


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


def _is_valid(val) -> bool:
    """Check if a value is not None and not NaN."""
    if val is None:
        return False
    try:
        return not math.isnan(float(val))
    except (ValueError, TypeError):
        return False
