"""
test_sprint3.py — Technical indicator analyst tests

Tests: _compute_rsi, _compute_macd, _rsi_label, _macd_label,
       compute_signals (with DB mocked), get_latest_signals,
       get_signals tool, analyze_symbol tool
"""

import json
import pytest
import pandas as pd
import numpy as np
from unittest.mock import patch, MagicMock
from datetime import date


# ── Helpers ──────────────────────────────────────────────────────────────────

def _make_close(values: list[float]) -> pd.Series:
    return pd.Series(values, dtype=float)


def _rising_close(n=60, start=10.0, step=0.1) -> pd.Series:
    """Strongly trending up — RSI should be high (overbought)."""
    return _make_close([start + i * step for i in range(n)])


def _falling_close(n=60, start=20.0, step=0.15) -> pd.Series:
    """Strongly trending down — RSI should be low (oversold)."""
    return _make_close([start - i * step for i in range(n)])


def _flat_close(n=60, value=15.0) -> pd.Series:
    return _make_close([value] * n)


# ── _compute_rsi ─────────────────────────────────────────────────────────────

class TestComputeRsi:
    def test_rsi_range_0_to_100(self):
        from modules.analyst import _compute_rsi
        close = _rising_close(60)
        rsi = _compute_rsi(close)
        valid = rsi.dropna()
        assert (valid >= 0).all(), "RSI must be >= 0"
        assert (valid <= 100).all(), "RSI must be <= 100"

    def test_rsi_rising_series_overbought(self):
        from modules.analyst import _compute_rsi
        close = _rising_close(60)
        rsi = _compute_rsi(close)
        assert rsi.iloc[-1] > 70, f"Rising series should be overbought, got {rsi.iloc[-1]:.1f}"

    def test_rsi_falling_series_oversold(self):
        from modules.analyst import _compute_rsi
        close = _falling_close(60)
        rsi = _compute_rsi(close)
        assert rsi.iloc[-1] < 30, f"Falling series should be oversold, got {rsi.iloc[-1]:.1f}"

    def test_rsi_flat_series_neutral(self):
        from modules.analyst import _compute_rsi
        # Flat price has zero delta — RSI is undefined (NaN), no crash
        close = _flat_close(60)
        rsi = _compute_rsi(close)
        # Should not raise, last value is either NaN or ~50
        assert isinstance(rsi, pd.Series)

    def test_rsi_length_matches_input(self):
        from modules.analyst import _compute_rsi
        close = _rising_close(50)
        rsi = _compute_rsi(close)
        assert len(rsi) == len(close)

    def test_rsi_first_period_rows_nan(self):
        from modules.analyst import _compute_rsi
        close = _rising_close(30)
        rsi = _compute_rsi(close, period=14)
        # First 14 values should be NaN (min_periods=14)
        assert rsi.iloc[:14].isna().all()


# ── _compute_macd ─────────────────────────────────────────────────────────────

class TestComputeMacd:
    def test_returns_three_series(self):
        from modules.analyst import _compute_macd
        close = _rising_close(60)
        macd_line, signal_line, hist = _compute_macd(close)
        assert isinstance(macd_line, pd.Series)
        assert isinstance(signal_line, pd.Series)
        assert isinstance(hist, pd.Series)
        assert len(macd_line) == len(close)

    def test_histogram_equals_macd_minus_signal(self):
        from modules.analyst import _compute_macd
        close = _rising_close(60)
        macd_line, signal_line, hist = _compute_macd(close)
        expected_hist = macd_line - signal_line
        pd.testing.assert_series_equal(hist, expected_hist)

    def test_rising_price_positive_macd(self):
        from modules.analyst import _compute_macd
        close = _rising_close(60)
        macd_line, _, _ = _compute_macd(close)
        assert macd_line.iloc[-1] > 0, "Rising price should produce positive MACD"


# ── _rsi_label ────────────────────────────────────────────────────────────────

class TestRsiLabel:
    def test_overbought(self):
        from modules.analyst import _rsi_label
        assert _rsi_label(71.0) == "OVERBOUGHT"
        assert _rsi_label(90.0) == "OVERBOUGHT"
        assert _rsi_label(70.1) == "OVERBOUGHT"

    def test_oversold(self):
        from modules.analyst import _rsi_label
        assert _rsi_label(29.9) == "OVERSOLD"
        assert _rsi_label(10.0) == "OVERSOLD"

    def test_neutral_boundaries(self):
        from modules.analyst import _rsi_label
        assert _rsi_label(70.0) == "NEUTRAL"   # exactly 70 is NOT overbought
        assert _rsi_label(30.0) == "NEUTRAL"   # exactly 30 is NOT oversold
        assert _rsi_label(50.0) == "NEUTRAL"


