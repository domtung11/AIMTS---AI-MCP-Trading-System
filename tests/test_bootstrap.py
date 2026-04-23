"""Tests for modules/onboarding.py and scripts/bootstrap.py.

All DB and API calls are mocked.
"""

import sys
import pytest
import pandas as pd
from pathlib import Path
from unittest.mock import MagicMock, patch


# scripts/ not on default sys.path -- make it importable for bootstrap script tests.
_SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))


# ---------------------------------------------------------------------------
# modules/onboarding.py — onboard_symbol
# ---------------------------------------------------------------------------

class TestOnboardSymbol:
    """Tests for modules/onboarding.py onboard_symbol (force + threshold)."""

    @patch("modules.analyst.compute_signals")
    @patch("modules.storage.upsert_price_history")
    @patch("modules.fetcher.fetch_price_history")
    @patch("modules.storage.get_cache_status")
    def test_skips_fetch_when_enough_rows(
        self, mock_cache, mock_fetch, mock_upsert, mock_sig, monkeypatch,
    ):
        """rows >= 500 AND force=False -> skip price fetch, still compute signals."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        mock_cache.return_value = {"rows": 1200, "has_data": True}
        mock_sig.return_value = {"summary": "RSI=50"}

        with patch("config.get_settings") as mock_cfg:
            mock_cfg.return_value = MagicMock(
                foreign_flow_enabled=False, volume_confirm_enabled=False,
            )
            from modules.onboarding import onboard_symbol
            result = onboard_symbol("VCB", force=False)

        mock_fetch.assert_not_called()
        mock_upsert.assert_not_called()
        assert result["skipped"] is True
        assert result["price_rows"] == 1200
        # Signals still recomputed
        mock_sig.assert_called_once()

    @patch("modules.analyst.compute_signals")
    @patch("modules.storage.upsert_price_history")
    @patch("modules.fetcher.fetch_price_history")
    @patch("modules.storage.get_cache_status")
    def test_force_refetches_even_when_enough(
        self, mock_cache, mock_fetch, mock_upsert, mock_sig, monkeypatch,
    ):
        """force=True overrides the threshold shortcut."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        mock_cache.return_value = {"rows": 1200, "has_data": True}
        mock_fetch.return_value = pd.DataFrame({"close": [100] * 500})
        mock_upsert.return_value = 500
        mock_sig.return_value = {"summary": "RSI=50"}

        with patch("config.get_settings") as mock_cfg:
            mock_cfg.return_value = MagicMock(
                foreign_flow_enabled=False, volume_confirm_enabled=False,
            )
            from modules.onboarding import onboard_symbol
            result = onboard_symbol("VCB", force=True)

        mock_fetch.assert_called_once()
        assert result["price_rows"] == 500
        assert result["skipped"] is False

    @patch("modules.predictor.predict_symbol")
    @patch("modules.timesfm_launcher.is_timesfm_running")
    @patch("modules.analyst.compute_signals")
    @patch("modules.storage.get_cache_status")
    def test_include_predictions_when_service_running(
        self, mock_cache, mock_sig, mock_running, mock_predict, monkeypatch,
    ):
        """include_predictions=True + TimesFM up -> predict_symbol called."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        mock_cache.return_value = {"rows": 1200}  # skip price fetch path
        mock_sig.return_value = {"summary": "RSI=50"}
        mock_running.return_value = True
        mock_predict.return_value = {"direction": "UP", "confidence": 0.72}

        with patch("config.get_settings") as mock_cfg:
            mock_cfg.return_value = MagicMock(
                foreign_flow_enabled=False, volume_confirm_enabled=False,
                timesfm_enabled=True,
            )
            from modules.onboarding import onboard_symbol
            result = onboard_symbol("VCB", include_predictions=True)

        mock_running.assert_called_once()
        mock_predict.assert_called_once_with("VCB")
        assert result["prediction"]["direction"] == "UP"

    @patch("modules.predictor.predict_symbol")
    @patch("modules.timesfm_launcher.is_timesfm_running")
    @patch("modules.analyst.compute_signals")
    @patch("modules.storage.get_cache_status")
    def test_include_predictions_skipped_when_service_down(
        self, mock_cache, mock_sig, mock_running, mock_predict, monkeypatch,
    ):
        """include_predictions=True + TimesFM down -> skip gracefully, no predict call."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        mock_cache.return_value = {"rows": 1200}
        mock_sig.return_value = {"summary": "RSI=50"}
        mock_running.return_value = False  # service down

        with patch("config.get_settings") as mock_cfg:
            mock_cfg.return_value = MagicMock(
                foreign_flow_enabled=False, volume_confirm_enabled=False,
                timesfm_enabled=True,
            )
            from modules.onboarding import onboard_symbol
            result = onboard_symbol("VCB", include_predictions=True)

        mock_running.assert_called_once()
        mock_predict.assert_not_called()
        assert result["prediction"]["status"] == "skipped_service_down"

    @patch("modules.predictor.predict_symbol")
    @patch("modules.timesfm_launcher.is_timesfm_running")
    @patch("modules.analyst.compute_signals")
    @patch("modules.storage.get_cache_status")
    def test_include_predictions_false_never_probes(
        self, mock_cache, mock_sig, mock_running, mock_predict, monkeypatch,
    ):
        """Default include_predictions=False -> no is_timesfm_running call at all."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        mock_cache.return_value = {"rows": 1200}
        mock_sig.return_value = {"summary": "RSI=50"}

        with patch("config.get_settings") as mock_cfg:
            mock_cfg.return_value = MagicMock(
                foreign_flow_enabled=False, volume_confirm_enabled=False,
                timesfm_enabled=True,
            )
            from modules.onboarding import onboard_symbol
            result = onboard_symbol("VCB")  # default include_predictions=False

        mock_running.assert_not_called()
        mock_predict.assert_not_called()
        assert "prediction" not in result

    @patch("modules.predictor.predict_symbol")
    @patch("modules.timesfm_launcher.is_timesfm_running")
    @patch("modules.analyst.compute_signals")
    @patch("modules.storage.get_cache_status")
    def test_include_predictions_respects_timesfm_disabled(
        self, mock_cache, mock_sig, mock_running, mock_predict, monkeypatch,
    ):
        """timesfm_enabled=False -> skip prediction even when include_predictions=True."""
        monkeypatch.setenv("VNSTOCK_API_KEY", "test")
        monkeypatch.setenv("POSTGRES_PASSWORD", "test")

        mock_cache.return_value = {"rows": 1200}
        mock_sig.return_value = {"summary": "RSI=50"}

        with patch("config.get_settings") as mock_cfg:
            mock_cfg.return_value = MagicMock(
                foreign_flow_enabled=False, volume_confirm_enabled=False,
                timesfm_enabled=False,
            )
            from modules.onboarding import onboard_symbol
            result = onboard_symbol("VCB", include_predictions=True)

        mock_running.assert_not_called()
        mock_predict.assert_not_called()
        assert "prediction" not in result


# ---------------------------------------------------------------------------
# scripts/bootstrap.py — main()
# ---------------------------------------------------------------------------


def _reload_bootstrap():
    """Import or reimport the bootstrap script (so patches apply to a clean module)."""
    # Evict cached module to force re-execution of top-level setup in each test
    sys.modules.pop("bootstrap", None)
    import bootstrap
    return bootstrap


@pytest.fixture(autouse=True)
def _env_vars(monkeypatch):
    monkeypatch.setenv("VNSTOCK_API_KEY", "test")
    monkeypatch.setenv("POSTGRES_PASSWORD", "test")


class TestBootstrapScript:
    """Tests for scripts/bootstrap.py main()."""

    def test_dry_run_no_side_effects(self):
        """--dry-run should not call onboard_symbol, predict_batch, or run_news_crawl."""
        with patch("modules.auth.startup") as mock_startup, \
             patch("modules.watchlist.get_symbols", return_value=["VCB", "FPT"]), \
             patch("modules.storage.get_cache_status", return_value={"rows": 0}), \
             patch("modules.onboarding.onboard_symbol") as mock_onb, \
             patch("modules.predictor.predict_batch") as mock_pred, \
             patch("modules.news.run_news_crawl") as mock_news:
            bootstrap = _reload_bootstrap()
            rc = bootstrap.main(["--dry-run"])

        assert rc == 0
        mock_startup.assert_not_called()   # dry-run skips auth too
        mock_onb.assert_not_called()
        mock_pred.assert_not_called()
        mock_news.assert_not_called()

    def test_skip_if_already_bootstrapped(self):
        """Symbols with >= threshold rows are skipped (no fetch)."""
        with patch("modules.auth.startup"), \
             patch("modules.watchlist.get_symbols", return_value=["VCB", "FPT"]), \
             patch(
                 "modules.storage.get_cache_status",
                 side_effect=[{"rows": 1200}, {"rows": 50}],
             ), \
             patch(
                 "modules.onboarding.onboard_symbol",
                 return_value={"symbol": "FPT", "price_rows": 750, "ff_rows": 0, "vol_rows": 0, "signals": "ok"},
             ) as mock_onb, \
             patch("modules.predictor.predict_batch", return_value={"status": "ok"}), \
             patch("modules.timesfm_launcher.ensure_timesfm_running", return_value=True), \
             patch("modules.news.run_news_crawl", return_value={"status": "ok", "articles_fetched": 0, "articles_matched": 0}):
            bootstrap = _reload_bootstrap()
            rc = bootstrap.main([])

        assert rc == 0
        assert mock_onb.call_count == 1  # Only FPT (rows=50 < 500)
        assert mock_onb.call_args[0][0] == "FPT"

    def test_force_reonboards_all(self):
        """--force overrides the threshold shortcut."""
        with patch("modules.auth.startup"), \
             patch("modules.watchlist.get_symbols", return_value=["VCB", "FPT"]), \
             patch("modules.storage.get_cache_status", return_value={"rows": 9999}), \
             patch(
                 "modules.onboarding.onboard_symbol",
                 return_value={"symbol": "X", "price_rows": 1100, "ff_rows": 0, "vol_rows": 0, "signals": "ok"},
             ) as mock_onb, \
             patch("modules.predictor.predict_batch", return_value={"status": "ok"}), \
             patch("modules.timesfm_launcher.ensure_timesfm_running", return_value=True), \
             patch("modules.news.run_news_crawl", return_value={"status": "ok", "articles_fetched": 0, "articles_matched": 0}):
            bootstrap = _reload_bootstrap()
            rc = bootstrap.main(["--force"])

        assert rc == 0
        assert mock_onb.call_count == 2

    def test_skip_predictions_and_news(self):
        """--skip-predictions and --skip-news prevent those steps from running."""
        with patch("modules.auth.startup"), \
             patch("modules.watchlist.get_symbols", return_value=["X"]), \
             patch("modules.storage.get_cache_status", return_value={"rows": 0}), \
             patch(
                 "modules.onboarding.onboard_symbol",
                 return_value={"symbol": "X", "price_rows": 1100, "ff_rows": 0, "vol_rows": 0, "signals": "ok"},
             ), \
             patch("modules.predictor.predict_batch") as mock_pred, \
             patch("modules.news.run_news_crawl") as mock_news:
            bootstrap = _reload_bootstrap()
            rc = bootstrap.main(["--skip-predictions", "--skip-news"])

        assert rc == 0
        mock_pred.assert_not_called()
        mock_news.assert_not_called()

    def test_timesfm_unreachable_does_not_abort(self):
        """ensure_timesfm_running()=False -> skip predictions, still run news + succeed."""
        with patch("modules.auth.startup"), \
             patch("modules.watchlist.get_symbols", return_value=["X"]), \
             patch("modules.storage.get_cache_status", return_value={"rows": 0}), \
             patch(
                 "modules.onboarding.onboard_symbol",
                 return_value={"symbol": "X", "price_rows": 1100, "ff_rows": 0, "vol_rows": 0, "signals": "ok"},
             ), \
             patch("modules.timesfm_launcher.ensure_timesfm_running", return_value=False), \
             patch("modules.predictor.predict_batch") as mock_pred, \
             patch("modules.news.run_news_crawl", return_value={"status": "ok", "articles_fetched": 0, "articles_matched": 0}):
            # Force timesfm_enabled=True so the code reaches ensure_timesfm_running
            with patch("config.get_settings") as mock_cfg:
                mock_cfg.return_value = MagicMock(timesfm_enabled=True)
                bootstrap = _reload_bootstrap()
                rc = bootstrap.main([])

        mock_pred.assert_not_called()
        assert rc == 0  # still success

    def test_news_crawl_exception_non_critical(self):
        """News crawl raising doesn't flip exit code."""
        with patch("modules.auth.startup"), \
             patch("modules.watchlist.get_symbols", return_value=["X"]), \
             patch("modules.storage.get_cache_status", return_value={"rows": 0}), \
             patch(
                 "modules.onboarding.onboard_symbol",
                 return_value={"symbol": "X", "price_rows": 1100, "ff_rows": 0, "vol_rows": 0, "signals": "ok"},
             ), \
             patch("modules.news.run_news_crawl", side_effect=Exception("sitemap down")):
            bootstrap = _reload_bootstrap()
            rc = bootstrap.main(["--skip-predictions"])

        assert rc == 0

    def test_symbols_flag_overrides_watchlist(self):
        """--symbols VIC bootstraps VIC even when not in watchlist.json."""
        with patch("modules.auth.startup"), \
             patch("modules.watchlist.get_symbols") as mock_wl, \
             patch("modules.storage.get_cache_status", return_value={"rows": 0}), \
             patch(
                 "modules.onboarding.onboard_symbol",
                 return_value={"symbol": "VIC", "price_rows": 1100, "ff_rows": 0, "vol_rows": 0, "signals": "ok"},
             ) as mock_onb:
            bootstrap = _reload_bootstrap()
            rc = bootstrap.main(["--symbols", "VIC", "--skip-predictions", "--skip-news"])

        assert rc == 0
        mock_wl.assert_not_called()
        assert mock_onb.call_count == 1
        assert mock_onb.call_args[0][0] == "VIC"

    def test_onboard_failure_sets_exit_code(self):
        """A symbol raising during onboarding -> exit code 1 but script completes."""
        with patch("modules.auth.startup"), \
             patch("modules.watchlist.get_symbols", return_value=["VCB"]), \
             patch("modules.storage.get_cache_status", return_value={"rows": 0}), \
             patch(
                 "modules.onboarding.onboard_symbol",
                 side_effect=Exception("API 500"),
             ):
            bootstrap = _reload_bootstrap()
            rc = bootstrap.main(["--skip-predictions", "--skip-news"])

        assert rc == 1

    def test_empty_watchlist_returns_0(self):
        """Empty watchlist -> log warning, return 0 (nothing to do is not an error)."""
        with patch("modules.auth.startup"), \
             patch("modules.watchlist.get_symbols", return_value=[]):
            bootstrap = _reload_bootstrap()
            rc = bootstrap.main(["--skip-predictions", "--skip-news"])

        assert rc == 0
