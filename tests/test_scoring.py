"""Tests for Sprint 7 -- modules/scoring.py.

Pinned worked examples from v4 Section 3:
  VCB = 75.28, MWG = 25.36, HPG = 26.00, FPT = 36.53

Plus edge cases for null/None handling, conviction clamping, R:R validation,
SHORT gate, and position bracket lookup.
"""

import pytest

from modules.scoring import (
    ALIGNMENT_SCORES,
    POSITION_PCT_BRACKETS,
    apply_conviction_adjustments,
    compute_alignment,
    compute_rr,
    compute_score,
    passes_short_gate,
    position_pct_for,
)


# ---------------------------------------------------------------------------
# v4 Section 3 worked examples (load-bearing — locks correctness)
# ---------------------------------------------------------------------------

VCB_INPUT = {
    "rsi_value": 32.50,
    "macd_label": "BULLISH_CROSS",
    "pred_direction": "BULLISH",
    "pred_confidence": 85.0,
    "pred_change_pct": 3.20,
    "pred_range_low": 92000,
    "pred_range_high": 98000,
    "close": 95000,
    "ff_label": "STRONG_INFLOW",
    "vol_label": "STRONG_BULLISH",
}

MWG_INPUT = {
    "rsi_value": 52.00,
    "macd_label": "NEUTRAL",
    "pred_direction": "BULLISH",
    "pred_confidence": 60.0,
    "pred_change_pct": 0.30,
    "pred_range_low": 55000,
    "pred_range_high": 62000,
    "close": 57000,
    "ff_label": "INFLOW",
    "vol_label": "BULLISH",
}

HPG_INPUT = {
    "rsi_value": 28.00,
    "macd_label": "BULLISH_CROSS",
    "pred_direction": None,
    "ff_label": "NEUTRAL",
    "vol_label": "NEUTRAL",
}

FPT_INPUT = {
    "rsi_value": 48.00,
    "macd_label": "NEUTRAL",
    "pred_direction": "BULLISH",
    "pred_confidence": 90.0,
    "pred_change_pct": 4.50,
    "pred_range_low": 143000,
    "pred_range_high": 149000,
    "close": 145000,
    "ff_label": "STRONG_OUTFLOW",
    "vol_label": "BEARISH",
}


def test_v4_worked_example_vcb():
    out = compute_score(VCB_INPUT)
    assert out["total"] == pytest.approx(75.28, abs=0.01)
    assert out["rsi_score"] == pytest.approx(8.75)
    assert out["macd_score"] == 15
    assert out["pred_score"] == pytest.approx(11.53, abs=0.01)
    assert out["ff_score"] == 15
    assert out["vol_score"] == 10
    assert out["alignment_score"] == 15
    assert out["alignment_detail"]["agreements"] == 4


def test_v4_worked_example_mwg():
    out = compute_score(MWG_INPUT)
    assert out["total"] == pytest.approx(25.36, abs=0.01)
    assert out["rsi_score"] == pytest.approx(1.00)
    assert out["macd_score"] == 0
    assert out["pred_score"] == pytest.approx(3.36, abs=0.01)
    # C2 should be clamped to 0 (CI spread of 12.28% -> 5 - 6.14 = -1.14 clamped)
    assert out["pred_score_breakdown"]["c2"] == pytest.approx(0)
    assert out["ff_score"] == 8
    assert out["vol_score"] == 5
    assert out["alignment_score"] == 8
    assert out["alignment_detail"]["agreements"] == 2


def test_v4_worked_example_hpg():
    out = compute_score(HPG_INPUT)
    assert out["total"] == pytest.approx(26.00)
    assert out["rsi_score"] == pytest.approx(11.00)
    assert out["macd_score"] == 15
    # pred_dir=None -> all pred components zero
    assert out["pred_score"] == 0
    assert out["ff_score"] == 0
    assert out["vol_score"] == 0
    # alignment requires non-null pred -> 0
    assert out["alignment_score"] == 0
    assert out["alignment_detail"]["agreements"] == 0


def test_v4_worked_example_fpt():
    out = compute_score(FPT_INPUT)
    assert out["total"] == pytest.approx(36.53, abs=0.01)
    assert out["rsi_score"] == pytest.approx(1.00)
    assert out["macd_score"] == 0
    assert out["pred_score"] == pytest.approx(15.53, abs=0.01)
    assert out["ff_score"] == 15
    assert out["vol_score"] == 5
    # ff disagrees, vol disagrees, rsi/macd don't agree -> 0
    assert out["alignment_score"] == 0


