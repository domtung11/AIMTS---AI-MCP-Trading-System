"""Watchlist manager -- reads/writes watchlist.json.

Schema:
    {
      "symbols":          [list of main tickers],
      "special_interest": [subset of symbols flagged for deep-dive section],
      "source":           "VCI" | "KBS",
      "updated_at":       ISO-8601 timestamp
    }

Invariants:
    * special_interest must be a subset of symbols.
    * save_watchlist() raises ValueError on non-subset (hard guard).
    * load_watchlist() soft-filters non-subset entries with WARN log
      (self-healing; does NOT rewrite the file).
"""

import json
import logging
from pathlib import Path
from datetime import datetime

logger = logging.getLogger(__name__)

WATCHLIST_PATH = Path(__file__).parent.parent / "watchlist.json"

_SOFT_CAP_SPECIAL_INTEREST = 5


def _default_watchlist() -> dict:
    """Build a fresh default watchlist (new list instances each call)."""
    return {
        "symbols": [],
        "special_interest": [],
        "source": "VCI",
        "updated_at": datetime.now().isoformat(),
    }


def load_watchlist() -> dict:
    """Load watchlist from JSON file. Creates default if not exists.

    Back-compat: missing `special_interest` field is treated as `[]`.
    Soft invariant: special_interest entries not in symbols are filtered
    out of the returned dict with a WARN log. The file on disk is NOT
    rewritten (lets the user see the typo and fix it).
    """
    if not WATCHLIST_PATH.exists():
        logger.warning("watchlist.json not found, creating default")
        default = _default_watchlist()
        save_watchlist(default)
        return default

    with open(WATCHLIST_PATH, encoding="utf-8") as f:
        data = json.load(f)

    # Back-compat: older files may not have the special_interest field
    if "special_interest" not in data:
        data["special_interest"] = []

    # Soft subset filter
    symbols_set = set(data.get("symbols", []))
    special = data.get("special_interest", [])
    bad = [s for s in special if s not in symbols_set]
    if bad:
        logger.warning(
            "special_interest contains symbols not in main watchlist "
            "(filtered from read, file unchanged): %s",
            bad,
        )
        data["special_interest"] = [s for s in special if s in symbols_set]

    logger.debug(f"Loaded watchlist: {data.get('symbols', [])}")
    return data


def save_watchlist(data: dict) -> None:
    """Persist watchlist to JSON file.

    Hard invariant: raises ValueError if special_interest is not a subset
    of symbols. Also fills `special_interest` to `[]` if missing so the
    on-disk schema stays consistent.
    """
    data.setdefault("special_interest", [])

    symbols_set = set(data.get("symbols", []))
    non_subset = set(data["special_interest"]) - symbols_set
    if non_subset:
        raise ValueError(
            f"special_interest not subset of symbols: {sorted(non_subset)}"
        )

    data["updated_at"] = datetime.now().isoformat()
    with open(WATCHLIST_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    logger.info(f"Watchlist saved: {data.get('symbols', [])}")


def add_symbol(symbol: str) -> dict:
    """Add a symbol to the main watchlist. Does NOT touch special_interest."""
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
    """Remove a symbol from the main watchlist.

    Cascades to special_interest: if the symbol was flagged, it's also
    removed from special_interest to preserve the subset invariant.
    """
    symbol = symbol.upper().strip()
    data = load_watchlist()
    if symbol not in data["symbols"]:
        return {
            "status": "not_found",
            "symbol": symbol,
            "watchlist": data["symbols"],
        }
    data["symbols"].remove(symbol)
    cascaded = False
    if symbol in data.get("special_interest", []):
        data["special_interest"].remove(symbol)
        cascaded = True
    save_watchlist(data)
    result = {
        "status": "removed",
        "symbol": symbol,
        "watchlist": data["symbols"],
    }
    if cascaded:
        result["cascaded_from_special_interest"] = True
    return result


def get_symbols() -> list[str]:
    """Convenience: return the main symbols list (safe copy via JSON load)."""
    return load_watchlist().get("symbols", [])


def get_source() -> str:
    """Convenience: return configured data source."""
    return load_watchlist().get("source", "VCI")


def get_special_interest() -> list[str]:
    """Convenience: return a copy of the special_interest list."""
    return list(load_watchlist().get("special_interest", []))


def is_special_interest(symbol: str) -> bool:
    """Predicate: is this symbol flagged for deep-dive analysis?"""
    symbol = symbol.upper().strip()
    return symbol in load_watchlist().get("special_interest", [])


def add_special_interest(symbol: str) -> dict:
    """Flag a symbol for deep-dive dashboard section.

    Subset invariant: symbol must already be in the main watchlist.
    Use add_to_watchlist first if needed.

    Returns dict with status in {added, already_special, not_in_watchlist}.
    """
    symbol = symbol.upper().strip()
    data = load_watchlist()
    special = data.setdefault("special_interest", [])

    if symbol not in data.get("symbols", []):
        return {
            "status": "not_in_watchlist",
            "symbol": symbol,
            "special_interest": special,
            "message": (
                f"{symbol} is not in the main watchlist. "
                "Use add_to_watchlist first."
            ),
        }

    if symbol in special:
        return {
            "status": "already_special",
            "symbol": symbol,
            "special_interest": special,
        }

    special.append(symbol)
    save_watchlist(data)
    if len(special) > _SOFT_CAP_SPECIAL_INTEREST:
        logger.warning(
            "special_interest now has %d entries (>%d soft cap) -- "
            "dashboard generation will take longer",
            len(special), _SOFT_CAP_SPECIAL_INTEREST,
        )
    return {
        "status": "added",
        "symbol": symbol,
        "special_interest": special,
    }


def remove_special_interest(symbol: str) -> dict:
    """Unflag a symbol from deep-dive. Does NOT remove from main watchlist."""
    symbol = symbol.upper().strip()
    data = load_watchlist()
    special = data.setdefault("special_interest", [])
    if symbol not in special:
        return {
            "status": "not_special",
            "symbol": symbol,
            "special_interest": special,
        }
    special.remove(symbol)
    save_watchlist(data)
    return {
        "status": "removed",
        "symbol": symbol,
        "special_interest": special,
    }
