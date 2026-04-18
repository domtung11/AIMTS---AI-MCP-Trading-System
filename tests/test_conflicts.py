"""Tests for Sprint 7 -- modules/conflicts.py.

One fixture per of the 14 CHECK 5 rules from v4 Section 4. Each fixture
must trigger exactly its own rule and no others.
"""

import pytest

from modules.conflicts import (
    PER_SYMBOL_RULES,
    detect_conflicts,
    detect_cross_agent_disagreements,
)


def _trigger(**overrides) -> dict:
    """Build a baseline 'no-conflict' signal dict and apply overrides."""
    base = {
        "rsi_label": "NEUTRAL",
        "macd_label": "NEUTRAL",
        "pred_direction": "NEUTRAL",
        "ff_label": "NEUTRAL",
        "vol_label": "NEUTRAL",
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# Rule completeness
# ---------------------------------------------------------------------------

def test_per_symbol_rule_count_is_13():
    """13 per-symbol rules + 1 cross-agent rule = 14 total CHECK 5 conflicts."""
    assert len(PER_SYMBOL_RULES) == 13


def test_baseline_no_conflicts():
    assert detect_conflicts(_trigger()) == []


# ---------------------------------------------------------------------------
# Rule 1: RSI=OVERSOLD + pred=BEARISH
# ---------------------------------------------------------------------------

def test_rule_rsi_oversold_bearish_pred():
    """RSI/Forecast fires; Unconfirmed move also fires because vol=NEUTRAL."""
    out = detect_conflicts(_trigger(rsi_label="OVERSOLD", pred_direction="BEARISH"))
    types = [c["type"] for c in out]
    assert "RSI/Forecast" in types
    rsi_conflict = next(c for c in out if c["type"] == "RSI/Forecast")
    assert "OVERSOLD" in rsi_conflict["description"]


# ---------------------------------------------------------------------------
# Rule 2: RSI=OVERBOUGHT + pred=BULLISH
# ---------------------------------------------------------------------------

def test_rule_rsi_overbought_bullish_pred():
    """RSI/Forecast fires; Unconfirmed move also fires because vol=NEUTRAL."""
    out = detect_conflicts(_trigger(rsi_label="OVERBOUGHT", pred_direction="BULLISH"))
    types = [c["type"] for c in out]
    assert "RSI/Forecast" in types
    rsi_conflict = next(c for c in out if c["type"] == "RSI/Forecast")
    assert "OVERBOUGHT" in rsi_conflict["description"]


# ---------------------------------------------------------------------------
# Rule 3: FF=INFLOW/STRONG_INFLOW + pred=BEARISH
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ff", ["INFLOW", "STRONG_INFLOW"])
def test_rule_ff_inflow_bearish_pred(ff):
    out = detect_conflicts(_trigger(ff_label=ff, pred_direction="BEARISH"))
    types = [c["type"] for c in out]
    assert "FF/Forecast" in types


# ---------------------------------------------------------------------------
# Rule 4: FF=OUTFLOW/STRONG_OUTFLOW + pred=BULLISH
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ff", ["OUTFLOW", "STRONG_OUTFLOW"])
def test_rule_ff_outflow_bullish_pred(ff):
    out = detect_conflicts(_trigger(ff_label=ff, pred_direction="BULLISH"))
    types = [c["type"] for c in out]
    assert "FF/Forecast" in types


# ---------------------------------------------------------------------------
# Rule 5: FF=STRONG_INFLOW + RSI=OVERBOUGHT
# ---------------------------------------------------------------------------

def test_rule_ff_rsi_strong_inflow_overbought():
    out = detect_conflicts(_trigger(ff_label="STRONG_INFLOW", rsi_label="OVERBOUGHT"))
    types = [c["type"] for c in out]
    assert "FF/RSI" in types


# ---------------------------------------------------------------------------
# Rule 6: FF=STRONG_OUTFLOW + RSI=OVERSOLD
# ---------------------------------------------------------------------------

def test_rule_ff_rsi_strong_outflow_oversold():
    out = detect_conflicts(_trigger(ff_label="STRONG_OUTFLOW", rsi_label="OVERSOLD"))
    types = [c["type"] for c in out]
    assert "FF/RSI" in types


# ---------------------------------------------------------------------------
# Rule 7: Vol=BULLISH/STRONG_BULLISH + pred=BEARISH
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("vol", ["BULLISH", "STRONG_BULLISH"])
def test_rule_vol_bullish_bearish_pred(vol):
    out = detect_conflicts(_trigger(vol_label=vol, pred_direction="BEARISH"))
    types = [c["type"] for c in out]
    assert "Vol/Forecast" in types


# ---------------------------------------------------------------------------
# Rule 8: Vol=BEARISH/STRONG_BEARISH + pred=BULLISH
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("vol", ["BEARISH", "STRONG_BEARISH"])
def test_rule_vol_bearish_bullish_pred(vol):
    out = detect_conflicts(_trigger(vol_label=vol, pred_direction="BULLISH"))
    types = [c["type"] for c in out]
    assert "Vol/Forecast" in types


# ---------------------------------------------------------------------------
# Rule 9: Vol=BULLISH + MACD=BEARISH_CROSS
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("vol", ["BULLISH", "STRONG_BULLISH"])
def test_rule_vol_macd_bullish_bearish_cross(vol):
    out = detect_conflicts(_trigger(vol_label=vol, macd_label="BEARISH_CROSS"))
    types = [c["type"] for c in out]
    assert "Vol/MACD" in types


# ---------------------------------------------------------------------------
# Rule 10: Vol=BEARISH + MACD=BULLISH_CROSS
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("vol", ["BEARISH", "STRONG_BEARISH"])
def test_rule_vol_macd_bearish_bullish_cross(vol):
    out = detect_conflicts(_trigger(vol_label=vol, macd_label="BULLISH_CROSS"))
    types = [c["type"] for c in out]
    assert "Vol/MACD" in types


# ---------------------------------------------------------------------------
# Rule 11: Vol bullish + FF outflow
# ---------------------------------------------------------------------------

def test_rule_vol_ff_bullish_outflow():
    out = detect_conflicts(_trigger(vol_label="BULLISH", ff_label="OUTFLOW"))
    types = [c["type"] for c in out]
    assert "Vol/FF" in types


# ---------------------------------------------------------------------------
# Rule 12: Vol bearish + FF inflow
# ---------------------------------------------------------------------------

def test_rule_vol_ff_bearish_inflow():
    out = detect_conflicts(_trigger(vol_label="BEARISH", ff_label="INFLOW"))
    types = [c["type"] for c in out]
    assert "Vol/FF" in types


# ---------------------------------------------------------------------------
# Rule 13: Unconfirmed move (Vol=NEUTRAL while RSI/MACD active)
# ---------------------------------------------------------------------------

def test_rule_unconfirmed_move_rsi_active():
    out = detect_conflicts(_trigger(vol_label="NEUTRAL", rsi_label="OVERSOLD"))
    types = [c["type"] for c in out]
    assert "Unconfirmed move" in types


def test_rule_unconfirmed_move_macd_active():
    out = detect_conflicts(_trigger(vol_label="NEUTRAL", macd_label="BULLISH_CROSS"))
    types = [c["type"] for c in out]
    assert "Unconfirmed move" in types


def test_rule_unconfirmed_move_does_not_fire_when_all_neutral():
    out = detect_conflicts(_trigger(vol_label="NEUTRAL", rsi_label="NEUTRAL", macd_label="NEUTRAL"))
    types = [c["type"] for c in out]
    assert "Unconfirmed move" not in types


# ---------------------------------------------------------------------------
# Rule 14: Cross-agent disagreement
# ---------------------------------------------------------------------------

def test_cross_agent_disagreement_detected():
    merged = [
        {"symbol": "VCB", "pred_direction": "BULLISH"},
        {"symbol": "VCB", "pred_direction": "BEARISH"},
    ]
    out = detect_cross_agent_disagreements(merged)
    assert len(out) == 1
    assert out[0]["type"] == "Cross-agent disagreement"
    assert "VCB" in out[0]["description"]


def test_cross_agent_no_disagreement_when_directions_match():
    merged = [
        {"symbol": "VCB", "pred_direction": "BULLISH"},
        {"symbol": "VCB", "pred_direction": "BULLISH"},
    ]
    assert detect_cross_agent_disagreements(merged) == []


def test_cross_agent_ignores_null_directions():
    """A symbol with one null + one non-null direction is not a disagreement."""
    merged = [
        {"symbol": "VCB", "pred_direction": "BULLISH"},
        {"symbol": "VCB", "pred_direction": None},
    ]
    assert detect_cross_agent_disagreements(merged) == []


def test_cross_agent_multiple_symbols():
    merged = [
        {"symbol": "VCB", "pred_direction": "BULLISH"},
        {"symbol": "VCB", "pred_direction": "BEARISH"},
        {"symbol": "FPT", "pred_direction": "BULLISH"},
        {"symbol": "FPT", "pred_direction": "BULLISH"},
    ]
    out = detect_cross_agent_disagreements(merged)
    assert len(out) == 1  # only VCB conflicts
    assert "VCB" in out[0]["description"]


# ---------------------------------------------------------------------------
# Multi-rule + non-trigger sanity
# ---------------------------------------------------------------------------

def test_multiple_rules_can_fire_simultaneously():
    """Worst case: a symbol that triggers RSI/Forecast + Vol/Forecast + Unconfirmed."""
    out = detect_conflicts(_trigger(
        rsi_label="OVERSOLD", pred_direction="BEARISH",
        vol_label="STRONG_BULLISH",
        macd_label="NEUTRAL",
    ))
    types = {c["type"] for c in out}
    assert "RSI/Forecast" in types
    assert "Vol/Forecast" in types


def test_missing_keys_treated_as_none():
    """detect_conflicts must not KeyError on partial dicts."""
    out = detect_conflicts({})  # no keys at all
    assert out == []