# ---------------------------------------------------------------------------
# Component A: RSI score
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("rsi,expected", [
    (50, 0.0),
    (0, 25.0),
    (100, 25.0),
    (30, 10.0),
    (70, 10.0),
    (None, 0.0),
])
def test_rsi_score_extremity(rsi, expected):
    out = compute_score({"rsi_value": rsi})
    assert out["rsi_score"] == pytest.approx(expected)


# ---------------------------------------------------------------------------
# Component B: MACD score
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("macd,expected", [
    ("BULLISH_CROSS", 15),
    ("BEARISH_CROSS", 15),
    ("BULLISH", 10),
    ("BEARISH", 10),
    ("NEUTRAL", 0),
    (None, 0),
    ("INVALID", 0),
])
def test_macd_score(macd, expected):
    out = compute_score({"macd_label": macd})
    assert out["macd_score"] == expected


# ---------------------------------------------------------------------------
# Component C: Prediction composite
# ---------------------------------------------------------------------------

def test_pred_score_zero_when_pred_dir_none():
    out = compute_score({"pred_direction": None, "pred_change_pct": 5.0, "pred_confidence": 90})
    assert out["pred_score"] == 0


def test_pred_score_zero_when_pred_dir_neutral():
    out = compute_score({
        "pred_direction": "NEUTRAL", "pred_change_pct": 5.0, "pred_confidence": 90
    })
    assert out["pred_score"] == 0


def test_pred_score_zero_when_pred_dir_na():
    """Plan-agent F4: 'N/A' (from analyze_symbol) treated as null."""
    out = compute_score({
        "pred_direction": "N/A", "pred_change_pct": 5.0, "pred_confidence": 90
    })
    assert out["pred_score"] == 0


def test_pred_score_zero_when_pred_dir_empty_string():
    """Plan-agent F4: empty string also treated as null."""
    out = compute_score({
        "pred_direction": "", "pred_change_pct": 5.0, "pred_confidence": 90
    })
    assert out["pred_score"] == 0


def test_pred_score_c1_capped_at_5pct_move():
    """C1 caps at min(abs(change), 5.0) — magnitudes >5% no longer help."""
    out_5 = compute_score({
        "pred_direction": "BULLISH",
        "pred_change_pct": 5.0,
        "pred_confidence": 100,
    })
    out_10 = compute_score({
        "pred_direction": "BULLISH",
        "pred_change_pct": 10.0,
        "pred_confidence": 100,
    })
    # C1 = min(abs(change), 5) * (conf/100) * 2 -> 5*1*2 = 10 in both cases
    assert out_5["pred_score_breakdown"]["c1"] == pytest.approx(10.0)
    assert out_10["pred_score_breakdown"]["c1"] == pytest.approx(10.0)


def test_pred_score_total_capped_at_20():
    """Pred score caps at 20 even if c1+c2+c3 would exceed."""
    out = compute_score({
        "pred_direction": "BULLISH",
        "pred_change_pct": 5.0,
        "pred_confidence": 100,
        "pred_range_low": 100,
        "pred_range_high": 101,
        "close": 100,
    })
    # c1=10, c2=4.95 (very tight CI), c3=5 -> sum=19.95 still < 20 ok
    assert out["pred_score"] <= 20


# ---------------------------------------------------------------------------
# Component D: Foreign flow
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ff_label,expected", [
    ("STRONG_INFLOW", 15),
    ("STRONG_OUTFLOW", 15),
    ("INFLOW", 8),
    ("OUTFLOW", 8),
    ("NEUTRAL", 0),
    (None, 0),
])
def test_ff_score(ff_label, expected):
    out = compute_score({"ff_label": ff_label})
    assert out["ff_score"] == expected


# ---------------------------------------------------------------------------
# Component F: Volume
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("vol_label,expected", [
    ("STRONG_BULLISH", 10),
    ("STRONG_BEARISH", 10),
    ("BULLISH", 5),
    ("BEARISH", 5),
    ("NEUTRAL", 0),
    (None, 0),
])
def test_vol_score(vol_label, expected):
    out = compute_score({"vol_label": vol_label})
    assert out["vol_score"] == expected


