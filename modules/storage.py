import logging
import time
import pandas as pd
from datetime import datetime, timezone
from modules.auth import get_db_connection

logger = logging.getLogger(__name__)


def upsert_price_history(df: pd.DataFrame, symbol: str, source: str = "VCI") -> int:
    """
    Upsert DataFrame OHLCV vào bảng price_history.
    Nếu (symbol, time) đã tồn tại → cập nhật giá trị mới.

    Returns:
        Số hàng đã insert/update
    """
    if df is None or df.empty:
        logger.warning(f"upsert_price_history: DataFrame rỗng cho {symbol}")
        return 0

    rows = 0
    start_ms = time.time()

    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                for _, row in df.iterrows():
                    cur.execute(
                        """
                        INSERT INTO price_history
                            (symbol, time, open, high, low, close, volume, source)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (symbol, time)
                        DO UPDATE SET
                            open   = EXCLUDED.open,
                            high   = EXCLUDED.high,
                            low    = EXCLUDED.low,
                            close  = EXCLUDED.close,
                            volume = EXCLUDED.volume,
                            source = EXCLUDED.source
                        """,
                        (
                            symbol.upper(),
                            row.get("time"),
                            row.get("open"),
                            row.get("high"),
                            row.get("low"),
                            row.get("close"),
                            row.get("volume"),
                            source,
                        ),
                    )
                    rows += 1
            conn.commit()

        duration_ms = int((time.time() - start_ms) * 1000)
        _log_fetch(symbol, "success", rows, None, source, duration_ms)
        logger.info(f"Upsert {rows} rows for {symbol} in {duration_ms}ms")
        return rows

    except Exception as e:
        _log_fetch(symbol, "error", 0, str(e), source)
        logger.error(f"upsert_price_history({symbol}) error: {e}")
        raise


def fetch_ohlcv(symbol: str, days: int = 30) -> list[dict]:
    """
    Fetch OHLCV rows from price_history for a symbol.

    Args:
        symbol: Stock ticker e.g. 'VCB'
        days:   Number of calendar days to look back (default 30)

    Returns:
        List of dicts: time, open, high, low, close, volume, source
        Sorted by time ascending.
    """
    sql = """
        SELECT
            time::date  AS date,
            open, high, low, close, volume, source
        FROM price_history
        WHERE symbol = %s
          AND time >= CURRENT_DATE - INTERVAL '%s days'
        ORDER BY time ASC
    """
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (symbol.upper(), days))
                rows = cur.fetchall()
        return [dict(r) for r in rows]
    except Exception as exc:
        logger.error(f"fetch_ohlcv({symbol}, {days}) error: {exc}")
        return []


def get_existing_price_dates(
    symbols: list[str],
    start_date,
    end_date,
) -> dict[str, set]:
    """
    Query which dates have price_history data for each symbol in a range.

    Used by gap-fill to compare expected trading days vs actual data.
    Single batched query for all symbols.

    Args:
        symbols:    List of stock tickers
        start_date: Start date (date or str)
        end_date:   End date (date or str)

    Returns:
        Dict mapping symbol -> set of dates with data.
        Symbols with no data are omitted (not in the dict).
    """
    if not symbols:
        return {}

    sql = """
        SELECT symbol, time::date AS trade_date
        FROM price_history
        WHERE symbol = ANY(%s)
          AND time::date >= %s
          AND time::date <= %s
        ORDER BY symbol, trade_date
    """
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (
                    [s.upper() for s in symbols],
                    start_date,
                    end_date,
                ))
                rows = cur.fetchall()
        result: dict[str, set] = {}
        for r in rows:
            result.setdefault(r["symbol"], set()).add(r["trade_date"])
        return result
    except Exception as exc:
        logger.error("get_existing_price_dates failed: %s", exc)
        return {}


def _log_fetch(
    symbol: str,
    status: str,
    rows_inserted: int,
    error_message: str | None,
    source: str = "VCI",
    duration_ms: int = 0,
) -> None:
    """Ghi một record vào fetch_log."""
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO fetch_log
                        (symbol, fetched_at, status, rows_inserted, error_message, source, duration_ms)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        symbol.upper(),
                        datetime.now(tz=timezone.utc),
                        status,
                        rows_inserted,
                        error_message,
                        source,
                        duration_ms,
                    ),
                )
            conn.commit()
    except Exception as log_err:
        logger.error(f"Cannot write fetch_log: {log_err}")


def get_latest_fetch(symbol: str) -> dict:
    """Trả về thông tin lần fetch cuối cùng của một mã."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT symbol, fetched_at, status, rows_inserted, error_message, duration_ms
                FROM fetch_log
                WHERE symbol = %s
                ORDER BY fetched_at DESC
                LIMIT 1
                """,
                (symbol.upper(),),
            )
            row = cur.fetchone()
    return dict(row) if row else {"symbol": symbol, "status": "never_fetched"}


def get_cache_status(symbol: str) -> dict:
    """Kiểm tra dữ liệu hiện có trong price_history cho một mã."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    symbol,
                    COUNT(*)          AS rows,
                    MIN(time)::date   AS date_from,
                    MAX(time)::date   AS date_to,
                    MAX(time) > NOW() - INTERVAL '2 days' AS is_fresh
                FROM price_history
                WHERE symbol = %s
                GROUP BY symbol
                """,
                (symbol.upper(),),
            )
            row = cur.fetchone()
    if row:
        return {**dict(row), "has_data": True}
    return {"symbol": symbol, "has_data": False, "rows": 0}


def query_db(sql: str) -> list[dict]:
    """
    Chạy câu SQL SELECT do Claude tạo ra.
    Chỉ cho phép SELECT — từ chối INSERT/UPDATE/DELETE/DROP.
    """
    normalized = sql.strip().upper()
    forbidden = ("INSERT", "UPDATE", "DELETE", "DROP", "TRUNCATE", "ALTER", "CREATE")
    if not normalized.startswith("SELECT"):
        raise ValueError("Only SELECT queries are allowed")
    for kw in forbidden:
        if kw in normalized:
            raise ValueError(f"Keyword '{kw}' is not allowed in query_db")

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            rows = cur.fetchall()
    return [dict(r) for r in rows]
