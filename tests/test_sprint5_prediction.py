"""
Tests for Sprint 5a — TimesFM prediction integration.

Covers:
  - modules/predictor.py (HTTP client, DB storage, graceful degradation)
  - server.py MCP tools (predict_symbol, get_predictions)
  - config.py TimesFM fields
  - EOD job prediction extension

All external calls (httpx, DB) are mocked.
"""

import json
import pytest
from datetime import date, datetime, timezone
from unittest.mock import MagicMock, patch


# ---------------------------------------------------------------------------
# Sample data
# ---------------------------------------------------------------------------

SAMPLE_OHLCV = [
    {"date": date(2026, 1, 6) + __import__("datetime").timedelta(days=i),
     "open": 45.0 + i * 0.1, "high": 46.0 + i * 0.1,
     "low": 44.0 + i * 0.1, "close": 45.5 + i * 0.1, "volume": 1000000, "source": "VCI"}
    for i in range(120)
]

SAMPLE_PREDICT_RESPONSE = {
    "symbol": "VCB",
    "horizon": 5,
    "current_close": 50.0,
    "forecasts": [
        {"day": 1, "date": "2026-04-14", "predicted_close": 50.5, "q10": 49.0, "q50": 50.4, "q90": 52.0},
        {"day": 2, "date": "2026-04-15", "predicted_close": 51.0, "q10": 48.5, "q50": 50.8, "q90": 53.0},
        {"day": 3, "date": "2026-04-16", "predicted_close": 51.3, "q10": 48.0, "q50": 51.1, "q90": 54.0},
        {"day": 4, "date": "2026-04-17", "predicted_close": 51.5, "q10": 47.5, "q50": 51.3, "q90": 55.0},
        {"day": 5, "date": "2026-04-18", "predicted_close": 52.0, "q10": 47.0, "q50": 51.8, "q90": 56.0},
    ],
    "direction": "BULLISH",
    "confidence": 82.0,
    "pct_change_5d": 4.0,
    "model_version": "timesfm-2.5-200m",
    "inference_ms": 120,
}

SAMPLE_BATCH_RESPONSE = {
    "predictions": [SAMPLE_PREDICT_RESPONSE],
    "errors": [],
    "total": 1,
    "success": 1,
    "failed": 0,
    "duration_ms": 150,
}


# ---------------------------------------------------------------------------
# Config tests
# ---------------------------------------------------------------------------

class TestConfig:
    """TimesFM config field tests."""

    def test_timesfm_enabled_default(self, monkeypatch):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        from config import Settings
        s = Settings()
        assert s.timesfm_enabled is True

    def test_timesfm_service_url_default(self, monkeypatch):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        from config import Settings
        s = Settings()
        assert s.timesfm_service_url == "http://localhost:8100"

    def test_timesfm_forecast_horizon_default(self, monkeypatch):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        from config import Settings
        s = Settings()
        assert s.timesfm_forecast_horizon == 5

    def test_timesfm_request_timeout_default(self, monkeypatch):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        from config import Settings
        s = Settings()
        assert s.timesfm_request_timeout == 30

    def test_timesfm_enabled_override(self, monkeypatch):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        monkeypatch.setenv("TIMESFM_ENABLED", "false")
        from config import Settings
        s = Settings()
        assert s.timesfm_enabled is False

    def test_timesfm_service_url_override(self, monkeypatch):
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")
        monkeypatch.setenv("TIMESFM_SERVICE_URL", "http://gpu-server:9000")
        from config import Settings
        s = Settings()
        assert s.timesfm_service_url == "http://gpu-server:9000"


# ---------------------------------------------------------------------------
# predictor.py — check_service_health
# ---------------------------------------------------------------------------

