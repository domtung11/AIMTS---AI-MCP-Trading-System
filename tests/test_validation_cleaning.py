"""Tests for Sprint 7 -- modules/validation.py + modules/cleaning.py + orchestration.py.

Covers:
- CHECK 2 enum nulling + array truncation
- CHECK 3 numerical clamping + positive-required errors
- CHECK 4 date consensus with tie-breaker
- pred_target_5d + pred_change_pct recompute after truncation
- Section 1.3 batch allocation
- CHECK 1 merge agent outputs (dedup + missing detection)
"""

import pytest

from modules.cleaning import (
    clean_symbol_data,
    consensus_date,
    summarize_status,
)
from modules.orchestration import allocate_batches, merge_agent_outputs
from modules.validation import (
    NUMERIC_RANGES,
    POSITIVE_REQUIRED_FIELDS,
    VALID_FF_LABELS,
    VALID_MACD_LABELS,
    VALID_PRED_DIRECTIONS,
    VALID_RSI_LABELS,
    VALID_VOL_LABELS,
    validate_enum,
    validate_forecast_length,
    validate_integer,
    validate_numeric_range,
    validate_positive,
    validate_symbol_data,
)


# ---------------------------------------------------------------------------
# Validation -- per-field
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("label", sorted(VALID_RSI_LABELS))
def test_validate_enum_accepts_valid_rsi(label):
    assert validate_enum("rsi_label", label, VALID_RSI_LABELS) is None


def test_validate_enum_nulls_invalid():
    issue = validate_enum("rsi_label", "BANANA", VALID_RSI_LABELS)
    assert issue["kind"] == "nulled"
    assert issue["after"] is None


def test_validate_enum_accepts_none_when_allowed():
    assert validate_enum("ff_label", None, VALID_FF_LABELS) is None


@pytest.mark.parametrize("value", [1, 0, -1, 100, -50])
def test_validate_integer_accepts_ints(value):
    assert validate_integer("ff_streak", value) is None


def test_validate_integer_rejects_float():
    assert validate_integer("ff_streak", 1.5)["kind"] == "nulled"


def test_validate_integer_rejects_bool():
    """bool is technically an int subclass — reject explicitly."""
    issue = validate_integer("ff_streak", True)
    assert issue is not None
    assert issue["kind"] == "nulled"


def test_validate_numeric_range_clamp_below():
    issue = validate_numeric_range("rsi_value", -5)
    assert issue["kind"] == "clamped"
    assert issue["after"] == 0.0


def test_validate_numeric_range_clamp_above():
    issue = validate_numeric_range("rsi_value", 105)
    assert issue["kind"] == "clamped"
    assert issue["after"] == 100.0


def test_validate_numeric_range_in_range_no_issue():
    assert validate_numeric_range("rsi_value", 50) is None


def test_validate_numeric_range_vol_change_negative_clamp():
    issue = validate_numeric_range("vol_change_pct", -75)
    assert issue["after"] == -50.0


def test_validate_positive_zero_is_error():
    issue = validate_positive("close", 0)
    assert issue["kind"] == "errored"


def test_validate_positive_negative_is_error():
    issue = validate_positive("close", -10)
    assert issue["kind"] == "errored"


def test_validate_positive_none_skipped():
    assert validate_positive("close", None) is None


def test_validate_forecast_length_5_valid():
    assert validate_forecast_length([1, 2, 3, 4, 5]) is None


def test_validate_forecast_length_6_truncates():
    """Plan-agent edge case 1: truncate FIRST to 5, then index for pred_target_5d."""
    issue = validate_forecast_length([1, 2, 3, 4, 5, 6])
    assert issue["kind"] == "truncated"
    assert issue["after"] == [1, 2, 3, 4, 5]


def test_validate_forecast_length_3_nulls():
    issue = validate_forecast_length([1, 2, 3])
    assert issue["kind"] == "nulled"
    assert issue["after"] is None


def test_validate_forecast_length_empty_nulls():
    issue = validate_forecast_length([])
    assert issue["kind"] == "nulled"


def test_validate_forecast_length_none_skipped():
    assert validate_forecast_length(None) is None


def test_validate_forecast_length_non_list_nulls():
    issue = validate_forecast_length("not a list")
    assert issue["kind"] == "nulled"


# ---------------------------------------------------------------------------
# Cleaning -- top-level
# ---------------------------------------------------------------------------

