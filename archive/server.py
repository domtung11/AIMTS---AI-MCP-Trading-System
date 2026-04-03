"""
VnStock MCP Server — Sprint 1 MVP
7 tools: fetch_price_history, fetch_company_info, fetch_financial_report,
         fetch_price_board, get_latest_fetch, get_cache_status, query_db
"""
import logging
import sys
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
    handlers=[logging.StreamHandler(sys.stdout)],
    encoding="utf-8",
)
logger = logging.getLogger(__name__)
settings = get_settings()

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:
    from fastmcp import FastMCP

mcp = FastMCP(
    name="vnstock-mcp",
    instructions=(
        "VnStock MCP Server cung cấp dữ liệu chứng khoán Việt Nam. "
        "Luôn gọi get_cache_status trước khi fetch để tránh gọi API trùng lặp. "
        "Mặc định dùng source=VCI."
    ),
)


# ─── Tool 01 ─────────────────────────────────────────────────────────────────

@mcp.tool()
def fetch_price_history(
    symbol: str,
    start: str,
    end: str,
    source: str = "VCI",
) -> dict:
    """
    Lấy giá lịch sử OHLCV và lưu vào PostgreSQL.

    Args:
        symbol: Mã chứng khoán, VD: 'VCB', 'ACB', 'VNM'
        start:  Ngày bắt đầu định dạng YYYY-MM-DD
        end:    Ngày kết thúc định dạng YYYY-MM-DD
        source: Nguồn dữ liệu — VCI (mặc định) hoặc KBS

    Returns:
        Số hàng đã lưu và giá đóng cửa mới nhất
    """
    df = _fetch_price(symbol, start, end, source)
    if df.empty:
        return {"symbol": symbol, "rows": 0, "message": "Không có dữ liệu"}
    rows = upsert_price_history(df, symbol, source)
    latest_close = float(df["close"].iloc[-1]) if "close" in df.columns else None
    return {
        "symbol": symbol.upper(),
        "rows_saved": rows,
        "date_from": str(df["time"].min())[:10] if "time" in df.columns else start,
        "date_to":   str(df["time"].max())[:10] if "time" in df.columns else end,
        "latest_close": latest_close,
        "source": source,
    }


# ─── Tool 02 ─────────────────────────────────────────────────────────────────

@mcp.tool()
def fetch_company_info(symbol: str, source: str = "VCI") -> dict:
    """
    Lấy thông tin tổng quan doanh nghiệp niêm yết.

    Args:
        symbol: Mã chứng khoán
        source: Nguồn dữ liệu (mặc định VCI)

    Returns:
        Thông tin công ty: tên, ngành ICB, vốn điều lệ, lịch sử
    """
    info = _fetch_company(symbol, source)
    return info if info else {"symbol": symbol, "message": "Không tìm thấy thông tin"}


# ─── Tool 03 ─────────────────────────────────────────────────────────────────

@mcp.tool()
def fetch_financial_report(
    symbol: str,
    report: str = "income",
    period: str = "year",
    source: str = "VCI",
) -> dict:
    """
    Lấy báo cáo tài chính doanh nghiệp.

    Args:
        symbol: Mã chứng khoán
        report: Loại báo cáo — 'income' | 'balance' | 'cashflow'
        period: Kỳ báo cáo — 'year' | 'quarter'
        source: Nguồn dữ liệu

    Returns:
        Dữ liệu báo cáo dạng list các kỳ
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


# ─── Tool 04 ─────────────────────────────────────────────────────────────────

@mcp.tool()
def fetch_price_board(symbols: list[str], source: str = "VCI") -> dict:
    """
    Lấy bảng giá realtime cho nhiều mã cùng lúc.

    Args:
        symbols: Danh sách mã, VD: ['VCB', 'ACB', 'TCB', 'BID']
        source:  Nguồn dữ liệu

    Returns:
        Bảng giá trần/sàn/TC, khớp lệnh, khối lượng, nước ngoài
    """
    df = _fetch_board(symbols, source)
    if df.empty:
        return {"symbols": symbols, "rows": 0}
    return {
        "symbols": [s.upper() for s in symbols],
        "rows": len(df),
        "data": df.to_dict(orient="records"),
    }


# ─── Tool 05 ─────────────────────────────────────────────────────────────────

@mcp.tool()
def get_latest_fetch(symbol: str) -> dict:
    """
    Xem thông tin lần fetch dữ liệu gần nhất của một mã.

    Args:
        symbol: Mã chứng khoán

    Returns:
        Thời điểm fetch, trạng thái, số hàng đã insert
    """
    return _get_latest(symbol)


# ─── Tool 06 ─────────────────────────────────────────────────────────────────

@mcp.tool()
def get_cache_status(symbol: str) -> dict:
    """
    Kiểm tra dữ liệu price_history hiện có trong DB cho một mã.
    Gọi tool này trước khi fetch để tránh gọi API không cần thiết.

    Args:
        symbol: Mã chứng khoán

    Returns:
        Số ngày dữ liệu, ngày đầu/cuối, is_fresh (có dữ liệu trong 2 ngày qua)
    """
    return _get_cache(symbol)


# ─── Tool 07 ─────────────────────────────────────────────────────────────────

@mcp.tool()
def query_db(sql: str) -> dict:
    """
    Chạy câu SQL SELECT trực tiếp trên PostgreSQL.
    Chỉ chấp nhận SELECT — các lệnh thay đổi dữ liệu bị từ chối.

    Args:
        sql: Câu truy vấn SELECT, VD:
             "SELECT symbol, close, time FROM price_history
              WHERE symbol='VCB' ORDER BY time DESC LIMIT 10"

    Returns:
        Kết quả dạng list các record
    """
    rows = _query_db(sql)
    return {"rows": len(rows), "data": rows}


# ─── Startup + Run ───────────────────────────────────────────────────────────

if __name__ == "__main__":
    import os
    import sys
    os.environ["PYTHONIOENCODING"] = "utf-8"
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    startup()
    mcp.run()
