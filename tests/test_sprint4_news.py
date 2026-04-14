"""
test_sprint4_news.py — News module tests (Sprint 4a)

Tests: _match_symbol, get_news_for_symbol, search_news_articles,
       run_news_crawl, get_news MCP tool, search_news MCP tool,
       config defaults
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import json
import pytest
import pandas as pd
from unittest.mock import patch, MagicMock
from datetime import datetime, timezone


# ── _match_symbol ────────────────────────────────────────────────────────────

class TestMatchSymbol:

    def test_exact_ticker_match(self):
        from modules.news import _match_symbol
        result = _match_symbol("VCB tang manh hom nay", ["VCB", "FPT"])
        assert result == "VCB"

    def test_no_match_returns_none(self):
        from modules.news import _match_symbol
        result = _match_symbol("Thi truong bat dong san", ["VCB", "FPT"])
        assert result is None

    def test_case_insensitive_ticker(self):
        from modules.news import _match_symbol
        result = _match_symbol("fpt cong bo ket qua kinh doanh", ["VCB", "FPT"])
        assert result == "FPT"

    def test_word_boundary_avoids_false_positive(self):
        from modules.news import _match_symbol
        # "AVCB" should NOT match "VCB"
        result = _match_symbol("AVCB khong phai VCB", ["VCB"])
        # Should match because "VCB" appears as a separate word too
        assert result == "VCB"

    def test_word_boundary_no_match(self):
        from modules.news import _match_symbol
        # "TVCB" — VCB appears inside but not as word boundary
        result = _match_symbol("TVCB gia tang manh", ["VCB"])
        assert result is None

    def test_alias_match(self):
        from modules.news import _match_symbol
        result = _match_symbol("Vietcombank bao lai ky luc", ["VCB", "FPT"])
        assert result == "VCB"

    def test_first_match_wins(self):
        from modules.news import _match_symbol
        # Both VCB and FPT in title -- first in list wins
        result = _match_symbol("VCB va FPT dan dau thi truong", ["FPT", "VCB"])
        assert result == "FPT"

    def test_empty_symbols_list(self):
        from modules.news import _match_symbol
        result = _match_symbol("VCB tang manh", [])
        assert result is None

    def test_empty_title(self):
        from modules.news import _match_symbol
        result = _match_symbol("", ["VCB", "FPT"])
        assert result is None


# ── get_news_for_symbol ──────────────────────────────────────────────────────

class TestGetNewsForSymbol:

    def test_returns_list_of_dicts(self, monkeypatch):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = [
            {"id": 1, "symbol": "VCB", "title": "VCB rises", "source_site": "cafef",
             "url": "https://cafef.vn/1", "published_at": datetime(2026, 4, 8),
             "fetched_at": datetime(2026, 4, 8), "summary": "test",
             "category": "Finance", "author": "Author"},
        ]
        mock_conn.__enter__ = lambda s: mock_conn
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cursor
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        monkeypatch.setattr("modules.news.get_db_connection", lambda: mock_conn)

        from modules.news import get_news_for_symbol
        result = get_news_for_symbol("VCB", days=7)
        assert isinstance(result, list)
        assert len(result) == 1
        assert result[0]["symbol"] == "VCB"
        assert result[0]["title"] == "VCB rises"

    def test_empty_result(self, monkeypatch):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = []
        mock_conn.__enter__ = lambda s: mock_conn
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cursor
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        monkeypatch.setattr("modules.news.get_db_connection", lambda: mock_conn)

        from modules.news import get_news_for_symbol
        result = get_news_for_symbol("XYZ", days=7)
        assert result == []

    def test_db_error_returns_empty(self, monkeypatch):
        monkeypatch.setattr("modules.news.get_db_connection",
                            MagicMock(side_effect=Exception("DB down")))
        from modules.news import get_news_for_symbol
        result = get_news_for_symbol("VCB", days=7)
        assert result == []

    def test_symbol_uppercased(self, monkeypatch):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = []
        mock_conn.__enter__ = lambda s: mock_conn
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cursor
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        monkeypatch.setattr("modules.news.get_db_connection", lambda: mock_conn)

        from modules.news import get_news_for_symbol
        get_news_for_symbol("vcb", days=7)
        call_args = mock_cursor.execute.call_args[0]
        assert call_args[1][0] == "VCB"


# ── search_news_articles ────────────────────────────────────────────────────

class TestSearchNewsArticles:

    def test_returns_list(self, monkeypatch):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = [
            {"id": 1, "symbol": "VCB", "title": "VCB news", "source_site": "cafef",
             "url": "https://cafef.vn/1", "published_at": datetime(2026, 4, 8),
             "fetched_at": datetime(2026, 4, 8), "summary": "test",
             "category": "Finance", "author": "Author"},
        ]
        mock_conn.__enter__ = lambda s: mock_conn
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cursor
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        monkeypatch.setattr("modules.news.get_db_connection", lambda: mock_conn)

        from modules.news import search_news_articles
        result = search_news_articles("VCB", limit=10)
        assert isinstance(result, list)
        assert len(result) == 1

    def test_limit_capped_at_50(self, monkeypatch):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = []
        mock_conn.__enter__ = lambda s: mock_conn
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cursor
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        monkeypatch.setattr("modules.news.get_db_connection", lambda: mock_conn)

        from modules.news import search_news_articles
        search_news_articles("test", limit=100)
        call_args = mock_cursor.execute.call_args[0]
        # Third param is the capped limit
        assert call_args[1][2] == 50

    def test_ilike_pattern(self, monkeypatch):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = []
        mock_conn.__enter__ = lambda s: mock_conn
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cursor
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        monkeypatch.setattr("modules.news.get_db_connection", lambda: mock_conn)

        from modules.news import search_news_articles
        search_news_articles("ngan hang", limit=10)
        call_args = mock_cursor.execute.call_args[0]
        assert call_args[1][0] == "%ngan hang%"
        assert call_args[1][1] == "%ngan hang%"

    def test_db_error_returns_empty(self, monkeypatch):
        monkeypatch.setattr("modules.news.get_db_connection",
                            MagicMock(side_effect=Exception("DB down")))
        from modules.news import search_news_articles
        result = search_news_articles("test")
        assert result == []


# ── run_news_crawl ──────────────────────────────────────────────────────────

class TestRunNewsCrawl:

    def test_disabled_returns_early(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.news_fetch_enabled = False
        monkeypatch.setattr("modules.news.settings", mock_settings)

        from modules.news import run_news_crawl
        result = run_news_crawl()
        assert result["status"] == "disabled"
        assert result["articles_fetched"] == 0

    def test_success_with_mock_crawler(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.news_fetch_enabled = True
        mock_settings.news_max_articles_per_symbol = 5
        monkeypatch.setattr("modules.news.settings", mock_settings)
        monkeypatch.setattr("modules.news.get_symbols", lambda: ["VCB", "FPT"])

        # Mock _crawl_site to avoid real network calls
        def mock_crawl_site(site_name, limit, symbols):
            return {"articles_fetched": 3, "articles_matched": 1, "errors": []}

        monkeypatch.setattr("modules.news._crawl_site", mock_crawl_site)

        from modules.news import run_news_crawl
        result = run_news_crawl(sites=["cafef"])
        assert result["status"] == "success"
        assert result["articles_fetched"] == 3
        assert result["articles_matched"] == 1
        assert result["triggered_by"] == "manual"

    def test_partial_on_errors(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.news_fetch_enabled = True
        mock_settings.news_max_articles_per_symbol = 5
        monkeypatch.setattr("modules.news.settings", mock_settings)
        monkeypatch.setattr("modules.news.get_symbols", lambda: ["VCB"])

        call_count = {"n": 0}
        def mock_crawl_site(site_name, limit, symbols):
            call_count["n"] += 1
            if call_count["n"] == 1:
                return {"articles_fetched": 2, "articles_matched": 1, "errors": []}
            return {"articles_fetched": 0, "articles_matched": 0,
                    "errors": [f"{site_name}: timeout"]}

        monkeypatch.setattr("modules.news._crawl_site", mock_crawl_site)

        from modules.news import run_news_crawl
        result = run_news_crawl(sites=["cafef", "vietstock"])
        assert result["status"] == "partial"
        assert result["articles_fetched"] == 2

    def test_failed_when_all_error(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.news_fetch_enabled = True
        mock_settings.news_max_articles_per_symbol = 5
        monkeypatch.setattr("modules.news.settings", mock_settings)
        monkeypatch.setattr("modules.news.get_symbols", lambda: ["VCB"])

        def mock_crawl_site(site_name, limit, symbols):
            return {"articles_fetched": 0, "articles_matched": 0,
                    "errors": [f"{site_name}: fail"]}

        monkeypatch.setattr("modules.news._crawl_site", mock_crawl_site)

        from modules.news import run_news_crawl
        result = run_news_crawl(sites=["cafef"])
        assert result["status"] == "failed"

    def test_triggered_by_scheduler(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.news_fetch_enabled = True
        mock_settings.news_max_articles_per_symbol = 5
        monkeypatch.setattr("modules.news.settings", mock_settings)
        monkeypatch.setattr("modules.news.get_symbols", lambda: [])
        monkeypatch.setattr("modules.news._crawl_site",
                            lambda s, limit, symbols: {"articles_fetched": 0,
                                                       "articles_matched": 0, "errors": []})

        from modules.news import run_news_crawl
        result = run_news_crawl(triggered_by="scheduler", sites=["cafef"])
        assert result["triggered_by"] == "scheduler"


# ── _crawl_site internals ───────────────────────────────────────────────────

class TestCrawlSite:

    def test_no_metadata_returns_zero(self, monkeypatch):
        """Crawler.get_articles returns empty list → no articles fetched."""
        mock_crawler_class = MagicMock()
        mock_crawler_instance = MagicMock()
        mock_crawler_instance.get_articles.return_value = []
        mock_crawler_class.return_value = mock_crawler_instance

        import modules.news as news_mod
        with patch.dict("sys.modules", {"vnstock_news": MagicMock(Crawler=mock_crawler_class)}):
            result = news_mod._crawl_site("cafef", limit=5, symbols=["VCB"])
        assert result["articles_fetched"] == 0

    def test_crawl_exception_handled(self, monkeypatch):
        """Exception during metadata fetch is caught and reported."""
        import modules.news as news_mod
        with patch.dict("sys.modules", {"vnstock_news": MagicMock(
                Crawler=MagicMock(side_effect=Exception("network error")))}):
            result = news_mod._crawl_site("cafef", limit=5, symbols=["VCB"])
        assert "cafef" in result["errors"][0]

    def test_skips_existing_urls(self, monkeypatch):
        """URLs already in DB are skipped — no detail fetch for them."""
        mock_crawler_class = MagicMock()
        mock_crawler_instance = MagicMock()
        mock_crawler_instance.get_articles.return_value = [
            {"url": "https://cafef.vn/old.html", "lastmod": "2026-04-10"},
            {"url": "https://cafef.vn/new.html", "lastmod": "2026-04-13"},
        ]
        mock_crawler_instance.get_article_details.return_value = {
            "title": "New article", "publish_time": "2026-04-13",
            "content": "text", "author": "A", "category": "Finance",
        }
        mock_crawler_class.return_value = mock_crawler_instance

        # Mock DB: old URL already exists
        monkeypatch.setattr("modules.news._get_existing_urls",
                            lambda: {"https://cafef.vn/old.html"})

        mock_conn = MagicMock()
        mock_conn.__enter__ = lambda s: mock_conn
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cursor
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        monkeypatch.setattr("modules.news.get_db_connection", lambda: mock_conn)

        import modules.news as news_mod
        with patch.dict("sys.modules", {"vnstock_news": MagicMock(Crawler=mock_crawler_class)}):
            result = news_mod._crawl_site("cafef", limit=5, symbols=["VCB"])

        # Only the new URL should be fetched
        assert mock_crawler_instance.get_article_details.call_count == 1
        assert result["articles_fetched"] == 1

    def test_sorts_by_lastmod_descending(self, monkeypatch):
        """Metadata is sorted newest-first so head(limit) picks recent articles."""
        mock_crawler_class = MagicMock()
        mock_crawler_instance = MagicMock()
        mock_crawler_instance.get_articles.return_value = [
            {"url": "https://cafef.vn/old.html", "lastmod": "2026-01-01"},
            {"url": "https://cafef.vn/new.html", "lastmod": "2026-04-13"},
            {"url": "https://cafef.vn/mid.html", "lastmod": "2026-03-01"},
        ]
        mock_crawler_instance.get_article_details.return_value = {
            "title": "Article", "publish_time": "2026-04-13",
            "content": "text", "author": "A",
        }
        mock_crawler_class.return_value = mock_crawler_instance

        monkeypatch.setattr("modules.news._get_existing_urls", lambda: set())

        mock_conn = MagicMock()
        mock_conn.__enter__ = lambda s: mock_conn
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cursor
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        monkeypatch.setattr("modules.news.get_db_connection", lambda: mock_conn)

        import modules.news as news_mod
        # limit=2 → should pick the 2 newest (new + mid), drop old
        with patch.dict("sys.modules", {"vnstock_news": MagicMock(Crawler=mock_crawler_class)}):
            result = news_mod._crawl_site("cafef", limit=2, symbols=[])

        # 2 detail fetches (new + mid), not old
        assert mock_crawler_instance.get_article_details.call_count == 2
        fetched_urls = [call.args[0] for call in mock_crawler_instance.get_article_details.call_args_list]
        assert "https://cafef.vn/new.html" in fetched_urls
        assert "https://cafef.vn/mid.html" in fetched_urls
        assert "https://cafef.vn/old.html" not in fetched_urls

    def test_all_urls_in_db_returns_zero(self, monkeypatch):
        """When all metadata URLs exist in DB, no details are fetched."""
        mock_crawler_class = MagicMock()
        mock_crawler_instance = MagicMock()
        mock_crawler_instance.get_articles.return_value = [
            {"url": "https://cafef.vn/a.html", "lastmod": "2026-04-13"},
        ]
        mock_crawler_class.return_value = mock_crawler_instance

        monkeypatch.setattr("modules.news._get_existing_urls",
                            lambda: {"https://cafef.vn/a.html"})

        import modules.news as news_mod
        with patch.dict("sys.modules", {"vnstock_news": MagicMock(Crawler=mock_crawler_class)}):
            result = news_mod._crawl_site("cafef", limit=5, symbols=[])

        assert result["articles_fetched"] == 0
        mock_crawler_instance.get_article_details.assert_not_called()

    def test_rss_link_column_renamed(self, monkeypatch):
        """RSS metadata uses 'link' column — should be handled as 'url'."""
        mock_crawler_class = MagicMock()
        mock_crawler_instance = MagicMock()
        mock_crawler_instance.get_articles.return_value = [
            {"link": "https://vietstock.vn/1.html", "publish_time": "2026-04-13"},
        ]
        mock_crawler_instance.get_article_details.return_value = {
            "title": "RSS article", "publish_time": "2026-04-13",
            "content": "text",
        }
        mock_crawler_class.return_value = mock_crawler_instance

        monkeypatch.setattr("modules.news._get_existing_urls", lambda: set())

        mock_conn = MagicMock()
        mock_conn.__enter__ = lambda s: mock_conn
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cursor
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        monkeypatch.setattr("modules.news.get_db_connection", lambda: mock_conn)

        import modules.news as news_mod
        with patch.dict("sys.modules", {"vnstock_news": MagicMock(Crawler=mock_crawler_class)}):
            result = news_mod._crawl_site("vietstock", limit=5, symbols=[])

        assert result["articles_fetched"] == 1


# ── MCP tools ────────────────────────────────────────────────────────────────

class TestTriggerNewsCrawlTool:

    def test_returns_valid_json(self, monkeypatch):
        monkeypatch.setattr("server.run_news_crawl", lambda triggered_by: {
            "status": "success", "triggered_by": triggered_by,
            "articles_fetched": 5, "articles_matched": 2,
            "sites_crawled": ["cafef"], "duration_ms": 1234, "errors": None,
        })
        from server import trigger_news_crawl
        result = json.loads(trigger_news_crawl())
        assert result["status"] == "success"
        assert result["triggered_by"] == "manual"
        assert result["articles_fetched"] == 5

    def test_passes_manual_trigger(self, monkeypatch):
        captured = {}
        def mock_crawl(triggered_by):
            captured["triggered_by"] = triggered_by
            return {"status": "success"}
        monkeypatch.setattr("server.run_news_crawl", mock_crawl)
        from server import trigger_news_crawl
        trigger_news_crawl()
        assert captured["triggered_by"] == "manual"


class TestGetNewsTool:

    def test_returns_valid_json(self, monkeypatch):
        monkeypatch.setattr("server.get_news_for_symbol", lambda symbol, days: [
            {"id": 1, "title": "VCB up", "url": "https://test.com/1"}
        ])
        from server import get_news
        result = json.loads(get_news("VCB", days=7))
        assert result["symbol"] == "VCB"
        assert result["days"] == 7
        assert result["count"] == 1
        assert len(result["articles"]) == 1

    def test_empty_news(self, monkeypatch):
        monkeypatch.setattr("server.get_news_for_symbol", lambda symbol, days: [])
        from server import get_news
        result = json.loads(get_news("FPT"))
        assert result["count"] == 0
        assert result["articles"] == []


class TestSearchNewsTool:

    def test_returns_valid_json(self, monkeypatch):
        monkeypatch.setattr("server.search_news_articles", lambda query, limit: [
            {"id": 1, "title": "ngan hang test", "url": "https://test.com/1"}
        ])
        from server import search_news
        result = json.loads(search_news("ngan hang", limit=5))
        assert result["keywords"] == "ngan hang"
        assert result["count"] == 1

    def test_limit_passed_correctly(self, monkeypatch):
        captured = {}
        def mock_search(query, limit):
            captured["limit"] = limit
            return []
        monkeypatch.setattr("server.search_news_articles", mock_search)
        from server import search_news
        search_news("test", limit=100)
        # server.py caps at 50
        assert captured["limit"] == 50


# ── Config defaults ──────────────────────────────────────────────────────────

class TestNewsConfigDefaults:

    def setup_method(self):
        from config import get_settings
        get_settings.cache_clear()

    def teardown_method(self):
        from config import get_settings
        get_settings.cache_clear()

    def test_news_fetch_enabled_default(self):
        from config import get_settings
        assert get_settings().news_fetch_enabled is True

    def test_news_cache_ttl_minutes_default(self):
        from config import get_settings
        assert get_settings().news_cache_ttl_minutes == 120

    def test_news_max_articles_per_symbol_default(self):
        from config import get_settings
        assert get_settings().news_max_articles_per_symbol == 20

    def test_news_retention_days_default(self):
        from config import get_settings
        assert get_settings().news_retention_days == 30


# ── Retention cleanup ───────────────────────────────────────────────────────

class TestRetentionCleanup:

    def test_articles_deleted_in_result(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.news_fetch_enabled = True
        mock_settings.news_max_articles_per_symbol = 5
        mock_settings.news_retention_days = 30
        monkeypatch.setattr("modules.news.settings", mock_settings)
        monkeypatch.setattr("modules.news.get_symbols", lambda: ["VCB"])
        monkeypatch.setattr("modules.news._delete_old_articles", lambda days: 3)
        monkeypatch.setattr("modules.news._crawl_site",
                            lambda s, limit, symbols: {"articles_fetched": 1,
                                                       "articles_matched": 0, "errors": []})

        from modules.news import run_news_crawl
        result = run_news_crawl(sites=["cafef"])
        assert result["articles_deleted"] == 3

    def test_retention_days_passed_from_config(self, monkeypatch):
        captured = {}
        mock_settings = MagicMock()
        mock_settings.news_fetch_enabled = True
        mock_settings.news_max_articles_per_symbol = 5
        mock_settings.news_retention_days = 45
        monkeypatch.setattr("modules.news.settings", mock_settings)
        monkeypatch.setattr("modules.news.get_symbols", lambda: [])
        monkeypatch.setattr("modules.news._crawl_site",
                            lambda s, limit, symbols: {"articles_fetched": 0,
                                                       "articles_matched": 0, "errors": []})

        def mock_delete(days):
            captured["days"] = days
            return 0
        monkeypatch.setattr("modules.news._delete_old_articles", mock_delete)

        from modules.news import run_news_crawl
        run_news_crawl(sites=["cafef"])
        assert captured["days"] == 45

    def test_cleanup_failure_does_not_block_crawl(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.news_fetch_enabled = True
        mock_settings.news_max_articles_per_symbol = 5
        mock_settings.news_retention_days = 30
        monkeypatch.setattr("modules.news.settings", mock_settings)
        monkeypatch.setattr("modules.news.get_symbols", lambda: ["VCB"])
        monkeypatch.setattr("modules.news._delete_old_articles",
                            MagicMock(side_effect=Exception("DB down")))
        monkeypatch.setattr("modules.news._crawl_site",
                            lambda s, limit, symbols: {"articles_fetched": 2,
                                                       "articles_matched": 1, "errors": []})

        from modules.news import run_news_crawl
        result = run_news_crawl(sites=["cafef"])
        assert result["status"] == "success"
        assert result["articles_fetched"] == 2
        assert result["articles_deleted"] == 0

    def test_cleanup_not_called_when_disabled(self, monkeypatch):
        called = {"cleanup": False}
        mock_settings = MagicMock()
        mock_settings.news_fetch_enabled = False
        monkeypatch.setattr("modules.news.settings", mock_settings)

        def mock_delete(days):
            called["cleanup"] = True
            return 0
        monkeypatch.setattr("modules.news._delete_old_articles", mock_delete)

        from modules.news import run_news_crawl
        result = run_news_crawl()
        assert result["status"] == "disabled"
        assert called["cleanup"] is False