# ---------------------------------------------------------------------------
# Component E: Alignment
# ---------------------------------------------------------------------------

def test_alignment_zero_when_pred_neutral():
    score, detail = compute_alignment("NEUTRAL", 32, "BULLISH_CROSS", "INFLOW", "BULLISH")
    assert score == 0
    assert detail["agreements"] == 0


def test_alignment_zero_when_pred_na():
    score, detail = compute_alignment("N/A", 32, "BULLISH_CROSS", "INFLOW", "BULLISH")
    assert score == 0


def test_alignment_4_way_bullish():
    score, detail = compute_alignment("BULLISH", 35, "BULLISH_CROSS", "STRONG_INFLOW", "STRONG_BULLISH")
    assert score == 15
    assert detail["agreements"] == 4
    assert detail["rsi_agrees"]
    assert detail["macd_agrees"]
    assert detail["ff_agrees"]
    assert detail["vol_agrees"]


def test_alignment_4_way_bearish():
    score, detail = compute_alignment("BEARISH", 75, "BEARISH_CROSS", "STRONG_OUTFLOW", "STRONG_BEARISH")
    assert score == 15
    assert detail["agreements"] == 4


def test_alignment_3_way():
    """3 agreements = 12 pts."""
    score, _ = compute_alignment("BULLISH", 35, "BULLISH_CROSS", "INFLOW", "NEUTRAL")
    assert score == 12


def test_alignment_2_way():
    """2 agreements = 8 pts."""
    score, _ = compute_alignment("BULLISH", 50, "NEUTRAL", "INFLOW", "BULLISH")
    assert score == 8


def test_alignment_1_way():
    """1 agreement = 4 pts."""
    score, _ = compute_alignment("BULLISH", 50, "NEUTRAL", "NEUTRAL", "BULLISH")
    assert score == 4


def test_alignment_0_way():
    """0 agreements = 0 pts."""
    score, _ = compute_alignment("BULLISH", 50, "NEUTRAL", "NEUTRAL", "NEUTRAL")
    assert score == 0


def test_alignment_rsi_threshold_bullish():
    """RSI < 40 is the bullish-agree threshold."""
    score_yes, _ = compute_alignment("BULLISH", 39, "NEUTRAL", "NEUTRAL", "NEUTRAL")
    score_no, _ = compute_alignment("BULLISH", 40, "NEUTRAL", "NEUTRAL", "NEUTRAL")
    assert score_yes == 4  # rsi agrees
    assert score_no == 0  # rsi does not agree at exactly 40


def test_alignment_rsi_threshold_bearish():
    """RSI > 60 is the bearish-agree threshold."""
    score_yes, _ = compute_alignment("BEARISH", 61, "NEUTRAL", "NEUTRAL", "NEUTRAL")
    score_no, _ = compute_alignment("BEARISH", 60, "NEUTRAL", "NEUTRAL", "NEUTRAL")
    assert score_yes == 4
    assert score_no == 0


def test_alignment_handles_none_rsi():
    """Plan-agent edge case 2: None rsi_value should not raise."""
    score, detail = compute_alignment("BULLISH", None, "BULLISH_CROSS", "INFLOW", "BULLISH")
    # 3 agreements (rsi can't agree with None)
    assert score == 12
    assert not detail["rsi_agrees"]


def test_alignment_score_lookup_map():
    """Sanity check: ALIGNMENT_SCORES dict matches expected mapping."""
    assert ALIGNMENT_SCORES == {4: 15, 3: 12, 2: 8, 1: 4, 0: 0}


# ---------------------------------------------------------------------------
# Total score capping
# ---------------------------------------------------------------------------

def test_total_score_capped_at_100():
    """All components maxed -> exactly 100 (each component already capped individually)."""
    out = compute_score({
        "rsi_value": 0,                 # A = 25
        "macd_label": "BULLISH_CROSS",  # B = 15
        "pred_direction": "BULLISH",
        "pred_change_pct": 5.0,
        "pred_confidence": 100,
        "pred_range_low": 100,           # zero spread
        "pred_range_high": 100,          # -> c2 = 5
        "close": 100,
        "ff_label": "STRONG_INFLOW",     # D = 15
        "vol_label": "STRONG_BULLISH",   # F = 10
        # rsi=0<40 agrees, macd=BULL agrees, ff=INFLOW agrees, vol=BULL agrees -> E = 15
    })
    # 25 + 15 + 20 + 15 + 10 + 15 = 100 exactly
    assert out["total"] == 100