class TestCheckServiceHealth:
    """Tests for predictor.check_service_health()."""

    def test_disabled(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.timesfm_enabled = False
        monkeypatch.setattr("modules.predictor.get_settings", lambda: mock_settings)
        from modules.predictor import check_service_health
        result = check_service_health()
        assert result["status"] == "disabled"

    def test_unreachable(self, monkeypatch):
        import httpx
        mock_settings = MagicMock()
        mock_settings.timesfm_enabled = True
        mock_settings.timesfm_service_url = "http://localhost:9999"
        monkeypatch.setattr("modules.predictor.get_settings", lambda: mock_settings)
        monkeypatch.setattr("modules.predictor.httpx.get", MagicMock(side_effect=httpx.ConnectError("refused")))
        from modules.predictor import check_service_health
        result = check_service_health()
        assert result["status"] == "unreachable"

    def test_healthy(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.timesfm_enabled = True
        mock_settings.timesfm_service_url = "http://localhost:8100"
        monkeypatch.setattr("modules.predictor.get_settings", lambda: mock_settings)
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"status": "ok", "model_ready": True}
        monkeypatch.setattr("modules.predictor.httpx.get", MagicMock(return_value=mock_resp))
        from modules.predictor import check_service_health
        result = check_service_health()
        assert result["status"] == "ok"
        assert result["model_ready"] is True


# ---------------------------------------------------------------------------
# predictor.py — predict_symbol
# ---------------------------------------------------------------------------

class TestPredictSymbol:
    """Tests for predictor.predict_symbol()."""

    def test_disabled(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.timesfm_enabled = False
        monkeypatch.setattr("modules.predictor.get_settings", lambda: mock_settings)
        from modules.predictor import predict_symbol
        result = predict_symbol("VCB")
        assert result["status"] == "disabled"

    def test_not_enough_data(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.timesfm_enabled = True
        mock_settings.timesfm_forecast_horizon = 5
        monkeypatch.setattr("modules.predictor.get_settings", lambda: mock_settings)
        monkeypatch.setattr("modules.predictor.fetch_ohlcv", lambda s, days: [{"close": 10}] * 5)
        from modules.predictor import predict_symbol
        result = predict_symbol("VCB")
        assert result["status"] == "error"
        assert "Not enough" in result["reason"]

    def test_success(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.timesfm_enabled = True
        mock_settings.timesfm_forecast_horizon = 5
        mock_settings.timesfm_service_url = "http://localhost:8100"
        mock_settings.timesfm_request_timeout = 30
        monkeypatch.setattr("modules.predictor.get_settings", lambda: mock_settings)
        monkeypatch.setattr("modules.predictor.fetch_ohlcv", lambda s, days: SAMPLE_OHLCV)
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = SAMPLE_PREDICT_RESPONSE.copy()
        monkeypatch.setattr("modules.predictor.httpx.post", MagicMock(return_value=mock_resp))
        monkeypatch.setattr("modules.predictor._store_predictions", lambda s, r: None)
        from modules.predictor import predict_symbol
        result = predict_symbol("VCB")
        assert result["status"] == "ok"
        assert result["direction"] == "BULLISH"
        assert len(result["forecasts"]) == 5

    def test_service_unreachable(self, monkeypatch):
        import httpx
        mock_settings = MagicMock()
        mock_settings.timesfm_enabled = True
        mock_settings.timesfm_forecast_horizon = 5
        mock_settings.timesfm_service_url = "http://localhost:8100"
        mock_settings.timesfm_request_timeout = 30
        monkeypatch.setattr("modules.predictor.get_settings", lambda: mock_settings)
        monkeypatch.setattr("modules.predictor.fetch_ohlcv", lambda s, days: SAMPLE_OHLCV)
        monkeypatch.setattr("modules.predictor.httpx.post", MagicMock(side_effect=httpx.ConnectError("refused")))
        from modules.predictor import predict_symbol
        result = predict_symbol("VCB")
        assert result["status"] == "unreachable"

    def test_timeout(self, monkeypatch):
        import httpx
        mock_settings = MagicMock()
        mock_settings.timesfm_enabled = True
        mock_settings.timesfm_forecast_horizon = 5
        mock_settings.timesfm_service_url = "http://localhost:8100"
        mock_settings.timesfm_request_timeout = 30
        monkeypatch.setattr("modules.predictor.get_settings", lambda: mock_settings)
        monkeypatch.setattr("modules.predictor.fetch_ohlcv", lambda s, days: SAMPLE_OHLCV)
        monkeypatch.setattr("modules.predictor.httpx.post", MagicMock(side_effect=httpx.TimeoutException("timeout")))
        from modules.predictor import predict_symbol
        result = predict_symbol("VCB")
        assert result["status"] == "error"
        assert "timeout" in result["reason"].lower()

    def test_http_error_response(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.timesfm_enabled = True
        mock_settings.timesfm_forecast_horizon = 5
        mock_settings.timesfm_service_url = "http://localhost:8100"
        mock_settings.timesfm_request_timeout = 30
        monkeypatch.setattr("modules.predictor.get_settings", lambda: mock_settings)
        monkeypatch.setattr("modules.predictor.fetch_ohlcv", lambda s, days: SAMPLE_OHLCV)
        mock_resp = MagicMock()
        mock_resp.status_code = 500
        mock_resp.json.return_value = {"detail": "Model OOM"}
        mock_resp.text = "Internal Server Error"
        monkeypatch.setattr("modules.predictor.httpx.post", MagicMock(return_value=mock_resp))
        from modules.predictor import predict_symbol
        result = predict_symbol("VCB")
        assert result["status"] == "error"


# ---------------------------------------------------------------------------
# predictor.py — predict_batch
# ---------------------------------------------------------------------------

class TestPredictBatch:
    """Tests for predictor.predict_batch()."""

    def test_disabled(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.timesfm_enabled = False
        monkeypatch.setattr("modules.predictor.get_settings", lambda: mock_settings)
        from modules.predictor import predict_batch
        result = predict_batch(["VCB", "FPT"])
        assert result["status"] == "disabled"

    def test_no_data_for_any_symbol(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.timesfm_enabled = True
        mock_settings.timesfm_forecast_horizon = 5
        monkeypatch.setattr("modules.predictor.get_settings", lambda: mock_settings)
        monkeypatch.setattr("modules.predictor.fetch_ohlcv", lambda s, days: [])
        from modules.predictor import predict_batch
        result = predict_batch(["VCB"])
        assert result["status"] == "skipped"

    def test_batch_success(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.timesfm_enabled = True
        mock_settings.timesfm_forecast_horizon = 5
        mock_settings.timesfm_service_url = "http://localhost:8100"
        mock_settings.timesfm_request_timeout = 30
        monkeypatch.setattr("modules.predictor.get_settings", lambda: mock_settings)
        monkeypatch.setattr("modules.predictor.fetch_ohlcv", lambda s, days: SAMPLE_OHLCV)
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = SAMPLE_BATCH_RESPONSE.copy()
        monkeypatch.setattr("modules.predictor.httpx.post", MagicMock(return_value=mock_resp))
        monkeypatch.setattr("modules.predictor._store_predictions", lambda s, r: None)
        from modules.predictor import predict_batch
        result = predict_batch(["VCB"])
        assert result["status"] == "ok"
        assert result["success"] == 1


# ---------------------------------------------------------------------------
# predictor.py — _store_predictions
# ---------------------------------------------------------------------------

class TestStorePredictions:
    """Tests for prediction DB storage."""

    def test_store_calls_db(self, monkeypatch):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        monkeypatch.setattr("modules.predictor.get_db_connection", lambda: mock_conn)
        from modules.predictor import _store_predictions
        _store_predictions("VCB", SAMPLE_PREDICT_RESPONSE)
        assert mock_cursor.execute.call_count == 5  # 5 forecast days

    def test_store_empty_forecasts(self, monkeypatch):
        from modules.predictor import _store_predictions
        # Should not raise, just return
        _store_predictions("VCB", {"forecasts": []})

    def test_store_db_error_logged(self, monkeypatch):
        monkeypatch.setattr(
            "modules.predictor.get_db_connection",
            MagicMock(side_effect=Exception("DB down")),
        )
        from modules.predictor import _store_predictions
        # Should not raise — errors are logged
        _store_predictions("VCB", SAMPLE_PREDICT_RESPONSE)


# ---------------------------------------------------------------------------
# predictor.py — get_latest_predictions
# ---------------------------------------------------------------------------

class TestGetLatestPredictions:
    """Tests for reading predictions from DB."""

    def test_returns_list(self, monkeypatch):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_cursor.fetchall.return_value = []
        monkeypatch.setattr("modules.predictor.get_db_connection", lambda: mock_conn)
        from modules.predictor import get_latest_predictions
        result = get_latest_predictions("VCB", days=7)
        assert result == []

    def test_db_error_returns_empty(self, monkeypatch):
        monkeypatch.setattr(
            "modules.predictor.get_db_connection",
            MagicMock(side_effect=Exception("DB down")),
        )
        from modules.predictor import get_latest_predictions
        result = get_latest_predictions("VCB")
        assert result == []


# ---------------------------------------------------------------------------
# MCP tool: predict_symbol
# ---------------------------------------------------------------------------

class TestMCPPredictSymbol:
    """Tests for the predict_symbol MCP tool in server.py."""

    def test_tool_returns_json(self, monkeypatch):
        monkeypatch.setattr(
            "server._predict_symbol",
            lambda symbol, horizon: SAMPLE_PREDICT_RESPONSE.copy(),
        )
        import server
        result_str = server.predict_symbol("VCB", horizon=5)
        result = json.loads(result_str)
        assert result["symbol"] == "VCB"
        assert result["direction"] == "BULLISH"

    def test_tool_disabled(self, monkeypatch):
        monkeypatch.setattr(
            "server._predict_symbol",
            lambda symbol, horizon: {"status": "disabled", "reason": "TIMESFM_ENABLED=false"},
        )
        import server
        result_str = server.predict_symbol("VCB")
        result = json.loads(result_str)
        assert result["status"] == "disabled"


# ---------------------------------------------------------------------------
# MCP tool: get_predictions
# ---------------------------------------------------------------------------

class TestMCPGetPredictions:
    """Tests for the get_predictions MCP tool in server.py."""

    def test_returns_json(self, monkeypatch):
        monkeypatch.setattr(
            "server.get_latest_predictions",
            lambda symbol, days: [
                {"symbol": "VCB", "direction": "BULLISH", "predicted_close": 50.5}
            ],
        )
        import server
        result_str = server.get_predictions("VCB", days=7)
        result = json.loads(result_str)
        assert result["symbol"] == "VCB"
        assert result["count"] == 1

    def test_empty_predictions(self, monkeypatch):
        monkeypatch.setattr("server.get_latest_predictions", lambda symbol, days: [])
        import server
        result_str = server.get_predictions("VCB")
        result = json.loads(result_str)
        assert result["count"] == 0


# ---------------------------------------------------------------------------
# analyze_symbol — prediction block inclusion
# ---------------------------------------------------------------------------

class TestAnalyzeSymbolPrediction:
    """Tests that analyze_symbol includes prediction data when available."""

    def test_includes_prediction_block(self, monkeypatch):
        monkeypatch.setattr("server.get_latest_price", lambda s: {
            "date": "2026-04-13", "close": 50.0, "open": 49.5, "high": 51.0, "low": 49.0, "volume": 1000000
        })
        monkeypatch.setattr("server.get_latest_signals", lambda s, days: [
            {"indicator": "RSI", "value": 55.0, "signal_label": "NEUTRAL", "signal_date": "2026-04-13"},
            {"indicator": "MACD", "value": 0.3, "signal_label": "BULLISH_CROSS", "signal_date": "2026-04-13"},
        ])
        monkeypatch.setattr("server.get_latest_predictions", lambda s, days: [
            {"direction": "BULLISH", "confidence": 72.5, "predicted_close": 52.0,
             "quantile_10": 48.0, "quantile_90": 55.0, "model_version": "timesfm-2.5-200m",
             "computed_at": "2026-04-13T15:05:00+00:00"},
        ])
        import server
        result_str = server.analyze_symbol("VCB")
        result = json.loads(result_str)
        assert result["prediction"] is not None
        assert result["prediction"]["direction"] == "BULLISH"
        assert "TimesFM" in result["summary"]

    def test_no_prediction_graceful(self, monkeypatch):
        monkeypatch.setattr("server.get_latest_price", lambda s: {
            "date": "2026-04-13", "close": 50.0, "open": 49.5, "high": 51.0, "low": 49.0, "volume": 1000000
        })
        monkeypatch.setattr("server.get_latest_signals", lambda s, days: [
            {"indicator": "RSI", "value": 55.0, "signal_label": "NEUTRAL", "signal_date": "2026-04-13"},
            {"indicator": "MACD", "value": 0.3, "signal_label": "NEUTRAL", "signal_date": "2026-04-13"},
        ])
        monkeypatch.setattr("server.get_latest_predictions", lambda s, days: [])
        import server
        result_str = server.analyze_symbol("VCB")
        result = json.loads(result_str)
        assert result["prediction"] is None
        assert "TimesFM" not in result["summary"]


# ---------------------------------------------------------------------------
# Migration SQL syntax check
# ---------------------------------------------------------------------------

class TestMigration:
    """Basic checks on 005_predictions.sql."""

    def test_migration_file_exists(self):
        from pathlib import Path
        sql_path = Path(__file__).parent.parent / "migrations" / "005_predictions.sql"
        assert sql_path.exists(), "005_predictions.sql not found"

    def test_migration_has_owner(self):
        from pathlib import Path
        sql_path = Path(__file__).parent.parent / "migrations" / "005_predictions.sql"
        content = sql_path.read_text(encoding="utf-8")
        assert "OWNER TO vnstock" in content

    def test_migration_has_unique_constraint(self):
        from pathlib import Path
        sql_path = Path(__file__).parent.parent / "migrations" / "005_predictions.sql"
        content = sql_path.read_text(encoding="utf-8")
        assert "UNIQUE" in content
        assert "prediction_date" in content
        assert "target_date" in content
