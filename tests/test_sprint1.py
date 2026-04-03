"""
Tests Sprint 1 MVP — target: >80% coverage
Mock toàn bộ external deps (vnstock_data, psycopg2)
"""
import sys
import types
import pytest
import pandas as pd
from unittest.mock import patch, MagicMock


# ─── Helpers ────────────────────────────────────────────────────────────────

def make_ohlcv(n: int = 5) -> pd.DataFrame:
    return pd.DataFrame({
        "time":   pd.date_range("2025-01-01", periods=n, freq="D"),
        "open":   [80.0] * n,
        "high":   [82.0] * n,
        "low":    [79.0] * n,
        "close":  [81.0] * n,
        "volume": [1_000_000] * n,
    })


def stub_vnstock_data(**classes):
    vd = types.ModuleType("vnstock_data")
    for name, cls in classes.items():
        setattr(vd, name, cls)
    sys.modules["vnstock_data"] = vd
    return vd


def stub_psycopg2(fetchone_val=None, fetchall_val=None):
    mock_cur = MagicMock()
    mock_cur.fetchone.return_value = fetchone_val
    mock_cur.fetchall.return_value = fetchall_val or []
    mock_conn = MagicMock()
    mock_conn.__enter__ = MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = MagicMock(return_value=False)
    mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cur)
    mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
    return mock_conn, mock_cur


# ─── Fetcher tests ──────────────────────────────────────────────────────────

class TestFetcher:
    def test_fetch_price_history_ok(self):
        MockQuote = MagicMock()
        MockQuote.return_value.history.return_value = make_ohlcv(10)
        stub_vnstock_data(Quote=MockQuote)
        from modules.fetcher import fetch_price_history
        df = fetch_price_history("VCB", "2025-01-01", "2025-01-10")
        assert not df.empty
        assert "close" in df.columns
        assert len(df) == 10
        MockQuote.assert_called_once_with(symbol="VCB", source="VCI")

    def test_fetch_price_history_empty(self):
        MockQuote = MagicMock()
        MockQuote.return_value.history.return_value = pd.DataFrame()
        stub_vnstock_data(Quote=MockQuote)
        from modules.fetcher import fetch_price_history
        df = fetch_price_history("NONE", "2025-01-01", "2025-01-10")
        assert df.empty

    def test_fetch_price_history_custom_source(self):
        MockQuote = MagicMock()
        MockQuote.return_value.history.return_value = make_ohlcv(3)
        stub_vnstock_data(Quote=MockQuote)
        from modules.fetcher import fetch_price_history
        fetch_price_history("ACB", "2025-01-01", "2025-01-03", source="KBS")
        MockQuote.assert_called_once_with(symbol="ACB", source="KBS")

    def test_fetch_company_info_ok(self):
        MockCompany = MagicMock()
        MockCompany.return_value.overview.return_value = pd.DataFrame([{
            "symbol": "VCB", "company_name": "Vietcombank",
        }])
        stub_vnstock_data(Company=MockCompany)
        from modules.fetcher import fetch_company_info
        info = fetch_company_info("VCB")
        assert info["symbol"] == "VCB"
        assert "company_name" in info

    def test_fetch_company_info_empty(self):
        MockCompany = MagicMock()
        MockCompany.return_value.overview.return_value = pd.DataFrame()
        stub_vnstock_data(Company=MockCompany)
        from modules.fetcher import fetch_company_info
        info = fetch_company_info("NONE")
        assert info == {}

    def test_fetch_financial_report_income(self):
        MockFinance = MagicMock()
        MockFinance.return_value.income_statement.return_value = pd.DataFrame([
            {"year": 2024, "revenue": 1e12}
        ])
        stub_vnstock_data(Finance=MockFinance)
        from modules.fetcher import fetch_financial_report
        df = fetch_financial_report("VCI", report="income", period="year")
        assert not df.empty
        assert "revenue" in df.columns

    def test_fetch_financial_report_balance(self):
        MockFinance = MagicMock()
        MockFinance.return_value.balance_sheet.return_value = pd.DataFrame([
            {"year": 2024, "total_assets": 5e12}
        ])
        stub_vnstock_data(Finance=MockFinance)
        from modules.fetcher import fetch_financial_report
        df = fetch_financial_report("VCI", report="balance")
        assert not df.empty

    def test_fetch_financial_report_invalid_type(self):
        stub_vnstock_data(Finance=MagicMock())
        from modules.fetcher import fetch_financial_report
        with pytest.raises(ValueError, match="report phải là"):
            fetch_financial_report("VCI", report="invalid")

    def test_fetch_price_board_ok(self):
        MockTrading = MagicMock()
        MockTrading.return_value.price_board.return_value = pd.DataFrame([
            {"symbol": "VCB", "close": 85000},
            {"symbol": "ACB", "close": 23000},
        ])
        stub_vnstock_data(Trading=MockTrading)
        from modules.fetcher import fetch_price_board
        df = fetch_price_board(["VCB", "ACB"])
        assert len(df) == 2

    def test_fetch_price_board_uppercase(self):
        MockTrading = MagicMock()
        MockTrading.return_value.price_board.return_value = pd.DataFrame([{"symbol": "VCB"}])
        stub_vnstock_data(Trading=MockTrading)
        from modules.fetcher import fetch_price_board
        fetch_price_board(["vcb"])
        MockTrading.return_value.price_board.assert_called_once_with(["VCB"])


