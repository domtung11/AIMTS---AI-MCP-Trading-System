"""Special Interest bundle cache -- 24h TTL file store.

Caches the assembled deep-dive bundle (fundamental + related_news) under
.cache/special_interest_<SYMBOL>.json so the next daily dashboard run can
skip the API + WebSearch round-trip.

File shape:
    {
      "_cached_at": "2026-04-20T15:30:00.123456",
      "symbol":     "QCG",
      "bundle": {
        "fundamental":  { industry, market_cap_bn_vnd, business_summary, recent_quarters, source_notes[] },
        "related_news": [ {title, source_site, url, published_at, summary}, ... ]
      }
    }

The cache is write-through only -- no background refresh. `read_cache` returns
None once the TTL expires, letting the caller re-assemble from API + web.
"""

import json
import logging
from pathlib import Path
from datetime import datetime
from typing import Optional

logger = logging.getLogger(__name__)

CACHE_DIR = Path(__file__).parent.parent / ".cache"
DEFAULT_TTL_HOURS = 24.0


def _cache_path(symbol: str) -> Path:
    symbol = symbol.upper().strip()
    return CACHE_DIR / f"special_interest_{symbol}.json"


def _ensure_cache_dir() -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)


def read_cache(symbol: str, max_age_hours: float = DEFAULT_TTL_HOURS) -> Optional[dict]:
    """Return cached bundle dict if fresh, else None.

    Swallows corrupted / missing files (logs WARN) so the caller always
    gets a clean fall-through to re-assemble.
    """
    path = _cache_path(symbol)
    if not path.exists():
        return None
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("si_cache read failed for %s: %s", symbol, exc)
        return None

    cached_at_raw = raw.get("_cached_at")
    if not cached_at_raw:
        logger.warning("si_cache missing _cached_at for %s", symbol)
        return None
    try:
        cached_at = datetime.fromisoformat(cached_at_raw)
    except (ValueError, TypeError) as exc:
        logger.warning("si_cache bad _cached_at for %s: %s", symbol, exc)
        return None

    age_seconds = (datetime.now() - cached_at).total_seconds()
    if age_seconds > max_age_hours * 3600:
        return None

    return raw.get("bundle")


def write_cache(symbol: str, bundle: dict) -> Path:
    """Persist bundle + timestamp to the cache file. Returns the path written."""
    _ensure_cache_dir()
    path = _cache_path(symbol)
    payload = {
        "_cached_at": datetime.now().isoformat(),
        "symbol":     symbol.upper().strip(),
        "bundle":     bundle,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return path


def clear_cache(symbol: Optional[str] = None) -> int:
    """Clear cache for one symbol or all (when symbol is None/empty).

    Returns the number of files deleted.
    """
    if symbol:
        path = _cache_path(symbol)
        if path.exists():
            path.unlink()
            return 1
        return 0
    if not CACHE_DIR.exists():
        return 0
    count = 0
    for p in CACHE_DIR.glob("special_interest_*.json"):
        p.unlink()
        count += 1
    return count
