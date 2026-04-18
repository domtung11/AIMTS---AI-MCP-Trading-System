"""News filter module — recency + source diversity for v2 Step 5 Pass 1+2.

Pure functions, no DB I/O (DB query lives in the MCP tool wrapper).
Implements the mechanical portion of v2's news selection:
- Pass 1: recency expansion 48h -> 72h -> 7d
- Pass 2: source diversity cap (max 4 per source_site)
- ISO timestamp -> "DD/MM/YYYY HH:MM" format conversion
- Symbol matching via modules.news._match_symbol (free reuse)

Claude still does the "impact level" + "watchlist relevance" judgment on the
pre-filtered pool (Pass 2 criteria 1+2), per user decision.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional


# ---------------------------------------------------------------------------
# Constants from v2 Step 5
# ---------------------------------------------------------------------------

DEFAULT_TARGET_COUNT = 10
DEFAULT_MAX_PER_SOURCE = 4

# Recency windows in hours, in expansion order
RECENCY_WINDOWS = (
    (48,  "48h"),
    (72,  "72h"),
    (168, "7d"),   # 7 * 24
)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def filter_by_recency(
    articles: list,
    target_count: int = DEFAULT_TARGET_COUNT,
    now: Optional[datetime] = None,
) -> tuple:
    """Pass 1: recency filter with progressive window expansion.

    Try 48h first; if fewer than target_count remain, expand to 72h, then 7d.
    If still fewer than target after 7d, return all available within 7d.

    Plan-agent edge case 5: uses 'published_at', NOT 'fetched_at'.
    Plan-agent risk: pass `now` for test reproducibility.

    Args:
        articles: list of dicts each with 'published_at' (datetime or ISO str).
        target_count: minimum number to aim for before stopping expansion.
        now: reference time (default: datetime.now(timezone.utc)).

    Returns:
        (filtered_list, window_used) where window_used in {"48h", "72h", "7d"}.
    """
    if not articles:
        return [], "48h"

    if now is None:
        now = datetime.now(timezone.utc)

    last_window_label = "48h"
    for hours, label in RECENCY_WINDOWS:
        last_window_label = label
        cutoff = now - timedelta(hours=hours)
        filtered = [
            a for a in articles
            if _within_cutoff(a.get("published_at"), cutoff, now)
        ]
        if len(filtered) >= target_count:
            return filtered, label

    # Fell through all windows — return what we have at the widest window (7d)
    return filtered, last_window_label


def enforce_source_diversity(
    articles: list, max_per_source: int = DEFAULT_MAX_PER_SOURCE,
) -> list:
    """Pass 2: cap articles per source_site.

    Keeps insertion order (assumes input is already sorted by recency desc).
    Plan-agent edge case 6: does NOT pad to 10 if fewer survive.
    """
    if not articles:
        return []
    counts: dict = {}
    out: list = []
    for a in articles:
        source = a.get("source_site") or "unknown"
        c = counts.get(source, 0)
        if c >= max_per_source:
            continue
        counts[source] = c + 1
        out.append(a)
    return out


def format_published_at(value) -> Optional[str]:
    """Convert ISO string or datetime to 'DD/MM/YYYY HH:MM'.

    Returns None if value is None or unparseable.
    """
    if value is None:
        return None
    dt = _coerce_datetime(value)
    if dt is None:
        return None
    return dt.strftime("%d/%m/%Y %H:%M")


def attach_matched_symbol(articles: list, watchlist_symbols: list) -> list:
    """Attach matched_symbol field via news._match_symbol regex.

    If the article already has a non-null 'symbol' (from DB), use it.
    Otherwise run _match_symbol against the title.

    Returns a NEW list of new dicts (no mutation).
    """
    # Local import to avoid circular: modules.news depends on modules.auth
    from modules.news import _match_symbol

    out: list = []
    for a in articles:
        new = dict(a)
        if new.get("symbol"):
            new["matched_symbol"] = new["symbol"]
        else:
            title = new.get("title", "") or ""
            new["matched_symbol"] = _match_symbol(title, watchlist_symbols)
        out.append(new)
    return out


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _coerce_datetime(value) -> Optional[datetime]:
    """Best-effort coercion to datetime. Returns None if unparseable."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        # Try ISO 8601 first
        try:
            # Handle "Z" suffix and microsecond variations
            v = value.replace("Z", "+00:00")
            return datetime.fromisoformat(v)
        except ValueError:
            pass
        # Try common DB shape "YYYY-MM-DD HH:MM:SS"
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S%z"):
            try:
                return datetime.strptime(value, fmt)
            except ValueError:
                continue
    return None


def _within_cutoff(value, cutoff: datetime, now: datetime) -> bool:
    """True if `value` (datetime or ISO str) is between cutoff and now (inclusive)."""
    dt = _coerce_datetime(value)
    if dt is None:
        return False
    # Make both sides comparable: if dt is naive, assume UTC
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return cutoff <= dt <= now
