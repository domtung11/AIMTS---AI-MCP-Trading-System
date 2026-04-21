import logging
import pandas as pd
from config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()


def fetch_price_history(
    symbol: str,
    start: str,
    end: str,
    source: str | None = None,
) -> pd.DataFrame:
    """
    Lấy dữ liệu giá OHLCV lịch sử của một mã chứng khoán.

    Args:
        symbol: Mã CK, VD: 'VCB'
        start:  Ngày bắt đầu, định dạng 'YYYY-MM-DD'
        end:    Ngày kết thúc, định dạng 'YYYY-MM-DD'
        source: Nguồn dữ liệu — mặc định lấy từ config (VCI)

    Returns:
        DataFrame với cột: time, open, high, low, close, volume
    """
    src = source or settings.default_source
    try:
        from vnstock_data import Quote
        quote = Quote(symbol=symbol.upper(), source=src)
        df = quote.history(start=start, end=end, interval="1D")
        if df is None or df.empty:
            logger.warning(f"Không có dữ liệu giá cho {symbol} ({start} → {end})")
            return pd.DataFrame()
        df["symbol"] = symbol.upper()
        df["source"] = src
        logger.info(f"Lấy được {len(df)} nến giá cho {symbol}")
        return df
    except Exception as e:
        logger.error(f"fetch_price_history({symbol}) lỗi: {e}")
        raise


def fetch_company_info(
    symbol: str,
    source: str | None = None,
) -> dict:
    """
    Lấy thông tin tổng quan doanh nghiệp.

    Returns:
        dict: symbol, company_name, industry, charter_capital, profile
    """
    src = source or settings.default_source
    try:
        from vnstock_data import Company
        company = Company(symbol=symbol.upper(), source=src)
        df = company.overview()
        if df is None or df.empty:
            return {}
        row = df.iloc[0].to_dict()
        logger.info(f"Lấy thông tin công ty {symbol} thành công")
        return row
    except Exception as e:
        logger.error(f"fetch_company_info({symbol}) lỗi: {e}")
        raise


def fetch_financial_report(
    symbol: str,
    report: str = "income",
    period: str = "year",
    source: str | None = None,
) -> pd.DataFrame:
    """
    Lấy báo cáo tài chính.

    Args:
        symbol: Mã CK
        report: 'income' | 'balance' | 'cashflow'
        period: 'year' | 'quarter'

    Returns:
        DataFrame các kỳ báo cáo
    """
    src = source or settings.default_source
    try:
        from vnstock_data import Finance
        fin = Finance(symbol=symbol.upper(), source=src)
        report_map = {
            "income":   fin.income_statement,
            "balance":  fin.balance_sheet,
            "cashflow": fin.cashflow,
        }
        if report not in report_map:
            raise ValueError(f"report phải là: {list(report_map.keys())}")
        df = report_map[report](period=period)
        logger.info(f"Lấy {report} report cho {symbol} ({period}): {len(df)} kỳ")
        return df if df is not None else pd.DataFrame()
    except Exception as e:
        logger.error(f"fetch_financial_report({symbol}, {report}) lỗi: {e}")
        raise


def fetch_foreign_trade(
    symbol: str,
    start: str,
    end: str,
    source: str | None = None,
) -> pd.DataFrame:
    """
    Fetch daily foreign trade data for a symbol.

    Uses Trading.foreign_trade() — VCI and CAFEF sources only.
    KBS does not support this endpoint.

    Returns:
        DataFrame with fr_* columns: buy/sell volume/value,
        net volume/value, room data, ownership percentages.
    """
    src = source or settings.default_source
    if src.upper() == "KBS":
        logger.warning("foreign_trade not supported on KBS source, returning empty")
        return pd.DataFrame()
    try:
        from vnstock_data import Trading
        trading = Trading(symbol=symbol.upper(), source=src)
        df = trading.foreign_trade(start=start, end=end)
        if df is None or df.empty:
            logger.warning("No foreign trade data for %s (%s to %s)", symbol, start, end)
            return pd.DataFrame()
        df["symbol"] = symbol.upper()
        df["source"] = src
        logger.info("Fetched %d foreign trade rows for %s", len(df), symbol)
        return df
    except AttributeError as e:
        # vnstock_data v3.0.1 bug: VCI explorer calls .columns.str.replace()
        # on empty DataFrame with integer RangeIndex when API returns no data.
        # Treat as "no data available" rather than a hard failure.
        logger.warning("fetch_foreign_trade(%s) empty-data bug (AttributeError): %s", symbol, e)
        return pd.DataFrame()
    except Exception as e:
        # Check for RetryError wrapping AttributeError (same root cause)
        if "AttributeError" in str(e):
            logger.warning("fetch_foreign_trade(%s) empty-data bug (RetryError): %s", symbol, e)
            return pd.DataFrame()
        logger.error("fetch_foreign_trade(%s) failed: %s", symbol, e)
        raise