def test_clean_no_changes_for_valid_data():
    data = {
        "rsi_value": 50, "rsi_label": "NEUTRAL",
        "macd_label": "NEUTRAL",
        "pred_direction": "BULLISH",
        "pred_confidence": 75,
        "pred_forecast_5d": [100, 101, 102, 103, 104],
        "pred_target_5d": 104,
        "pred_change_pct": 4.0,
        "close": 100,
        "ff_label": "INFLOW", "ff_streak": 2,
        "vol_label": "BULLISH", "vol_streak": 2,
        "ff_room_pct": 30, "ff_foreign_pct": 25, "ff_relative_mag": 1.2,
        "vol_ratio_20d": 1.5, "vol_ratio_10d": 1.4, "vol_change_pct": 1.5,
    }
    cleaned, log = clean_symbol_data(data)
    assert summarize_status(log) == "clean"
    assert cleaned["rsi_value"] == 50


def test_clean_clamps_rsi_above_100():
    cleaned, log = clean_symbol_data({"rsi_value": 105})
    assert cleaned["rsi_value"] == 100.0
    assert summarize_status(log) == "fixed"
    assert any("rsi_value" in entry for entry in log["clamped"])


def test_clean_nulls_invalid_enum():
    cleaned, log = clean_symbol_data({"rsi_label": "BANANA"})
    assert cleaned["rsi_label"] is None
    assert summarize_status(log) == "fixed"


def test_clean_truncates_forecast_and_recomputes_target():
    """Plan-agent edge case 1: truncate to 5, then pred_target_5d = forecast[-1]."""
    data = {
        "pred_forecast_5d": [100, 101, 102, 103, 104, 999],  # 999 should be dropped
        "pred_target_5d": 999,  # agent's wrong value
        "close": 100,
    }
    cleaned, log = clean_symbol_data(data)
    assert cleaned["pred_forecast_5d"] == [100, 101, 102, 103, 104]
    assert cleaned["pred_target_5d"] == 104  # recomputed from truncated last element
    assert cleaned["pred_change_pct"] == pytest.approx(4.0)
    assert log["truncated"]
    assert any("pred_target_5d" in r for r in log["recomputed"])


def test_clean_recomputes_pred_change_pct():
    """pred_change_pct must always be derived from pred_target_5d / close, not from agent."""
    data = {
        "pred_forecast_5d": [100, 101, 102, 103, 110],
        "pred_target_5d": 110,
        "pred_change_pct": 99.99,  # garbage — must be overwritten
        "close": 100,
    }
    cleaned, _ = clean_symbol_data(data)
    assert cleaned["pred_change_pct"] == pytest.approx(10.0)


def test_clean_handles_short_forecast_via_null():
    data = {
        "pred_forecast_5d": [100, 101, 102],
        "pred_target_5d": 102,
        "close": 100,
    }
    cleaned, log = clean_symbol_data(data)
    assert cleaned["pred_forecast_5d"] is None
    assert cleaned["pred_target_5d"] is None
    # pred_change_pct may be absent (not in input, not recomputed when both old+new are None);
    # use .get() so callers see None either way.
    assert cleaned.get("pred_change_pct") is None
    assert summarize_status(log) == "fixed"


def test_clean_marks_close_zero_as_errored():
    cleaned, log = clean_symbol_data({"close": 0})
    assert summarize_status(log) == "errored"
    assert any("close" in e for e in log["errored"])


def test_clean_empty_forecast_short_circuits_recompute():
    """Plan-agent F4/edge case 10: empty list -> pred_target_5d = None, no error."""
    data = {
        "pred_forecast_5d": [],
        "pred_target_5d": 100,
        "close": 50,
    }
    cleaned, _ = clean_symbol_data(data)
    assert cleaned["pred_forecast_5d"] is None
    assert cleaned["pred_target_5d"] is None


def test_clean_handles_completely_empty_input():
    cleaned, log = clean_symbol_data({})
    assert summarize_status(log) == "clean"


# ---------------------------------------------------------------------------
# Date consensus (CHECK 4)
# ---------------------------------------------------------------------------

def test_consensus_date_simple_majority():
    syms = [
        {"symbol": "A", "date": "2026-04-15"},
        {"symbol": "B", "date": "2026-04-15"},
        {"symbol": "C", "date": "2026-04-14"},
    ]
    cons, outliers = consensus_date(syms)
    assert cons == "2026-04-15"
    assert outliers == ["C"]