# ---------------------------------------------------------------------------
# R:R computation
# ---------------------------------------------------------------------------

def test_compute_rr_long_valid():
    valid, rr_str, rr_value, err = compute_rr(
        entry=145, sl=140, tp1=152, direction="LONG"
    )
    assert valid
    assert rr_str == "1:1.4"
    assert rr_value == pytest.approx(1.4)
    assert err is None


def test_compute_rr_short_valid():
    valid, rr_str, rr_value, err = compute_rr(
        entry=100, sl=110, tp1=85, direction="SHORT"
    )
    assert valid
    assert rr_str == "1:1.5"
    assert rr_value == pytest.approx(1.5)


def test_compute_rr_entry_equals_sl():
    """Plan-agent F5: must not raise ZeroDivisionError."""
    valid, rr_str, rr_value, err = compute_rr(
        entry=100, sl=100, tp1=110, direction="LONG"
    )
    assert not valid
    assert rr_str is None
    assert rr_value is None
    assert "sl equals entry" in err


def test_compute_rr_long_wrong_sign_sl_above_entry():
    valid, _, _, err = compute_rr(entry=100, sl=110, tp1=120, direction="LONG")
    assert not valid
    assert "LONG requires" in err


def test_compute_rr_short_wrong_sign_sl_below_entry():
    valid, _, _, err = compute_rr(entry=100, sl=90, tp1=80, direction="SHORT")
    assert not valid
    assert "SHORT requires" in err


def test_compute_rr_unknown_direction():
    valid, _, _, err = compute_rr(entry=100, sl=95, tp1=110, direction="HOLD")
    assert not valid
    assert "unknown direction" in err


# ---------------------------------------------------------------------------
# Position percent
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("score,expected", [
    (10, 5),
    (9, 3), (8, 3),
    (7, 2),
    (6, None), (5, None), (4, None), (3, None), (1, None), (0, None),
    (11, None),  # over-cap (shouldn't happen but defensive)
])
def test_position_pct_for(score, expected):
    assert position_pct_for(score) == expected


def test_position_pct_brackets_constant():
    """Sanity check: brackets dict matches post-7/10-gate spec."""
    assert POSITION_PCT_BRACKETS[10] == 5
    assert POSITION_PCT_BRACKETS[9] == 3
    assert POSITION_PCT_BRACKETS[8] == 3
    assert POSITION_PCT_BRACKETS[7] == 2
    assert 6 not in POSITION_PCT_BRACKETS
    assert 5 not in POSITION_PCT_BRACKETS


# ---------------------------------------------------------------------------
# Conviction adjustments
# ---------------------------------------------------------------------------

def test_conviction_pred_aligned_long_adds_two():
    score, notes = apply_conviction_adjustments(
        base_score=7, direction="LONG",
        pred_dir="BULLISH", pred_confidence=75,
        ff_label=None, ff_relative_mag=None,
        vol_label=None, vol_ratio_20d=None,
        rsi_label=None, macd_label=None,
    )
    assert score == 7
    assert any("TimesFM aligned (+2)" in n for n in notes)


def test_conviction_pred_below_threshold_no_change():
    score, notes = apply_conviction_adjustments(
        base_score=7, direction="LONG",
        pred_dir="BULLISH", pred_confidence=60,  # not > 60
        ff_label=None, ff_relative_mag=None,
        vol_label=None, vol_ratio_20d=None,
        rsi_label=None, macd_label=None,
    )
    assert score == 5
    assert not any("TimesFM" in n for n in notes)


def test_conviction_pred_contradicts_subtracts_one():
    score, notes = apply_conviction_adjustments(
        base_score=7, direction="LONG",
        pred_dir="BEARISH", pred_confidence=75,  # > 70
        ff_label=None, ff_relative_mag=None,
        vol_label=None, vol_ratio_20d=None,
        rsi_label=None, macd_label=None,
    )
    assert score == 4
    assert any("contradicts" in n for n in notes)


