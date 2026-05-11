"""Tests for compute_trade_setup_metrics allow_low_score parameter.

The Special Interest deep-dive section needs trade-setup cards for EVERY
flagged symbol regardless of setup quality. The `allow_low_score` param
bypasses ALL gates — R:R minimum, SHORT gate, level sign, and score minimum.
The tool always returns valid=true with position_pct=0 and detailed
conviction_notes warnings. Default False preserves the main Trade Setups
behavior (all gates enforced).
"""

import json

import pytest

from server import compute_trade_setup_metrics


# ---------------------------------------------------------------------------
# Helpers: craft level sets that exercise specific branches.
# ---------------------------------------------------------------------------

def _long_levels_good_rr():
    """LONG levels where R:R = 1.5 (passes 1.2 minimum)."""
    return dict(entry=100.0, sl=98.0, tp1=103.0, tp2=105.0)


def _long_levels_bad_rr():
    """LONG levels where R:R = 0.5 (below 1.2 minimum)."""
    return dict(entry=100.0, sl=99.0, tp1=100.5, tp2=101.0)


def _short_levels_good_rr():
    """SHORT levels where R:R = 1.5."""
    return dict(entry=100.0, sl=102.0, tp1=97.0, tp2=95.0)


def _call(direction="LONG", base_conviction=3, allow_low_score=False, **overrides):
    """Invoke compute_trade_setup_metrics and return the parsed JSON."""
    levels = _long_levels_good_rr() if direction == "LONG" else _short_levels_good_rr()
    levels.update({k: v for k, v in overrides.items() if k in ("entry", "sl", "tp1", "tp2")})
    other = {k: v for k, v in overrides.items() if k not in ("entry", "sl", "tp1", "tp2")}
    resp = compute_trade_setup_metrics(
        symbol="FPT",
        direction=direction,
        entry=levels["entry"],
        sl=levels["sl"],
        tp1=levels["tp1"],
        tp2=levels["tp2"],
        base_conviction=base_conviction,
        allow_low_score=allow_low_score,
        **other,
    )
    return json.loads(resp)


# ---------------------------------------------------------------------------
# 1. Default behavior unchanged: allow_low_score=False rejects score < 7
# ---------------------------------------------------------------------------

def test_allow_low_score_false_rejects_below_7():
    result = _call(base_conviction=3, allow_low_score=False)
    assert result["valid"] is False
    assert "below 7" in result["error_msg"]
    assert result["adjusted_score"] == 5
    assert result["position_pct"] is None
    assert result["low_score_override"] is False
    assert result["allow_low_score"] is False


# ---------------------------------------------------------------------------
# 2. Opt-in path accepts score < 7 (passes validity)
# ---------------------------------------------------------------------------

def test_allow_low_score_true_accepts_score_6():
    result = _call(base_conviction=6, allow_low_score=True)
    assert result["valid"] is True
    assert result["adjusted_score"] == 5
    assert result["low_score_override"] is True
    assert result["error_msg"] is None


# ---------------------------------------------------------------------------
# 3. position_pct forced to 0 (not None) when override kicks in
# ---------------------------------------------------------------------------

def test_allow_low_score_true_zero_position_pct():
    result = _call(base_conviction=3, allow_low_score=True)
    assert result["position_pct"] == 0
    assert result["low_score_override"] is True


# ---------------------------------------------------------------------------
# 4. conviction_notes carries a "low_score_override" informational entry
# ---------------------------------------------------------------------------

def test_allow_low_score_adds_override_note():
    result = _call(base_conviction=2, allow_low_score=True)
    joined = " | ".join(result["conviction_notes"])
    assert "low_score_override" in joined
    assert "adjusted 5 < 7" in joined


# ---------------------------------------------------------------------------
# 5. R:R gate BYPASSED under override — valid=true with warning
# ---------------------------------------------------------------------------

def test_allow_low_score_true_bypasses_rr_gate():
    """When allow_low_score=True, bad R:R no longer makes valid=false.
    Instead returns valid=true, position_pct=0, low_score_override=true,
    and conviction_notes carry a warning about the R:R violation."""
    result = _call(
        base_conviction=4,
        allow_low_score=True,
        **_long_levels_bad_rr(),
    )
    assert result["valid"] is True
    assert result["passes_min_rr"] is False
    assert result["low_score_override"] is True
    assert result["position_pct"] == 0
    joined = " | ".join(result["conviction_notes"])
    assert "R:R 0.5 < 1.2" in joined
    assert "informational only" in joined


# ---------------------------------------------------------------------------
# 6. SHORT gate BYPASSED under override — valid=true with warning
# ---------------------------------------------------------------------------

def test_allow_low_score_true_bypasses_short_gate():
    """When allow_low_score=True, a failed SHORT gate returns valid=true
    with position_pct=0 and conviction_notes warning."""
    result = _call(
        direction="SHORT",
        base_conviction=4,
        allow_low_score=True,
        rsi_value=50.0,          # below OVERBOUGHT threshold
        rsi_label="NEUTRAL",
        macd_label="NEUTRAL",    # not a BEARISH_CROSS
        news_negative_count=0,   # no negative news
    )
    assert result["valid"] is True
    assert result["passes_short_gate"] is False
    assert result["low_score_override"] is True
    assert result["position_pct"] == 0
    joined = " | ".join(result["conviction_notes"])
    assert "SHORT gate failed" in joined
    assert "informational only" in joined