def test_consensus_date_unanimous_no_outliers():
    syms = [
        {"symbol": "A", "date": "2026-04-15"},
        {"symbol": "B", "date": "2026-04-15"},
    ]
    cons, outliers = consensus_date(syms)
    assert cons == "2026-04-15"
    assert outliers == []


def test_consensus_date_tie_breaker_later_wins():
    """Plan-agent edge case 7: 2-2 tie -> later (chronological) date wins."""
    syms = [
        {"symbol": "A", "date": "2026-04-14"},
        {"symbol": "B", "date": "2026-04-14"},
        {"symbol": "C", "date": "2026-04-15"},
        {"symbol": "D", "date": "2026-04-15"},
    ]
    cons, outliers = consensus_date(syms)
    assert cons == "2026-04-15"
    assert sorted(outliers) == ["A", "B"]


def test_consensus_date_empty_input():
    cons, outliers = consensus_date([])
    assert cons is None
    assert outliers == []


def test_consensus_date_skips_missing_dates():
    syms = [
        {"symbol": "A", "date": "2026-04-15"},
        {"symbol": "B"},  # no date
    ]
    cons, _ = consensus_date(syms)
    assert cons == "2026-04-15"


# ---------------------------------------------------------------------------
# Batch allocation (Section 1.3)
# ---------------------------------------------------------------------------

def test_allocate_batches_32_into_5_balanced():
    """Standard case: 32 / 5 -> ceil = 7, last batch gets remainder (4)."""
    syms = [f"S{i}" for i in range(32)]
    batches = allocate_batches(syms, n_batches=5)
    assert len(batches) == 5
    assert [len(b) for b in batches] == [7, 7, 7, 7, 4]


def test_allocate_batches_n_equals_n_batches():
    """N=5 -> 1 per batch."""
    batches = allocate_batches(["A", "B", "C", "D", "E"], n_batches=5)
    assert len(batches) == 5
    assert all(len(b) == 1 for b in batches)


def test_allocate_batches_n_less_than_n_batches():
    """N=3 -> 3 batches of 1, NOT 5 with 2 empty."""
    batches = allocate_batches(["A", "B", "C"], n_batches=5)
    assert len(batches) == 3
    assert [len(b) for b in batches] == [1, 1, 1]


def test_allocate_batches_empty_input():
    assert allocate_batches([], n_batches=5) == []


def test_allocate_batches_single_symbol():
    batches = allocate_batches(["VCB"], n_batches=5)
    assert batches == [["VCB"]]


def test_allocate_batches_preserves_order():
    syms = list("ABCDEFGHIJ")
    batches = allocate_batches(syms, n_batches=5)
    assert batches[0][0] == "A"
    assert batches[-1][-1] == "J"


# ---------------------------------------------------------------------------
# Merge agent outputs (CHECK 1)
# ---------------------------------------------------------------------------

def test_merge_dedups_keeps_first():
    batches = [
        [{"symbol": "VCB", "score": 80}],
        [{"symbol": "VCB", "score": 70}],  # duplicate
    ]
    merged, dups, missing = merge_agent_outputs(batches, master_symbols=["VCB"])
    assert len(merged) == 1
    assert merged[0]["score"] == 80  # first occurrence kept
    assert dups == ["VCB"]
    assert missing == []


def test_merge_detects_missing():
    batches = [[{"symbol": "VCB"}]]
    merged, _, missing = merge_agent_outputs(batches, master_symbols=["VCB", "FPT", "HPG"])
    assert sorted(missing) == ["FPT", "HPG"]
    assert len(merged) == 1


def test_merge_uppercases_for_comparison():
    batches = [[{"symbol": "vcb"}]]
    _, _, missing = merge_agent_outputs(batches, master_symbols=["VCB"])
    assert missing == []


def test_merge_skips_entries_without_symbol():
    batches = [[{"foo": "bar"}, {"symbol": "VCB"}]]
    merged, _, _ = merge_agent_outputs(batches, master_symbols=["VCB"])
    assert len(merged) == 1


def test_merge_empty_batches():
    merged, dups, missing = merge_agent_outputs([], master_symbols=["VCB"])
    assert merged == []
    assert dups == []
    assert missing == ["VCB"]