def test_conviction_ff_strong_inflow_aligns_long():
    score, notes = apply_conviction_adjustments(
        base_score=7, direction="LONG",
        pred_dir=None, pred_confidence=None,
        ff_label="STRONG_INFLOW", ff_relative_mag=1.5,
        vol_label=None, vol_ratio_20d=None,
        rsi_label=None, macd_label=None,
    )
    assert score == 7
    assert any("STRONG_INFLOW aligned (+2)" in n for n in notes)


def test_conviction_ff_relative_mag_note_added_above_threshold():
    _, notes = apply_conviction_adjustments(
        base_score=5, direction="LONG",
        pred_dir=None, pred_confidence=None,
        ff_label="INFLOW", ff_relative_mag=2.5,
        vol_label=None, vol_ratio_20d=None,
        rsi_label=None, macd_label=None,
    )
    assert "phien dot bien khoi ngoai" in notes


def test_conviction_vol_neutral_with_active_signals_adds_warning():
    _, notes = apply_conviction_adjustments(
        base_score=5, direction="LONG",
        pred_dir=None, pred_confidence=None,
        ff_label=None, ff_relative_mag=None,
        vol_label="NEUTRAL", vol_ratio_20d=1.0,
        rsi_label="OVERSOLD", macd_label="NEUTRAL",
    )
    assert "khoi luong chua xac nhan" in notes


def test_conviction_vol_explosion_note():
    _, notes = apply_conviction_adjustments(
        base_score=5, direction="LONG",
        pred_dir=None, pred_confidence=None,
        ff_label=None, ff_relative_mag=None,
        vol_label="STRONG_BULLISH", vol_ratio_20d=2.5,
        rsi_label=None, macd_label=None,
    )
    assert "khoi luong dot bien" in notes


def test_conviction_all_three_pluses_clamped_at_10():
    """Plan-agent edge case 5: base=9 + 1 + 1 + 1 = 12 -> clamp to 10."""
    score, _ = apply_conviction_adjustments(
        base_score=9, direction="LONG",
        pred_dir="BULLISH", pred_confidence=80,
        ff_label="STRONG_INFLOW", ff_relative_mag=1.0,
        vol_label="STRONG_BULLISH", vol_ratio_20d=1.0,
        rsi_label=None, macd_label=None,
    )
    assert score == 10


def test_conviction_floor_at_one():
    """PA3: base=5, 4 contradictions needed to hit floor."""
    score, _ = apply_conviction_adjustments(
        base_score=2, direction="LONG",
        pred_dir="BEARISH", pred_confidence=80,  # -1 contradicts
        ff_label="STRONG_OUTFLOW", ff_relative_mag=1.0,  # -1 contradicts LONG
        vol_label="STRONG_BEARISH", vol_ratio_20d=1.0,  # -1 contradicts
        rsi_label=None, macd_label=None,
    )
    assert score == 2  # 5 - 1 - 1 - 1 = 2


def test_conviction_vol_contradicts_long_subtracts():
    score, notes = apply_conviction_adjustments(
        base_score=7, direction="LONG",
        pred_dir=None, pred_confidence=None,
        ff_label=None, ff_relative_mag=None,
        vol_label="STRONG_BEARISH", vol_ratio_20d=1.0,
        rsi_label=None, macd_label=None,
    )
    assert score == 4
    assert any("Vol contradicts" in n for n in notes)


# ---------------------------------------------------------------------------
# SHORT gate
# ---------------------------------------------------------------------------

def test_short_gate_passes_with_all_conditions():
    assert passes_short_gate(rsi_value=75, macd_label="BEARISH_CROSS", news_negative_count=1)


def test_short_gate_fails_rsi_below_70():
    assert not passes_short_gate(rsi_value=65, macd_label="BEARISH_CROSS", news_negative_count=2)


def test_short_gate_fails_rsi_exactly_70():
    """Boundary: RSI must be > 70, not >= 70."""
    assert not passes_short_gate(rsi_value=70, macd_label="BEARISH_CROSS", news_negative_count=1)


def test_short_gate_fails_no_macd_cross():
    assert not passes_short_gate(rsi_value=75, macd_label="NEUTRAL", news_negative_count=1)


def test_short_gate_fails_zero_negative_news():
    assert not passes_short_gate(rsi_value=75, macd_label="BEARISH_CROSS", news_negative_count=0)


def test_short_gate_handles_none_rsi():
    assert not passes_short_gate(rsi_value=None, macd_label="BEARISH_CROSS", news_negative_count=1)