# ── _macd_label ───────────────────────────────────────────────────────────────

class TestMacdLabel:
    def test_bullish_cross(self):
        from modules.analyst import _macd_label
        macd_line = pd.Series([1.0, 2.9, 3.1])
        signal_line = pd.Series([3.0, 3.0, 3.0])
        # prev_diff = 2.9-3.0 = -0.1, curr_diff = 3.1-3.0 = 0.1 => BULLISH
        assert _macd_label(macd_line, signal_line) == "BULLISH_CROSS"

    def test_bearish_cross(self):
        from modules.analyst import _macd_label
        macd_line = pd.Series([4.0, 3.1, 2.9])
        signal_line = pd.Series([3.0, 3.0, 3.0])
        # prev_diff = 3.1-3.0 = 0.1, curr_diff = 2.9-3.0 = -0.1 => BEARISH
        assert _macd_label(macd_line, signal_line) == "BEARISH_CROSS"

    def test_neutral_no_cross(self):
        from modules.analyst import _macd_label
        macd_line = pd.Series([4.0, 5.0, 6.0])   # always above signal
        signal_line = pd.Series([3.0, 3.0, 3.0])
        # No cross — MACD above signal → BULLISH posture (not NEUTRAL/cross)
        assert _macd_label(macd_line, signal_line) == "BULLISH"

    def test_single_row_returns_neutral(self):
        from modules.analyst import _macd_label
        assert _macd_label(pd.Series([1.0]), pd.Series([2.0])) == "NEUTRAL"


# ── compute_signals (DB mocked) ───────────────────────────────────────────────

class TestComputeSignals:
    def _make_price_rows(self, n: int = 50, trending_up: bool = True):
        """Return list of dicts simulating DB rows from price_history."""
        rows = []
        for i in range(n):
            price = 10.0 + (i * 0.1 if trending_up else -i * 0.1)
            rows.append({"time": f"2025-01-{(i % 28) + 1:02d}", "close": price})
        return rows

    def test_returns_expected_keys(self, monkeypatch):
        from modules import analyst

        price_rows = self._make_price_rows(50, trending_up=True)
        df = pd.DataFrame(price_rows)
        df["time"] = pd.to_datetime(df["time"])
        df = df.sort_values("time").reset_index(drop=True)

        monkeypatch.setattr(analyst, "_get_cached_signals_from_db", lambda sym, target: None)
        monkeypatch.setattr(analyst, "_load_price_history", lambda sym, lookback=60: df)
        monkeypatch.setattr(analyst, "_upsert_signal", lambda *a, **kw: None)

        result = analyst.compute_signals("VCB")
        assert "rsi_value" in result
        assert "rsi_label" in result
        assert "macd_value" in result
        assert "macd_label" in result
        assert "summary" in result
        assert "rows_used" in result
        assert result["symbol"] == "VCB"

    def test_insufficient_data_returns_error(self, monkeypatch):
        from modules import analyst

        # Only 10 rows — below MIN_ROWS_REQUIRED (40)
        df = pd.DataFrame({"time": pd.date_range("2025-01-01", periods=10), "close": [10.0] * 10})
        monkeypatch.setattr(analyst, "_get_cached_signals_from_db", lambda sym, target: None)
        monkeypatch.setattr(analyst, "_load_price_history", lambda sym, lookback=60: df)

        result = analyst.compute_signals("VCB")
        assert "error" in result, "Should return error dict when not enough data"

    def test_no_data_returns_error(self, monkeypatch):
        from modules import analyst

        monkeypatch.setattr(analyst, "_get_cached_signals_from_db", lambda sym, target: None)
        monkeypatch.setattr(analyst, "_load_price_history", lambda sym, lookback=60: None)

        result = analyst.compute_signals("VCB")
        assert "error" in result

    def test_rsi_label_overbought_in_result(self, monkeypatch):
        from modules import analyst

        n = 60
        df = pd.DataFrame({
            "time": pd.date_range("2025-01-01", periods=n),
            "close": [10.0 + i * 0.2 for i in range(n)],
        })
        monkeypatch.setattr(analyst, "_get_cached_signals_from_db", lambda sym, target: None)
        monkeypatch.setattr(analyst, "_load_price_history", lambda sym, lookback=60: df)
        monkeypatch.setattr(analyst, "_upsert_signal", lambda *a, **kw: None)

        result = analyst.compute_signals("HPG")
        assert result["rsi_label"] == "OVERBOUGHT", (
            f"Expected OVERBOUGHT, got {result['rsi_label']} (RSI={result.get('rsi_value')})"
        )

    def test_rsi_label_oversold_in_result(self, monkeypatch):
        from modules import analyst

        n = 60
        df = pd.DataFrame({
            "time": pd.date_range("2025-01-01", periods=n),
            "close": [20.0 - i * 0.3 for i in range(n)],
        })
        monkeypatch.setattr(analyst, "_get_cached_signals_from_db", lambda sym, target: None)
        monkeypatch.setattr(analyst, "_load_price_history", lambda sym, lookback=60: df)
        monkeypatch.setattr(analyst, "_upsert_signal", lambda *a, **kw: None)

        result = analyst.compute_signals("HPG")
        assert result["rsi_label"] == "OVERSOLD", (
            f"Expected OVERSOLD, got {result['rsi_label']} (RSI={result.get('rsi_value')})"
        )


