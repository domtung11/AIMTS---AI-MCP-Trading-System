"""Tests for Sprint 7 -- modules/news_filter.py.

Covers:
- Pass 1 recency expansion (48h -> 72h -> 7d) with frozen `now` for reproducibility
- Pass 2 source diversity cap (max 4 per source)
- ISO/datetime -> 'DD/MM/YYYY HH:MM' format conversion
- Symbol matching attachment (reuses news._match_symbol)
"""

from datetime import datetime, timedelta, timezone

import pytest

from modules.news_filter import (
    DEFAULT_MAX_PER_SOURCE,
    DEFAULT_TARGET_COUNT,
    attach_matched_symbol,
    enforce_source_diversity,
    filter_by_recency,
    format_published_at,
)


NOW = datetime(2026, 4, 15, 12, 0, tzinfo=timezone.utc)


def _article(hours_ago: int, source: str = "cafef", title: str = "Test"):
    return {
        "title": title,
        "source_site": source,
        "published_at": NOW - timedelta(hours=hours_ago),
    }


# ---------------------------------------------------------------------------
# filter_by_recency -- Pass 1
# ---------------------------------------------------------------------------

def test_recency_48h_window_when_enough_articles():
    articles = [_article(h) for h in range(0, 50, 5)]  # 10 articles within 48h
    filtered, window = filter_by_recency(articles, target_count=10, now=NOW)
    assert window == "48h"
    assert len(filtered) == 10


def test_recency_expands_to_72h_when_insufficient():
    """Only 5 in 48h, +5 in 48-72h -> need 72h to get 10."""
    articles = (
        [_article(h) for h in (1, 10, 20, 30, 40)]   # 5 within 48h
        + [_article(h) for h in (50, 55, 60, 65, 70)]  # 5 more in 48-72h
    )
    filtered, window = filter_by_recency(articles, target_count=10, now=NOW)
    assert window == "72h"
    assert len(filtered) == 10


def test_recency_expands_to_7d_when_still_insufficient():
    articles = (
        [_article(h) for h in (1, 10, 30)]            # 3 within 48h
        + [_article(h) for h in (90, 100, 120)]        # 3 in 72-168h (still 7d)
    )
    filtered, window = filter_by_recency(articles, target_count=10, now=NOW)
    assert window == "7d"
    assert len(filtered) == 6  # all available within 7d


def test_recency_returns_what_it_has_at_7d_when_below_target():
    articles = [_article(h) for h in (1, 50)]
    filtered, window = filter_by_recency(articles, target_count=10, now=NOW)
    assert window == "7d"
    assert len(filtered) == 2


def test_recency_excludes_articles_older_than_7d():
    articles = [_article(h) for h in (1, 50, 200)]  # 200h > 168h (7d)
    filtered, window = filter_by_recency(articles, target_count=10, now=NOW)
    assert len(filtered) == 2
    # The 200h-old article must be excluded
    times = [a["published_at"] for a in filtered]
    assert all((NOW - t) <= timedelta(hours=168) for t in times)


def test_recency_handles_iso_string_published_at():
    """Plan-agent F9: must accept ISO string from query_db."""
    articles = [
        {"published_at": (NOW - timedelta(hours=10)).isoformat(), "source_site": "x"},
    ]
    filtered, _ = filter_by_recency(articles, target_count=10, now=NOW)
    assert len(filtered) == 1


def test_recency_skips_unparseable_published_at():
    articles = [
        {"published_at": "garbage", "source_site": "x"},
        {"published_at": NOW - timedelta(hours=1), "source_site": "x"},
    ]
    filtered, _ = filter_by_recency(articles, target_count=10, now=NOW)
    assert len(filtered) == 1


def test_recency_empty_input():
    filtered, window = filter_by_recency([], target_count=10, now=NOW)
    assert filtered == []
    assert window == "48h"


def test_recency_default_target_count():
    """Default target_count is 10."""
    assert DEFAULT_TARGET_COUNT == 10


# ---------------------------------------------------------------------------
# enforce_source_diversity -- Pass 2
# ---------------------------------------------------------------------------