# ─── Storage tests ───────────────────────────────────────────────────────────

class TestStorage:
    def test_upsert_empty_df_returns_zero(self):
        with patch("modules.storage.get_db_connection") as mock_conn:
            from modules.storage import upsert_price_history
            rows = upsert_price_history(pd.DataFrame(), "VCB")
            assert rows == 0
            mock_conn.assert_not_called()

    def test_upsert_none_df_returns_zero(self):
        with patch("modules.storage.get_db_connection") as mock_conn:
            from modules.storage import upsert_price_history
            rows = upsert_price_history(None, "VCB")
            assert rows == 0
            mock_conn.assert_not_called()

    def test_upsert_price_history_calls_db(self):
        mock_conn, mock_cur = stub_psycopg2()
        with patch("modules.storage.get_db_connection", return_value=mock_conn):
            from modules.storage import upsert_price_history
            rows = upsert_price_history(make_ohlcv(3), "VCB")
            assert rows == 3
            assert mock_cur.execute.call_count >= 3

    def test_get_latest_fetch_found(self):
        mock_conn, mock_cur = stub_psycopg2(
            fetchone_val={"symbol": "VCB", "status": "success", "rows_inserted": 10}
        )
        with patch("modules.storage.get_db_connection", return_value=mock_conn):
            from modules.storage import get_latest_fetch
            result = get_latest_fetch("VCB")
            assert result["status"] == "success"
            assert result["rows_inserted"] == 10

    def test_get_latest_fetch_never(self):
        mock_conn, mock_cur = stub_psycopg2(fetchone_val=None)
        with patch("modules.storage.get_db_connection", return_value=mock_conn):
            from modules.storage import get_latest_fetch
            result = get_latest_fetch("NEW")
            assert result["status"] == "never_fetched"

    def test_get_cache_status_has_data(self):
        mock_conn, mock_cur = stub_psycopg2(fetchone_val={
            "symbol": "VCB", "rows": 250,
            "date_from": "2024-01-01", "date_to": "2025-01-01",
            "is_fresh": True,
        })
        with patch("modules.storage.get_db_connection", return_value=mock_conn):
            from modules.storage import get_cache_status
            result = get_cache_status("VCB")
            assert result["has_data"] is True
            assert result["rows"] == 250

    def test_get_cache_status_no_data(self):
        mock_conn, mock_cur = stub_psycopg2(fetchone_val=None)
        with patch("modules.storage.get_db_connection", return_value=mock_conn):
            from modules.storage import get_cache_status
            result = get_cache_status("NEW")
            assert result["has_data"] is False

    def test_query_db_rejects_non_select(self):
        from modules.storage import query_db
        with pytest.raises(ValueError, match="SELECT"):
            query_db("INSERT INTO price_history VALUES (1)")

    def test_query_db_rejects_drop(self):
        from modules.storage import query_db
        with pytest.raises(ValueError):
            query_db("SELECT * FROM t; DROP TABLE price_history")

    def test_query_db_rejects_update(self):
        from modules.storage import query_db
        with pytest.raises(ValueError):
            query_db("UPDATE price_history SET close=0")

    def test_query_db_select_ok(self):
        mock_conn, mock_cur = stub_psycopg2(
            fetchall_val=[{"symbol": "VCB", "close": 85000.0}]
        )
        with patch("modules.storage.get_db_connection", return_value=mock_conn):
            from modules.storage import query_db
            rows = query_db("SELECT symbol, close FROM price_history LIMIT 1")
            assert len(rows) == 1
            assert rows[0]["symbol"] == "VCB"

    def test_query_db_empty_result(self):
        mock_conn, mock_cur = stub_psycopg2(fetchall_val=[])
        with patch("modules.storage.get_db_connection", return_value=mock_conn):
            from modules.storage import query_db
            rows = query_db("SELECT * FROM price_history WHERE symbol='NONE'")
            assert rows == []

    def test_fetch_ohlcv_returns_list(self):
        """fetch_ohlcv returns a list of dicts with OHLCV fields."""
        fake_rows = [
            {"date": "2026-04-01", "open": 80.0, "high": 82.0,
             "low": 79.0, "close": 81.0, "volume": 1_000_000, "source": "VCI"},
            {"date": "2026-04-02", "open": 81.0, "high": 83.0,
             "low": 80.0, "close": 82.0, "volume": 1_200_000, "source": "VCI"},
        ]
        mock_conn, mock_cur = stub_psycopg2(fetchall_val=fake_rows)
        with patch("modules.storage.get_db_connection", return_value=mock_conn):
            from modules.storage import fetch_ohlcv
            result = fetch_ohlcv("VCB", days=30)
        assert isinstance(result, list)
        assert len(result) == 2
        assert result[0]["close"] == 81.0

    def test_fetch_ohlcv_empty_when_no_data(self):
        """fetch_ohlcv returns empty list when DB has no rows."""
        mock_conn, mock_cur = stub_psycopg2(fetchall_val=[])
        with patch("modules.storage.get_db_connection", return_value=mock_conn):
            from modules.storage import fetch_ohlcv
            result = fetch_ohlcv("UNKNOWN", days=30)
        assert result == []

    def test_fetch_ohlcv_uppercase_symbol(self):
        """fetch_ohlcv uppercases the symbol before querying."""
        mock_conn, mock_cur = stub_psycopg2(fetchall_val=[])
        with patch("modules.storage.get_db_connection", return_value=mock_conn):
            from modules.storage import fetch_ohlcv
            fetch_ohlcv("vcb", days=30)
        call_args = mock_cur.execute.call_args
        assert "VCB" in call_args[0][1]

    def test_fetch_ohlcv_returns_empty_on_db_error(self):
        """fetch_ohlcv returns empty list gracefully on DB exception."""
        with patch("modules.storage.get_db_connection", side_effect=Exception("DB down")):
            from modules.storage import fetch_ohlcv
            result = fetch_ohlcv("VCB", days=30)
        assert result == []


