"""Tests for modules/si_cache.py -- Special Interest 24h file cache."""

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from modules import si_cache


@pytest.fixture
def tmp_cache_dir(tmp_path, monkeypatch):
    """Redirect CACHE_DIR to a throwaway path per test."""
    target = tmp_path / ".cache"
    monkeypatch.setattr(si_cache, "CACHE_DIR", target)
    return target


SAMPLE_BUNDLE = {
    "fundamental": {
        "industry": "Công nghệ thông tin",
        "market_cap_bn_vnd": 225400,
        "business_summary": "FPT là tập đoàn công nghệ hàng đầu...",
        "recent_quarters": [
            {"quarter": "Q4/2025", "revenue_bn": 16800, "operating_profit_bn": 2350, "net_income_bn": 1820},
        ],
        "source_notes": ["industry: API"],
    },
    "related_news": [
        {"title": "FPT đạt lợi nhuận kỷ lục", "source_site": "cafef",
         "url": "https://cafef.vn/xxx", "published_at": "19/04/2026 14:00",
         "summary": "Kết quả vượt kỳ vọng..."},
    ],
}


# ---------------------------------------------------------------------------
# 1. read_cache miss when file doesn't exist
# ---------------------------------------------------------------------------

def test_read_cache_miss_when_file_missing(tmp_cache_dir):
    assert si_cache.read_cache("FPT") is None


# ---------------------------------------------------------------------------
# 2. round-trip: write_cache + read_cache
# ---------------------------------------------------------------------------

def test_write_read_roundtrip(tmp_cache_dir):
    path = si_cache.write_cache("FPT", SAMPLE_BUNDLE)
    assert path.exists(), "write_cache should produce a file"
    got = si_cache.read_cache("FPT")
    assert got == SAMPLE_BUNDLE


# ---------------------------------------------------------------------------
# 3. case-insensitive symbol
# ---------------------------------------------------------------------------

def test_symbol_case_insensitive(tmp_cache_dir):
    si_cache.write_cache("fpt", SAMPLE_BUNDLE)
    assert si_cache.read_cache("FPT") == SAMPLE_BUNDLE
    assert si_cache.read_cache("Fpt") == SAMPLE_BUNDLE


# ---------------------------------------------------------------------------
# 4. expired entry returns None
# ---------------------------------------------------------------------------

def test_read_cache_expired_returns_none(tmp_cache_dir):
    si_cache.write_cache("FPT", SAMPLE_BUNDLE)
    # Rewrite the file with a stale timestamp (25h ago)
    path = tmp_cache_dir / "special_interest_FPT.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["_cached_at"] = (datetime.now() - timedelta(hours=25)).isoformat()
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

    assert si_cache.read_cache("FPT", max_age_hours=24) is None
    # But accepted if we bump the allowed window
    assert si_cache.read_cache("FPT", max_age_hours=48) == SAMPLE_BUNDLE


# ---------------------------------------------------------------------------
# 5. write overwrites existing
# ---------------------------------------------------------------------------

def test_write_overwrites_existing(tmp_cache_dir):
    si_cache.write_cache("FPT", SAMPLE_BUNDLE)
    new_bundle = {"fundamental": {"industry": "Thay đổi"}, "related_news": []}
    si_cache.write_cache("FPT", new_bundle)
    assert si_cache.read_cache("FPT") == new_bundle


# ---------------------------------------------------------------------------
# 6. clear_cache by single symbol
# ---------------------------------------------------------------------------

def test_clear_cache_by_symbol(tmp_cache_dir):
    si_cache.write_cache("FPT", SAMPLE_BUNDLE)
    si_cache.write_cache("VCB", SAMPLE_BUNDLE)
    count = si_cache.clear_cache("FPT")
    assert count == 1
    assert si_cache.read_cache("FPT") is None
    assert si_cache.read_cache("VCB") == SAMPLE_BUNDLE


def test_clear_cache_noop_when_missing(tmp_cache_dir):
    assert si_cache.clear_cache("FPT") == 0


# ---------------------------------------------------------------------------
# 7. clear all
# ---------------------------------------------------------------------------

def test_clear_all_cache(tmp_cache_dir):
    si_cache.write_cache("FPT", SAMPLE_BUNDLE)
    si_cache.write_cache("VCB", SAMPLE_BUNDLE)
    si_cache.write_cache("QCG", SAMPLE_BUNDLE)
    count = si_cache.clear_cache()
    assert count == 3
    assert si_cache.read_cache("FPT") is None


# ---------------------------------------------------------------------------
# 8. corrupted JSON returns None (doesn't crash)
# ---------------------------------------------------------------------------

def test_read_cache_handles_corrupted_json(tmp_cache_dir):
    tmp_cache_dir.mkdir(parents=True, exist_ok=True)
    path = tmp_cache_dir / "special_interest_FPT.json"
    path.write_text("{not valid json", encoding="utf-8")
    assert si_cache.read_cache("FPT") is None


# ---------------------------------------------------------------------------
# 9. missing _cached_at returns None (no crash)
# ---------------------------------------------------------------------------

def test_read_cache_missing_timestamp(tmp_cache_dir):
    tmp_cache_dir.mkdir(parents=True, exist_ok=True)
    path = tmp_cache_dir / "special_interest_FPT.json"
    path.write_text(
        json.dumps({"symbol": "FPT", "bundle": SAMPLE_BUNDLE}),
        encoding="utf-8",
    )
    assert si_cache.read_cache("FPT") is None


# ---------------------------------------------------------------------------
# 10. write creates CACHE_DIR if missing
# ---------------------------------------------------------------------------

def test_write_creates_cache_dir(tmp_path, monkeypatch):
    target = tmp_path / "nested" / "does_not_exist_yet"
    monkeypatch.setattr(si_cache, "CACHE_DIR", target)
    assert not target.exists()
    si_cache.write_cache("FPT", SAMPLE_BUNDLE)
    assert target.exists()
    assert (target / "special_interest_FPT.json").exists()
