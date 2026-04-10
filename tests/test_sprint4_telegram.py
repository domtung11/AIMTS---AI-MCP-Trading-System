"""
test_sprint4_telegram.py — Telegram alerter module tests (Sprint 4b)

Tests: _check_telegram_config, _truncate_message, send_message,
       send_telegram_alert, send_telegram MCP tool, config defaults
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import json
import pytest
from unittest.mock import MagicMock


# ── _check_telegram_config ─────────────────────────────────────────────────

class TestCheckTelegramConfig:

    def test_returns_none_when_fully_configured(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.telegram_enabled = True
        mock_settings.telegram_bot_token = "123:ABC"
        mock_settings.telegram_chat_id = "-100123"
        monkeypatch.setattr("modules.alerter.settings", mock_settings)
        from modules.alerter import _check_telegram_config
        assert _check_telegram_config() is None

    def test_returns_disabled_when_telegram_disabled(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.telegram_enabled = False
        mock_settings.telegram_bot_token = "123:ABC"
        mock_settings.telegram_chat_id = "-100123"
        monkeypatch.setattr("modules.alerter.settings", mock_settings)
        from modules.alerter import _check_telegram_config
        result = _check_telegram_config()
        assert result["status"] == "disabled"

    def test_returns_error_when_token_empty(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.telegram_enabled = True
        mock_settings.telegram_bot_token = ""
        mock_settings.telegram_chat_id = "-100123"
        monkeypatch.setattr("modules.alerter.settings", mock_settings)
        from modules.alerter import _check_telegram_config
        result = _check_telegram_config()
        assert result["status"] == "error"
        assert "BOT_TOKEN" in result["reason"]

    def test_returns_error_when_chat_id_empty(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.telegram_enabled = True
        mock_settings.telegram_bot_token = "123:ABC"
        mock_settings.telegram_chat_id = ""
        monkeypatch.setattr("modules.alerter.settings", mock_settings)
        from modules.alerter import _check_telegram_config
        result = _check_telegram_config()
        assert result["status"] == "error"
        assert "CHAT_ID" in result["reason"]

    def test_checks_enabled_before_token(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.telegram_enabled = False
        mock_settings.telegram_bot_token = ""
        mock_settings.telegram_chat_id = ""
        monkeypatch.setattr("modules.alerter.settings", mock_settings)
        from modules.alerter import _check_telegram_config
        result = _check_telegram_config()
        assert result["status"] == "disabled"


# ── _truncate_message ──────────────────────────────────────────────────────

class TestTruncateMessage:

    def test_short_message_unchanged(self):
        from modules.alerter import _truncate_message
        msg = "Hello world"
        assert _truncate_message(msg) == msg

    def test_exact_limit_unchanged(self):
        from modules.alerter import _truncate_message
        msg = "x" * 4096
        assert _truncate_message(msg) == msg

    def test_long_message_truncated(self):
        from modules.alerter import _truncate_message
        msg = "x" * 5000
        result = _truncate_message(msg)
        assert len(result) == 4096
        assert result.endswith("...")

    def test_custom_limit(self):
        from modules.alerter import _truncate_message
        result = _truncate_message("hello world", limit=8)
        assert result == "hello..."
        assert len(result) == 8


# ── send_message ───────────────────────────────────────────────────────────

class TestSendMessage:

    def _setup_config(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.telegram_enabled = True
        mock_settings.telegram_bot_token = "123:ABC"
        mock_settings.telegram_chat_id = "-100123"
        monkeypatch.setattr("modules.alerter.settings", mock_settings)

    def test_success_returns_message_id(self, monkeypatch):
        self._setup_config(monkeypatch)
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"ok": True, "result": {"message_id": 42}}
        monkeypatch.setattr("modules.alerter.httpx.post", MagicMock(return_value=mock_resp))
        from modules.alerter import send_message
        result = send_message("Hello")
        assert result["status"] == "sent"
        assert result["message_id"] == 42

    def test_api_error_returns_error_dict(self, monkeypatch):
        self._setup_config(monkeypatch)
        mock_resp = MagicMock()
        mock_resp.status_code = 400
        mock_resp.json.return_value = {"ok": False, "description": "Bad Request"}
        monkeypatch.setattr("modules.alerter.httpx.post", MagicMock(return_value=mock_resp))
        from modules.alerter import send_message
        result = send_message("Hello")
        assert result["status"] == "error"
        assert "Bad Request" in result["reason"]

    def test_unauthorized_returns_error(self, monkeypatch):
        self._setup_config(monkeypatch)
        mock_resp = MagicMock()
        mock_resp.status_code = 401
        mock_resp.json.return_value = {"ok": False, "description": "Unauthorized"}
        monkeypatch.setattr("modules.alerter.httpx.post", MagicMock(return_value=mock_resp))
        from modules.alerter import send_message
        result = send_message("Hello")
        assert result["status"] == "error"
        assert result["http_status"] == 401

    def test_timeout_returns_error(self, monkeypatch):
        self._setup_config(monkeypatch)
        import httpx
        monkeypatch.setattr("modules.alerter.httpx.post", MagicMock(side_effect=httpx.TimeoutException("timeout")))
        from modules.alerter import send_message
        result = send_message("Hello")
        assert result["status"] == "error"
        assert "timeout" in result["reason"].lower()

    def test_network_error_returns_error(self, monkeypatch):
        self._setup_config(monkeypatch)
        monkeypatch.setattr("modules.alerter.httpx.post", MagicMock(side_effect=ConnectionError("no network")))
        from modules.alerter import send_message
        result = send_message("Hello")
        assert result["status"] == "error"

    def test_long_message_auto_truncated(self, monkeypatch):
        self._setup_config(monkeypatch)
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"ok": True, "result": {"message_id": 1}}
        mock_post = MagicMock(return_value=mock_resp)
        monkeypatch.setattr("modules.alerter.httpx.post", mock_post)
        from modules.alerter import send_message
        long_msg = "x" * 5000
        send_message(long_msg)
        called_payload = mock_post.call_args[1]["json"]
        assert len(called_payload["text"]) == 4096

    def test_config_not_set_returns_early(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.telegram_enabled = True
        mock_settings.telegram_bot_token = ""
        mock_settings.telegram_chat_id = ""
        monkeypatch.setattr("modules.alerter.settings", mock_settings)
        mock_post = MagicMock()
        monkeypatch.setattr("modules.alerter.httpx.post", mock_post)
        from modules.alerter import send_message
        result = send_message("Hello")
        assert result["status"] == "error"
        mock_post.assert_not_called()


# ── send_telegram_alert ────────────────────────────────────────────────────

class TestSendTelegramAlert:

    def _setup_all(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.telegram_enabled = True
        mock_settings.telegram_bot_token = "123:ABC"
        mock_settings.telegram_chat_id = "-100123"
        monkeypatch.setattr("modules.alerter.settings", mock_settings)

    def test_success(self, monkeypatch):
        self._setup_all(monkeypatch)
        monkeypatch.setattr("modules.alerter.send_message", lambda msg, **kw: {"status": "sent", "message_id": 1})
        from modules.alerter import send_telegram_alert
        result = send_telegram_alert("Hello")
        assert result["status"] == "sent"
        assert result["message_result"]["message_id"] == 1

    def test_error_propagated(self, monkeypatch):
        self._setup_all(monkeypatch)
        monkeypatch.setattr("modules.alerter.send_message", lambda msg, **kw: {"status": "error", "reason": "fail"})
        from modules.alerter import send_telegram_alert
        result = send_telegram_alert("Hello")
        assert result["status"] == "error"

    def test_disabled_returns_early(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.telegram_enabled = False
        mock_settings.telegram_bot_token = "123:ABC"
        mock_settings.telegram_chat_id = "-100123"
        monkeypatch.setattr("modules.alerter.settings", mock_settings)
        from modules.alerter import send_telegram_alert
        result = send_telegram_alert("Hello")
        assert result["status"] == "disabled"

    def test_token_missing_returns_error(self, monkeypatch):
        mock_settings = MagicMock()
        mock_settings.telegram_enabled = True
        mock_settings.telegram_bot_token = ""
        mock_settings.telegram_chat_id = "-100123"
        monkeypatch.setattr("modules.alerter.settings", mock_settings)
        from modules.alerter import send_telegram_alert
        result = send_telegram_alert("Hello")
        assert result["status"] == "error"
        assert "BOT_TOKEN" in result["reason"]


# ── send_telegram MCP tool ─────────────────────────────────────────────────

class TestSendTelegramTool:

    def test_returns_valid_json(self, monkeypatch):
        monkeypatch.setattr("server.send_telegram_alert", lambda message: {"status": "sent", "message_result": {"status": "sent", "message_id": 1}})
        from server import send_telegram
        result = json.loads(send_telegram("Hello"))
        assert result["status"] == "sent"

    def test_disabled_returns_json_error(self, monkeypatch):
        monkeypatch.setattr("server.send_telegram_alert", lambda message: {"status": "disabled", "reason": "Telegram disabled"})
        from server import send_telegram
        result = json.loads(send_telegram("Hello"))
        assert result["status"] == "disabled"

    def test_ensures_ascii_false(self, monkeypatch):
        monkeypatch.setattr("server.send_telegram_alert", lambda message: {"status": "sent", "text": "Tiếng Việt"})
        from server import send_telegram
        raw = send_telegram("Hello")
        assert "Tiếng Việt" in raw

    def test_message_passed_through(self, monkeypatch):
        captured = {}
        def mock_alert(message):
            captured["message"] = message
            return {"status": "sent", "message_result": {"status": "sent", "message_id": 1}}
        monkeypatch.setattr("server.send_telegram_alert", mock_alert)
        from server import send_telegram
        send_telegram("Test message content")
        assert captured["message"] == "Test message content"


# ── Config defaults ────────────────────────────────────────────────────────

class TestTelegramConfigDefaults:

    def setup_method(self):
        from config import get_settings
        get_settings.cache_clear()

    def teardown_method(self):
        from config import get_settings
        get_settings.cache_clear()

    def test_telegram_bot_token_is_string(self):
        from config import get_settings
        assert isinstance(get_settings().telegram_bot_token, str)

    def test_telegram_chat_id_is_string(self):
        from config import get_settings
        assert isinstance(get_settings().telegram_chat_id, str)

    def test_telegram_enabled_is_bool(self):
        from config import get_settings
        assert isinstance(get_settings().telegram_enabled, bool)

    def test_telegram_enabled_from_env(self, monkeypatch):
        monkeypatch.setenv("TELEGRAM_ENABLED", "false")
        from config import get_settings
        s = get_settings()
        assert s.telegram_enabled is False
