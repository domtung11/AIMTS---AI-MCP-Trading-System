"""Watchlist manager — reads/writes watchlist.json."""

import json
import logging
from pathlib import Path
from datetime import datetime

logger = logging.getLogger(__name__)

WATCHLIST_PATH = Path(__file__).parent.parent / "watchlist.json"

_DEFAULT_WATCHLIST = {
    "symbols": [],
    "source": "VCI",
    "updated_at": datetime.now().isoformat(),
}


def load_watchlist() -> dict:
    """Load watchlist from JSON file. Creates default if not exists."""
    if not WATCHLIST_PATH.exists():
        logger.warning("watchlist.json not found, creating default")
        save_watchlist(_DEFAULT_WATCHLIST.copy())
        return _DEFAULT_WATCHLIST.copy()
    with open(WATCHLIST_PATH, encoding="utf-8") as f:
        data = json.load(f)
    logger.debug(f"Loaded watchlist: {data['symbols']}")
    return data


def save_watchlist(data: dict) -> None:
    """Persist watchlist to JSON file."""
    data["updated_at"] = datetime.now().isoformat()
    with open(WATCHLIST_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    logger.info(f"Watchlist saved: {data['symbols']}")


def add_symbol(symbol: str) -> dict:
    """Add a symbol to watchlist. Returns result dict."""
    symbol = symbol.upper().strip()
    data = load_watchlist()
    if symbol in data["symbols"]:
        return {
            "status": "already_exists",
            "symbol": symbol,
            "watchlist": data["symbols"],
        }
    data["symbols"].append(symbol)
    save_watchlist(data)
    return {
        "status": "added",
        "symbol": symbol,
        "watchlist": data["symbols"],
    }


def remove_symbol(symbol: str) -> dict:
    """Remove a symbol from watchlist. Returns result dict."""
    symbol = symbol.upper().strip()
    data = load_watchlist()
    if symbol not in data["symbols"]:
        return {
            "status": "not_found",
            "symbol": symbol,
            "watchlist": data["symbols"],
        }
    data["symbols"].remove(symbol)
    save_watchlist(data)
    return {
        "status": "removed",
        "symbol": symbol,
        "watchlist": data["symbols"],
    }


def get_symbols() -> list[str]:
    """Convenience: return just the symbols list."""
    return load_watchlist().get("symbols", [])


def get_source() -> str:
    """Convenience: return configured data source."""
    return load_watchlist().get("source", "VCI")
