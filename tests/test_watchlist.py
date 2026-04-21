"""Tests for modules/watchlist.py -- schema + subset invariant + CRUD.

Covers:
    * Back-compat when special_interest field is missing on disk
    * Soft filter of non-subset entries at load time (with WARN log)
    * Hard subset validation at save time (raises ValueError)
    * add_special_interest / remove_special_interest status transitions
    * remove_symbol cascades to special_interest
    * get_special_interest returns a safe copy (caller mutation never
      reaches disk)
"""

import json
import logging

import pytest

from modules import watchlist as wl


@pytest.fixture
def temp_watchlist(tmp_path, monkeypatch):
    """Redirect WATCHLIST_PATH to a throwaway file per test."""
    path = tmp_path / "watchlist.json"
    monkeypatch.setattr(wl, "WATCHLIST_PATH", path)
    return path


def _seed(path, symbols, special_interest=None, source="VCI"):
    """Write an arbitrary watchlist to disk (bypassing subset validation)."""
    payload = {
        "symbols": list(symbols),
        "special_interest": list(special_interest or []),
        "source": source,
        "updated_at": "2026-04-20T00:00:00",
    }
    path.write_text(json.dumps(payload), encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. default file creation when missing
# ---------------------------------------------------------------------------

def test_default_has_empty_special_interest(temp_watchlist):
    """Fresh install: load_watchlist creates defaults including special_interest=[]."""
    data = wl.load_watchlist()
    assert data["symbols"] == []
    assert data["special_interest"] == []
    assert data["source"] == "VCI"
    assert temp_watchlist.exists(), "default file should be persisted"


# ---------------------------------------------------------------------------
# 2. add_special_interest requires symbol in main watchlist
# ---------------------------------------------------------------------------

def test_add_special_interest_requires_main_watchlist(temp_watchlist):
    _seed(temp_watchlist, symbols=["FPT", "VCB"])
    result = wl.add_special_interest("XYZ")
    assert result["status"] == "not_in_watchlist"
    assert result["symbol"] == "XYZ"
    assert "not in the main watchlist" in result["message"]
    # File must not be mutated
    on_disk = json.loads(temp_watchlist.read_text(encoding="utf-8"))
    assert on_disk["special_interest"] == []


def test_add_special_interest_success(temp_watchlist):
    _seed(temp_watchlist, symbols=["FPT"])
    result = wl.add_special_interest("FPT")
    assert result["status"] == "added"
    assert result["special_interest"] == ["FPT"]
    assert json.loads(temp_watchlist.read_text())["special_interest"] == ["FPT"]


def test_add_special_interest_idempotent(temp_watchlist):
    _seed(temp_watchlist, symbols=["FPT"], special_interest=["FPT"])
    result = wl.add_special_interest("FPT")
    assert result["status"] == "already_special"
    assert result["special_interest"] == ["FPT"]


# ---------------------------------------------------------------------------
# 3. remove_special_interest status branches
# ---------------------------------------------------------------------------

def test_remove_special_interest_preserves_main(temp_watchlist):
    _seed(temp_watchlist, symbols=["FPT", "VCB"], special_interest=["FPT"])
    result = wl.remove_special_interest("FPT")
    assert result["status"] == "removed"
    assert result["special_interest"] == []
    # Main watchlist unaffected
    on_disk = json.loads(temp_watchlist.read_text())
    assert on_disk["symbols"] == ["FPT", "VCB"]
    assert on_disk["special_interest"] == []


def test_remove_special_interest_not_special(temp_watchlist):
    _seed(temp_watchlist, symbols=["FPT"])
    result = wl.remove_special_interest("FPT")
    assert result["status"] == "not_special"
    assert result["special_interest"] == []


# ---------------------------------------------------------------------------
# 4. remove_symbol cascades to special_interest
# ---------------------------------------------------------------------------

def test_remove_symbol_cascades_to_special_interest(temp_watchlist):
    _seed(temp_watchlist, symbols=["FPT", "VCB"], special_interest=["FPT"])
    result = wl.remove_symbol("FPT")
    assert result["status"] == "removed"
    assert result.get("cascaded_from_special_interest") is True
    on_disk = json.loads(temp_watchlist.read_text())
    assert on_disk["symbols"] == ["VCB"]
    assert on_disk["special_interest"] == []


def test_remove_symbol_no_cascade_when_not_special(temp_watchlist):
    _seed(temp_watchlist, symbols=["FPT", "VCB"], special_interest=["VCB"])
    result = wl.remove_symbol("FPT")
    assert result["status"] == "removed"
    assert "cascaded_from_special_interest" not in result
    on_disk = json.loads(temp_watchlist.read_text())
    assert on_disk["special_interest"] == ["VCB"]


# ---------------------------------------------------------------------------
# 5. hard subset validation in save_watchlist
# ---------------------------------------------------------------------------

def test_save_watchlist_rejects_non_subset(temp_watchlist):
    # Seed an initial valid file so we can prove it's NOT overwritten on reject
    _seed(temp_watchlist, symbols=["FPT"], special_interest=["FPT"])
    bad = {
        "symbols":          ["FPT"],
        "special_interest": ["XYZ"],
        "source":           "VCI",
    }
    with pytest.raises(ValueError, match="not subset"):
        wl.save_watchlist(bad)
    # File should be untouched (still has the seeded good state)
    on_disk = json.loads(temp_watchlist.read_text())
    assert on_disk["special_interest"] == ["FPT"]
    assert "XYZ" not in on_disk["special_interest"]


# ---------------------------------------------------------------------------
# 6. back-compat: missing special_interest field
# ---------------------------------------------------------------------------

def test_load_watchlist_back_compat_missing_field(temp_watchlist):
    temp_watchlist.write_text(json.dumps({
        "symbols": ["FPT", "VCB"],
        "source": "VCI",
        "updated_at": "2026-01-01T00:00:00",
    }), encoding="utf-8")
    data = wl.load_watchlist()
    assert data["special_interest"] == []
    # File on disk NOT rewritten (legacy file preserved)
    on_disk = json.loads(temp_watchlist.read_text())
    assert "special_interest" not in on_disk


# ---------------------------------------------------------------------------
# 7. soft filter on read (non-subset -> WARN + filtered from return)
# ---------------------------------------------------------------------------

def test_load_watchlist_soft_filters_bad_subset(temp_watchlist, caplog):
    _seed(temp_watchlist, symbols=["FPT"], special_interest=["FPT", "XYZ"])
    with caplog.at_level(logging.WARNING, logger="modules.watchlist"):
        data = wl.load_watchlist()
    assert data["special_interest"] == ["FPT"], "XYZ must be filtered from return"
    # File on disk is NOT rewritten (self-healing without data loss)
    on_disk = json.loads(temp_watchlist.read_text())
    assert on_disk["special_interest"] == ["FPT", "XYZ"]
    assert any("XYZ" in rec.getMessage() for rec in caplog.records), (
        "Expected WARN log mentioning the filtered symbol"
    )


# ---------------------------------------------------------------------------
# 8. is_special_interest predicate
# ---------------------------------------------------------------------------

def test_is_special_interest_predicate(temp_watchlist):
    _seed(temp_watchlist, symbols=["FPT", "VCB"], special_interest=["FPT"])
    assert wl.is_special_interest("FPT") is True
    assert wl.is_special_interest("fpt") is True  # case-insensitive
    assert wl.is_special_interest("VCB") is False
    assert wl.is_special_interest("XYZ") is False


# ---------------------------------------------------------------------------
# 9. get_special_interest returns a safe copy (caller mutation isolated)
# ---------------------------------------------------------------------------

def test_get_special_interest_returns_copy_not_reference(temp_watchlist):
    _seed(temp_watchlist, symbols=["FPT"], special_interest=["FPT"])
    result = wl.get_special_interest()
    assert result == ["FPT"]
    result.append("HACK")
    # Second call re-reads from disk: must not see the mutation
    assert wl.get_special_interest() == ["FPT"]
    on_disk = json.loads(temp_watchlist.read_text())
    assert on_disk["special_interest"] == ["FPT"]


# ---------------------------------------------------------------------------
# 10. save_watchlist auto-fills missing special_interest key
# ---------------------------------------------------------------------------

def test_save_watchlist_fills_missing_special_interest(temp_watchlist):
    wl.save_watchlist({"symbols": ["FPT"], "source": "VCI"})
    on_disk = json.loads(temp_watchlist.read_text())
    assert on_disk["special_interest"] == []


# ---------------------------------------------------------------------------
# 11. add_symbol does NOT auto-flag new symbol as special
# ---------------------------------------------------------------------------

def test_add_symbol_does_not_touch_special_interest(temp_watchlist):
    _seed(temp_watchlist, symbols=[], special_interest=[])
    wl.add_symbol("FPT")
    on_disk = json.loads(temp_watchlist.read_text())
    assert on_disk["symbols"] == ["FPT"]
    assert on_disk["special_interest"] == []