# ─── Auth tests ──────────────────────────────────────────────────────────────

class TestAuth:
    def test_register_vnstock_no_key(self):
        with patch("modules.auth.settings") as mock_settings:
            mock_settings.vnstock_api_key = ""
            from modules.auth import register_vnstock
            result = register_vnstock()
            assert result is False

    def test_register_vnstock_with_key(self):
        mock_register = MagicMock()
        vnstock_mod = types.ModuleType("vnstock")
        vnstock_mod.register_user = mock_register
        sys.modules["vnstock"] = vnstock_mod
        with patch("modules.auth.settings") as mock_settings:
            mock_settings.vnstock_api_key = "test-gold-key"
            from modules.auth import register_vnstock
            result = register_vnstock()
            assert result is True
            mock_register.assert_called_once_with(api_key="test-gold-key")

    def test_register_vnstock_exception(self):
        vnstock_mod = types.ModuleType("vnstock")
        vnstock_mod.register_user = MagicMock(side_effect=Exception("API error"))
        sys.modules["vnstock"] = vnstock_mod
        with patch("modules.auth.settings") as mock_settings:
            mock_settings.vnstock_api_key = "bad-key"
            from modules.auth import register_vnstock
            result = register_vnstock()
            assert result is False

    def test_get_db_connection_called_with_settings(self):
        with patch("modules.auth.psycopg2.connect") as mock_connect:
            with patch("modules.auth.settings") as mock_settings:
                mock_settings.postgres_host = "localhost"
                mock_settings.postgres_port = 5432
                mock_settings.postgres_db = "testdb"
                mock_settings.postgres_user = "user"
                mock_settings.postgres_password = "pass"
                from modules.auth import get_db_connection
                get_db_connection()
                mock_connect.assert_called_once()
