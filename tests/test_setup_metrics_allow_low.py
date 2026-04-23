"""Tests for compute_trade_setup_metrics allow_low_score parameter.

The Special Interest deep-dive section needs trade-setup cards even when
adjusted_score < 7 (below the position-bracket floor). The `allow_low_score`
param opens that path while preserving every other gate (R:R minimum, level
sign, SHORT gate) and the default False behavior.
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
    assert result["adjusted_score"] == 3
    assert result["position_pct"] is None
    assert result["low_score_override"] is False
    assert result["allow_low_score"] is False


# ---------------------------------------------------------------------------
# 2. Opt-in path accepts score < 7 (passes validity)
# ---------------------------------------------------------------------------

def test_allow_low_score_true_accepts_score_6():
    result = _call(base_conviction=6, allow_low_score=True)
    assert result["valid"] is True
    assert result["adjusted_score"] == 6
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
    assert "adjusted 2 < 7" in joined


# ---------------------------------------------------------------------------
# 5. R:R gate still enforced even under override
# ---------------------------------------------------------------------------

def test_allow_low_score_still_enforces_rr_gate():
    result = _call(
        base_conviction=4,
        allow_low_score=True,
        **_long_levels_bad_rr(),
    )
    assert result["valid"] is False
    assert result["passes_min_rr"] is False
    assert "R:R" in result["error_msg"]


# ---------------------------------------------------------------------------
# 6. SHORT gate still enforced even under override
# ---------------------------------------------------------------------------

def test_allow_low_score_still_enforces_short_gate():
    result = _call(
        direction="SHORT",
        base_conviction=4,
        allow_low_score=True,
        rsi_value=50.0,          # below OVERBOUGHT threshold
        rsi_label="NEUTRAL",
        macd_label="NEUTRAL",    # not a BEARISH_CROSS
        news_negative_count=0,   # no negative news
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
# 9. Score 7 is the NEW minimum valid -- allow_low_score=True should NOT override
# ---------------------------------------------------------------------------

def test_allow_low_score_true_score_7_no_override():
    """Score 7 is now the minimum valid -- bracket returns 2%, no low_score_override."""
    result = _call(base_conviction=7, allow_low_score=True)
    assert result["valid"] is True
    assert result["adjusted_score"] == 7
    assert result["position_pct"] == 2
    assert result["low_score_override"] is False