def fetch_foreign_flow_realtime(
    symbols: list[str],
    source: str | None = None,
) -> pd.DataFrame:
    """
    Fetch realtime foreign flow snapshot via Trading.price_board().

    Scheduler runs EOD at 15:15 ICT (30min after session close at 14:45) and
    uses this function — price_board reflects the current/final market state
    and is stable post-close. Unlike foreign_trade() which is EOD-final and
    publishes several hours after close, price_board is always available
    during and immediately after trading.

    One API call -> all symbols in one go.

    Args:
        symbols: List of stock tickers
        source:  Data source (VCI only; KBS not supported)

    Returns:
        Flat DataFrame with columns: symbol, buy_volume, sell_volume,
        buy_value, sell_value, net_volume, net_value, current_room, total_room,
        accumulated_volume. Empty DataFrame on KBS source or empty API result.
    """
    from datetime import date as _date

    src = source or settings.default_source
    if src.upper() == "KBS":
        logger.warning("foreign flow realtime not supported on KBS source, returning empty")
        return pd.DataFrame()

    try:
        from vnstock_data import Trading
        trading = Trading(source=src)
        symbols_upper = [s.upper() for s in symbols]
        df_pb = trading.price_board(symbols_upper)

        if df_pb is None or df_pb.empty:
            logger.warning("price_board returned empty for %d symbols", len(symbols_upper))
            return pd.DataFrame()

        records: list[dict] = []
        skipped_pre_market = 0
        today = _date.today()
        for _, row in df_pb.iterrows():
            try:
                sym = row[("listing", "symbol")]
                buy_vol = float(row[("match", "foreign_buy_volume")] or 0)
                sell_vol = float(row[("match", "foreign_sell_volume")] or 0)
                buy_val = float(row[("match", "foreign_buy_value")] or 0)
                sell_val = float(row[("match", "foreign_sell_value")] or 0)
                current_room = float(row[("match", "current_room")] or 0)
                total_room = float(row[("match", "total_room")] or 0)
                acc_vol = float(row[("match", "accumulated_volume")] or 0)

                # Pre-market guard: if the symbol has traded zero shares today,
                # the session hasn't opened yet (called before 09:00 ICT) or
                # the stock is halted. Either way, price_board has no useful
                # data — skip instead of writing bogus zero rows.
                if acc_vol <= 0:
                    skipped_pre_market += 1
                    continue

                records.append({
                    "symbol": str(sym).upper(),
                    "trading_date": today,
                    "buy_volume": int(buy_vol),
                    "sell_volume": int(sell_vol),
                    "buy_value": buy_val,
                    "sell_value": sell_val,
                    "net_volume": int(buy_vol - sell_vol),
                    "net_value": buy_val - sell_val,
                    "current_room": int(current_room),
                    "total_room": int(total_room),
                    "accumulated_volume": int(acc_vol),
                    "source": src,
                })
            except (KeyError, TypeError, ValueError) as row_exc:
                logger.warning("price_board row parse skipped (%s): %s", row_exc, row)

        if skipped_pre_market:
            logger.warning(
                "price_board returned %d pre-market/halted rows (accumulated_volume=0), skipped",
                skipped_pre_market,
            )

        logger.info(
            "Fetched realtime foreign flow for %d/%d symbols via price_board",
            len(records), len(symbols_upper),
        )
        return pd.DataFrame(records)

    except Exception as exc:
        logger.error("fetch_foreign_flow_realtime(%d symbols) failed: %s", len(symbols), exc)
        raise


def fetch_price_board(
    symbols: list[str],
    source: str | None = None,
) -> pd.DataFrame:
    """
    Lấy bảng giá realtime cho nhiều mã cùng lúc.

    Returns:
        DataFrame: giá trần/sàn/TC, khớp lệnh, khối lượng, nước ngoài
    """
    src = source or settings.default_source
    try:
        from vnstock_data import Trading
        trading = Trading(source=src)
        symbols_upper = [s.upper() for s in symbols]
        df = trading.price_board(symbols_upper)
        logger.info(f"Bảng giá {len(symbols_upper)} mã lấy thành công")
        return df if df is not None else pd.DataFrame()
    except Exception as e:
        logger.error(f"fetch_price_board({symbols}) lỗi: {e}")
        raise
