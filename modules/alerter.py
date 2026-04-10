"""Telegram alerter module — sends text messages via Telegram Bot API."""

import logging

import httpx

from config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

TELEGRAM_API_BASE = "https://api.telegram.org/bot{token}"
TELEGRAM_MESSAGE_LIMIT = 4096
HTTPX_TIMEOUT = 30


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _check_telegram_config() -> dict | None:
    """Validate Telegram is enabled and configured.

    Returns None if OK, or an error dict if not.
    """
    if not settings.telegram_enabled:
        return {"status": "disabled", "reason": "Telegram disabled via TELEGRAM_ENABLED=false"}
    if not settings.telegram_bot_token:
        return {"status": "error", "reason": "TELEGRAM_BOT_TOKEN not configured in .env"}
    if not settings.telegram_chat_id:
        return {"status": "error", "reason": "TELEGRAM_CHAT_ID not configured in .env"}
    return None


def _truncate_message(text: str, limit: int = TELEGRAM_MESSAGE_LIMIT) -> str:
    """Truncate text to *limit* characters, appending '...' if needed."""
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


# ---------------------------------------------------------------------------
# Telegram API
# ---------------------------------------------------------------------------

def send_message(message: str, parse_mode: str = "HTML") -> dict:
    """Send a text message to the configured Telegram chat.

    Auto-truncates to 4 096 characters.  Returns a dict with *status*
    (``"sent"`` or ``"error"``).
    """
    config_err = _check_telegram_config()
    if config_err:
        return config_err

    message = _truncate_message(message)
    url = f"{TELEGRAM_API_BASE.format(token=settings.telegram_bot_token)}/sendMessage"
    payload = {
        "chat_id": settings.telegram_chat_id,
        "text": message,
        "parse_mode": parse_mode,
    }

    try:
        resp = httpx.post(url, json=payload, timeout=HTTPX_TIMEOUT)
        data = resp.json()
        if resp.status_code == 200 and data.get("ok"):
            msg_id = data["result"]["message_id"]
            logger.info("Telegram message sent (message_id=%s)", msg_id)
            return {"status": "sent", "message_id": msg_id}
        desc = data.get("description", "Unknown error")
        logger.error("Telegram sendMessage error: %s — %s", resp.status_code, desc)
        return {"status": "error", "reason": desc, "http_status": resp.status_code}
    except httpx.TimeoutException:
        logger.error("Telegram sendMessage timeout after %ds", HTTPX_TIMEOUT)
        return {"status": "error", "reason": f"Request timeout after {HTTPX_TIMEOUT}s"}
    except Exception as exc:
        logger.error("Telegram send_message failed: %s", exc)
        return {"status": "error", "reason": str(exc)}


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------

def send_telegram_alert(message: str) -> dict:
    """Send a summary message to the configured Telegram group.

    This is the main entry point called by the ``send_telegram`` MCP tool.

    Returns a dict with *status* and *message_result*.
    """
    config_err = _check_telegram_config()
    if config_err:
        logger.info("Telegram alert skipped: %s", config_err["reason"])
        return config_err

    msg_result = send_message(message)
    return {"status": msg_result["status"], "message_result": msg_result}