# ── get_signals MCP tool ──────────────────────────────────────────────────────

class TestGetSignalsTool:
    def test_returns_json_with_signals_key(self, monkeypatch):
        import server

        fake_rows = [
            {
                "symbol": "VCB",
                "signal_date": date(2025, 4, 1),
                "indicator": "RSI",
                "value": 65.3,
                "signal_label": "NEUTRAL",
                "computed_at": "2025-04-01T08:00:00+00:00",
            }
        ]
        monkeypatch.setattr(server, "get_latest_signals", lambda sym, days=30: fake_rows)

        result = json.loads(server.get_signals("VCB", days=30))
        assert result["symbol"] == "VCB"
        assert result["count"] == 1
        assert result["signals"][0]["indicator"] == "RSI"

    def test_empty_signals_returns_empty_list(self, monkeypatch):
        import server

        monkeypatch.setattr(server, "get_latest_signals", lambda sym, days=30: [])

        result = json.loads(server.get_signals("VNM"))
        assert result["count"] == 0
        assert result["signals"] == []


# ── analyze_symbol MCP tool ───────────────────────────────────────────────────

class TestAnalyzeSymbolTool:
    def _fake_price(self):
        return {
            "symbol": "VCB", "date": date(2025, 4, 1),
            "open": 85.0, "high": 86.5, "low": 84.0,
            "close": 86.0, "volume": 1500000,
        }

    def _fake_signals(self):
        return [
            {"indicator": "RSI", "value": 65.3, "signal_label": "NEUTRAL",
             "signal_date": date(2025, 4, 1)},
            {"indicator": "MACD", "value": 0.12, "signal_label": "BULLISH_CROSS",
             "signal_date": date(2025, 4, 1)},
        ]

    def test_returns_price_and_signals(self, monkeypatch):
        import server

        monkeypatch.setattr(server, "get_latest_price", lambda sym: self._fake_price())
        monkeypatch.setattr(server, "get_latest_signals", lambda sym, days=7: self._fake_signals())

        result = json.loads(server.analyze_symbol("VCB"))
        assert result["symbol"] == "VCB"
        assert result["price"]["close"] == 86.0
        assert result["rsi"]["label"] == "NEUTRAL"
        assert result["macd"]["label"] == "BULLISH_CROSS"
        assert "summary" in result

    def test_falls_back_to_compute_when_no_db_signals(self, monkeypatch):
        import server

        monkeypatch.setattr(server, "get_latest_price", lambda sym: self._fake_price())
        monkeypatch.setattr(server, "get_latest_signals", lambda sym, days=7: [])
        monkeypatch.setattr(
            server, "compute_signals",
            lambda sym, **kwargs: {
                "rsi_value": 55.0, "rsi_label": "NEUTRAL",
                "macd_value": 0.05, "macd_label": "NEUTRAL",
                "signal_date": "2025-04-01",
            }
        )

        result = json.loads(server.analyze_symbol("VCB"))
        assert result["rsi"]["label"] == "NEUTRAL"
        assert result["macd"]["label"] == "NEUTRAL"

    def test_no_price_data_does_not_crash(self, monkeypatch):
        import server

        monkeypatch.setattr(server, "get_latest_price", lambda sym: {})
        monkeypatch.setattr(server, "get_latest_signals", lambda sym, days=7: [])
        monkeypatch.setattr(server, "compute_signals", lambda sym, **kwargs: {"error": "no data"})

        result = json.loads(server.analyze_symbol("UNKNOWN"))
        assert "symbol" in result