def test_source_diversity_caps_at_4_per_source():
    articles = [_article(h, source="cafef") for h in range(10)]
    out = enforce_source_diversity(articles, max_per_source=4)
    assert len(out) == 4


def test_source_diversity_preserves_order():
    """First 4 in input order are kept (input is recency-sorted)."""
    articles = [_article(h, source="cafef") for h in (1, 2, 3, 4, 5, 6)]
    out = enforce_source_diversity(articles, max_per_source=4)
    # Should keep the first 4 (most recent)
    assert out == articles[:4]


def test_source_diversity_does_not_pad():
    """Plan-agent edge case 6: if only 3 articles total, return 3 (don't fabricate)."""
    articles = [_article(h, source="x") for h in (1, 2, 3)]
    out = enforce_source_diversity(articles, max_per_source=4)
    assert len(out) == 3


def test_source_diversity_mixed_sources():
    articles = (
        [_article(h, source="cafef") for h in (1, 2, 3, 4, 5)]   # 5 from cafef
        + [_article(h, source="vneconomy") for h in (10, 11, 12, 13, 14)]  # 5 from vneconomy
    )
    out = enforce_source_diversity(articles, max_per_source=4)
    assert len(out) == 8  # 4 + 4
    counts: dict = {}
    for a in out:
        counts[a["source_site"]] = counts.get(a["source_site"], 0) + 1
    assert counts == {"cafef": 4, "vneconomy": 4}


def test_source_diversity_unknown_source_treated_as_one_bucket():
    """Articles with no source_site get bucketed under 'unknown'."""
    articles = [
        {"title": "a", "source_site": None},
        {"title": "b", "source_site": None},
        {"title": "c"},  # no source_site key at all
    ]
    out = enforce_source_diversity(articles, max_per_source=2)
    assert len(out) == 2


def test_source_diversity_default_constant():
    assert DEFAULT_MAX_PER_SOURCE == 4


def test_source_diversity_empty_input():
    assert enforce_source_diversity([], max_per_source=4) == []


# ---------------------------------------------------------------------------
# format_published_at
# ---------------------------------------------------------------------------

def test_format_datetime_object():
    dt = datetime(2026, 4, 15, 14, 30)
    assert format_published_at(dt) == "15/04/2026 14:30"


def test_format_iso_string():
    assert format_published_at("2026-04-15T14:30:00") == "15/04/2026 14:30"


def test_format_iso_with_z_suffix():
    assert format_published_at("2026-04-15T14:30:00Z") == "15/04/2026 14:30"


def test_format_db_shape_string():
    """Format that psycopg might return for timestamptz."""
    assert format_published_at("2026-04-15 14:30:00") == "15/04/2026 14:30"


def test_format_none_returns_none():
    assert format_published_at(None) is None


def test_format_garbage_returns_none():
    assert format_published_at("not a date") is None


# ---------------------------------------------------------------------------
# attach_matched_symbol
# ---------------------------------------------------------------------------

def test_attach_matched_symbol_uses_db_symbol_when_present():
    articles = [{"title": "Bao cao FPT Q1", "symbol": "FPT"}]
    out = attach_matched_symbol(articles, watchlist_symbols=["VCB", "FPT"])
    assert out[0]["matched_symbol"] == "FPT"


def test_attach_matched_symbol_falls_back_to_title_match():
    articles = [{"title": "Vietcombank loi nhuan tang", "symbol": None}]
    out = attach_matched_symbol(articles, watchlist_symbols=["VCB", "FPT"])
    # _match_symbol uses SYMBOL_ALIASES which has "Vietcombank" -> "VCB"
    assert out[0]["matched_symbol"] == "VCB"


def test_attach_matched_symbol_returns_none_for_no_match():
    articles = [{"title": "Random news with no ticker", "symbol": None}]
    out = attach_matched_symbol(articles, watchlist_symbols=["VCB"])
    assert out[0]["matched_symbol"] is None


def test_attach_matched_symbol_does_not_mutate_input():
    articles = [{"title": "FPT report", "symbol": None}]
    _ = attach_matched_symbol(articles, watchlist_symbols=["FPT"])
    assert "matched_symbol" not in articles[0]