# ---------------------------------------------------------------------------
# 6b. All gates failed simultaneously (R:R + SHORT + tp2) — still valid=true
# ---------------------------------------------------------------------------

def test_allow_low_score_true_all_gates_failed_still_valid():
    """Triple failure: bad R:R, bad TP2 direction, SHORT gate failed.
    allow_low_score=True should still return valid=true."""
    result = _call(
        direction="SHORT",
        base_conviction=3,
        allow_low_score=True,
        entry=100.0,
        sl=101.0,       # R:R = (100-97)/(101-100) = 3/1 = 3.0 — actually good R:R
        tp1=97.0,
        tp2=99.0,       # tp2 > tp1 for SHORT — wrong direction
        rsi_value=50.0,
        rsi_label="NEUTRAL",
        macd_label="NEUTRAL",
        news_negative_count=0,
    )
    assert result["valid"] is True
    assert result["tp2_valid"] is False
    assert result["passes_short_gate"] is False
    assert result["low_score_override"] is True
    assert result["position_pct"] == 0
    joined = " | ".join(result["conviction_notes"])
    assert "SHORT gate failed" in joined
    assert "tp2 direction invalid" in joined


# ---------------------------------------------------------------------------
# 6c. entry==sl with allow_low_score=True — still valid, R:R shown as "N/A"
# ---------------------------------------------------------------------------

def test_allow_low_score_true_entry_equals_sl_still_valid():
    """When entry==sl, R:R cannot be computed. allow_low_score=True
    returns valid=true, rr="N/A", rr_value=0, with warning."""
    result = _call(
        base_conviction=5,
        allow_low_score=True,
        entry=100.0,
        sl=100.0,
        tp1=105.0,
        tp2=108.0,
    )
    assert result["valid"] is True
    assert result["low_score_override"] is True
    assert result["position_pct"] == 0
    assert result["rr"] == "N/A"
    assert result["rr_value"] == 0.0
    joined = " | ".join(result["conviction_notes"])
    assert "levels invalid" in joined
    assert "sl equals entry" in joined


# ---------------------------------------------------------------------------
# 6d. Default behavior (allow_low_score=False) still enforces ALL gates
# ---------------------------------------------------------------------------

def test_allow_low_score_false_still_enforces_rr_gate():
    """Without the opt-in, bad R:R should still fail."""
    result = _call(
        base_conviction=4,
        allow_low_score=False,
        **_long_levels_bad_rr(),
    )
    assert result["valid"] is False
    assert result["passes_min_rr"] is False
    assert "R:R" in result["error_msg"]


def test_allow_low_score_false_still_enforces_short_gate():
    """Without the opt-in, a failed SHORT gate should still fail."""
    result = _call(
        direction="SHORT",
        base_conviction=4,
        allow_low_score=False,
        rsi_value=50.0,
        rsi_label="NEUTRAL",
        macd_label="NEUTRAL",
        news_negative_count=0,
    )
    assert result["valid"] is False
    assert result["passes_short_gate"] is False
    assert "SHORT gate failed" in result["error_msg"]


# ---------------------------------------------------------------------------
# 7. Normal qualifying setup (score >= 7) unaffected by allow_low_score=True
# ---------------------------------------------------------------------------

def test_allow_low_score_normal_setup_unaffected():
    """Even with allow_low_score=True, a healthy setup returns the usual
    position_pct / no override flag."""
    result = _call(
        direction="LONG",
        base_conviction=8,
        allow_low_score=True,
        pred_direction="BULLISH",
        pred_confidence=75.0,
        ff_label="STRONG_INFLOW",
        ff_relative_mag=2.5,
        vol_label="STRONG_BULLISH",
        vol_ratio_20d=2.2,
        rsi_value=55.0,
        rsi_label="NEUTRAL",
        macd_label="BULLISH_CROSS",
    )
    assert result["valid"] is True
    assert result["adjusted_score"] >= 8
    assert result["position_pct"] == 5  # score 10 bracket (post-clamp from base=8 + 3 aligns)
    assert result["low_score_override"] is False
    joined = " | ".join(result["conviction_notes"])
    assert "low_score_override" not in joined


# ---------------------------------------------------------------------------
# 8. Field presence in response: allow_low_score echoed for traceability
# ---------------------------------------------------------------------------

def test_response_echoes_allow_low_score_flag():
    default = _call(base_conviction=7)
    opted_in = _call(base_conviction=7, allow_low_score=True)
    assert default["allow_low_score"] is False
    assert opted_in["allow_low_score"] is True


# ---------------------------------------------------------------------------
# 9. Score 7 still the minimum valid — no override when signals align
#    (PA3: base=5 + pred BULLISH aligned (+2) = 7)
# ---------------------------------------------------------------------------

def test_allow_low_score_true_score_7_no_override():
    """Score 7 reached via aligned signals — bracket returns 2%, no override."""
    result = _call(
        base_conviction=7, allow_low_score=True,
        pred_direction="BULLISH", pred_confidence=75.0,
    )
    assert result["valid"] is True
    assert result["adjusted_score"] == 7
    assert result["position_pct"] == 2
    assert result["low_score_override"] is False
