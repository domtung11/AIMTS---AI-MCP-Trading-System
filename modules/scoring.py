"""Scoring module — composite dashboard score, R:R, conviction adjustments.

Pure functions, no I/O. Implements the v4 Section 3 scoring formula verbatim
plus trade setup metrics from v2 Step 9.

All inputs are dicts of signal data (see get_dashboard_bundle schema in
server.py). All outputs are dicts/tuples of numbers. No DB or HTTP calls.

Worked examples pinned in tests/test_scoring.py from v4 Section 3:
- VCB: 75.28 (4-way alignment, all components fire)
- MWG: 25.36 (no MACD cross, partial alignment)
- HPG: 26.00 (only RSI + MACD fire, pred is null)
- FPT: 36.53 (high pred but disagreement zeroes alignment)
"""

from __future__ import annotations

from typing import Optional

# ---------------------------------------------------------------------------
# Constants from v4 Section 3 / v2 Step 9
# ---------------------------------------------------------------------------

# Treat all of these as "no usable prediction" for the score-zeroing gate.
# Plan-agent F4: analyze_symbol returns "N/A" not None when no prediction row.
NULL_PRED_DIRS: frozenset = frozenset({None, "", "N/A", "NEUTRAL"})

# Score component caps
PRED_SCORE_CAP = 20
TOTAL_SCORE_CAP = 100

# Alignment scores by agreement count (per v4 Section 3 component E)
ALIGNMENT_SCORES: dict = {4: 15, 3: 12, 2: 8, 1: 4, 0: 0}

# R:R minimum threshold for valid trade setup (v2 Step 9)
MIN_ACCEPTABLE_RR = 1.2

# Position size brackets by conviction score (v2 Step 9, post-7/10 gate)
POSITION_PCT_BRACKETS: dict = {
    10: 5,
    9: 3, 8: 3,
    7: 2,
}

# Conviction adjustment thresholds (v2 Step 9)
PRED_ALIGN_CONF_THRESHOLD = 60
PRED_CONTRADICT_CONF_THRESHOLD = 70
FF_RELATIVE_MAG_THRESHOLD = 2.0
VOL_RATIO_THRESHOLD = 2.0


# ---------------------------------------------------------------------------
# Internal helpers (per-component scorers)
# ---------------------------------------------------------------------------

def _is_pred_neutral(pred_dir: Optional[str]) -> bool:
    """True if pred_dir signals 'no usable prediction' for score-zeroing."""
    return pred_dir in NULL_PRED_DIRS


def _compute_rsi_score(rsi_value: Optional[float]) -> float:
    """Component A: RSI extremity 0-25.

    Formula: abs(rsi_value - 50) * 0.5.
    None -> 0.0 (Plan-agent edge case 2).
    """
    if rsi_value is None:
        return 0.0
    return abs(rsi_value - 50) * 0.5


def _compute_macd_score(macd_label: Optional[str]) -> int:
    """Component B: MACD 0/10/15.
    
    Crossover events get 15, posture (BULLISH/BEARISH) gets 10.
    """
    if macd_label in ("BULLISH_CROSS", "BEARISH_CROSS"):
        return 15
    if macd_label in ("BULLISH", "BEARISH"):
        return 10
    return 0


def _compute_pred_score(
    pred_dir: Optional[str],
    pred_change_pct: Optional[float],
    pred_confidence: Optional[float],
    pred_range_low: Optional[float],
    pred_range_high: Optional[float],
    close: Optional[float],
) -> tuple:
    """Component C: prediction composite 0-20. Returns (total, breakdown_dict).

    C1 (0-10): confidence-weighted magnitude.
    C2 (0-5):  forecast precision (CI spread).
    C3 (0-5):  confidence floor.
    """
    breakdown = {"c1": 0.0, "c2": 0.0, "c3": 0.0}

    if (
        _is_pred_neutral(pred_dir)
        or pred_change_pct is None
        or pred_confidence is None
    ):
        return 0.0, breakdown

    # C1: confidence-weighted magnitude
    capped_move = min(abs(pred_change_pct), 5.0)
    breakdown["c1"] = capped_move * (pred_confidence / 100) * 2.0

    # C2: forecast precision (CI spread as % of close)
    if (
        pred_range_low is not None
        and pred_range_high is not None
        and close is not None
        and close > 0
    ):
        ci_spread_pct = (pred_range_high - pred_range_low) / close * 100
        breakdown["c2"] = min(max(0, 5 - ci_spread_pct * 0.5), 5)

    # C3: confidence floor
    breakdown["c3"] = pred_confidence * 0.05

    total = min(
        breakdown["c1"] + breakdown["c2"] + breakdown["c3"], PRED_SCORE_CAP
    )
    return total, breakdown


def _compute_ff_score(ff_label: Optional[str]) -> int:
    """Component D: foreign flow 0/8/15."""
    if ff_label is None or ff_label == "NEUTRAL":
        return 0
    if ff_label in ("STRONG_INFLOW", "STRONG_OUTFLOW"):
        return 15
    if ff_label in ("INFLOW", "OUTFLOW"):
        return 8
    return 0


def _compute_vol_score(vol_label: Optional[str]) -> int:
    """Component F: volume confirmation 0/5/10."""
    if vol_label is None or vol_label == "NEUTRAL":
        return 0
    if vol_label in ("STRONG_BULLISH", "STRONG_BEARISH"):
        return 10
    if vol_label in ("BULLISH", "BEARISH"):
        return 5
    return 0


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def compute_alignment(
    pred_dir: Optional[str],
    rsi_value: Optional[float],
    macd_label: Optional[str],
    ff_label: Optional[str],
    vol_label: Optional[str],
) -> tuple:
    """4-way alignment score + per-signal agreement detail.

    Per v4 Section 3 component E. Returns (score, detail_dict).
    Score: 4 agree=15, 3=12, 2=8, 1=4, 0=0.
    If pred_dir is null/NEUTRAL/N/A, returns (0, all-False).
    """
    detail = {
        "rsi_agrees": False,
        "macd_agrees": False,
        "ff_agrees": False,
        "vol_agrees": False,
        "agreements": 0,
    }

    if _is_pred_neutral(pred_dir):
        return 0, detail

    # rsi_value None guard (Plan-agent edge case 2)
    if rsi_value is not None:
        if pred_dir == "BULLISH" and rsi_value < 40:
            detail["rsi_agrees"] = True
        elif pred_dir == "BEARISH" and rsi_value > 60:
            detail["rsi_agrees"] = True

    if pred_dir == "BULLISH" and macd_label in ("BULLISH_CROSS", "BULLISH"):
        detail["macd_agrees"] = True
    elif pred_dir == "BEARISH" and macd_label in ("BEARISH_CROSS", "BEARISH"):
        detail["macd_agrees"] = True

    if pred_dir == "BULLISH" and ff_label in ("INFLOW", "STRONG_INFLOW"):
        detail["ff_agrees"] = True
    elif pred_dir == "BEARISH" and ff_label in ("OUTFLOW", "STRONG_OUTFLOW"):
        detail["ff_agrees"] = True

    if pred_dir == "BULLISH" and vol_label in ("BULLISH", "STRONG_BULLISH"):
        detail["vol_agrees"] = True
    elif pred_dir == "BEARISH" and vol_label in ("BEARISH", "STRONG_BEARISH"):
        detail["vol_agrees"] = True

    agreements = sum(
        [
            detail["rsi_agrees"],
            detail["macd_agrees"],
            detail["ff_agrees"],
            detail["vol_agrees"],
        ]
    )
    detail["agreements"] = agreements

    return ALIGNMENT_SCORES.get(agreements, 0), detail


def compute_score(signal_data: dict) -> dict:
    """Compute the full 0-100 composite score from a signal dict.

    Required keys (None acceptable for any of them):
        rsi_value, macd_label,
        pred_direction, pred_change_pct, pred_confidence,
        pred_range_low, pred_range_high, close,
        ff_label, vol_label

    Returns:
        {
          "rsi_score": float,
          "macd_score": int,
          "pred_score": float,
          "pred_score_breakdown": {"c1": float, "c2": float, "c3": float},
          "ff_score": int,
          "vol_score": int,
          "alignment_score": int,
          "alignment_detail": {...},
          "total": float (0-100, rounded to 2 decimals),
        }
    """
    rsi_value = signal_data.get("rsi_value")
    macd_label = signal_data.get("macd_label")
    pred_dir = signal_data.get("pred_direction")
    pred_change_pct = signal_data.get("pred_change_pct")
    pred_confidence = signal_data.get("pred_confidence")
    pred_range_low = signal_data.get("pred_range_low")
    pred_range_high = signal_data.get("pred_range_high")
    close = signal_data.get("close")
    ff_label = signal_data.get("ff_label")
    vol_label = signal_data.get("vol_label")

    rsi_score = _compute_rsi_score(rsi_value)
    macd_score = _compute_macd_score(macd_label)
    pred_score, pred_breakdown = _compute_pred_score(
        pred_dir, pred_change_pct, pred_confidence,
        pred_range_low, pred_range_high, close,
    )
    ff_score = _compute_ff_score(ff_label)
    vol_score = _compute_vol_score(vol_label)
    alignment_score, alignment_detail = compute_alignment(
        pred_dir, rsi_value, macd_label, ff_label, vol_label,
    )

    total = min(
        rsi_score
        + macd_score
        + pred_score
        + ff_score
        + vol_score
        + alignment_score,
        TOTAL_SCORE_CAP,
    )

    return {
        "rsi_score": round(rsi_score, 2),
        "macd_score": macd_score,
        "pred_score": round(pred_score, 2),
        "pred_score_breakdown": {
            "c1": round(pred_breakdown["c1"], 2),
            "c2": round(pred_breakdown["c2"], 2),
            "c3": round(pred_breakdown["c3"], 2),
        },
        "ff_score": ff_score,
        "vol_score": vol_score,
        "alignment_score": alignment_score,
        "alignment_detail": alignment_detail,
        "total": round(total, 2),
    }


def compute_rr(
    entry: float, sl: float, tp1: float, direction: str,
) -> tuple:
    """Compute risk-to-reward ratio for a trade setup.

    Returns:
        (valid, "1:X.X", rr_value, error_msg)
        - (True, "1:1.4", 1.4, None) on valid setup
        - (False, None, None, "<reason>") on invalid

    Single algebraic formula: abs(tp1 - entry) / abs(entry - sl).
    Same for both LONG/SHORT (sign handled by validity check).
    Plan-agent F5: never raises on entry==sl.
    """
    if direction not in ("LONG", "SHORT"):
        return False, None, None, f"unknown direction {direction!r}"

    if entry == sl:
        return False, None, None, "sl equals entry"

    if direction == "LONG":
        if not (sl < entry < tp1):
            return False, None, None, "LONG requires sl < entry < tp1"
    else:  # SHORT
        if not (tp1 < entry < sl):
            return False, None, None, "SHORT requires tp1 < entry < sl"

    rr_value = abs(tp1 - entry) / abs(entry - sl)
    rr_value_rounded = round(rr_value, 1)
    rr_str = f"1:{rr_value_rounded:.1f}"
    return True, rr_str, rr_value_rounded, None


def position_pct_for(score: int) -> Optional[int]:
    """Position size % from conviction score.

    Returns 5/3/2 for score 10/8-9/7. Returns None for score < 7
    (signals caller to discard the setup — edge-of-gate = smallest position).
    """
    return POSITION_PCT_BRACKETS.get(score)


def apply_conviction_adjustments(
    base_score: int,
    direction: str,
    pred_dir: Optional[str],
    pred_confidence: Optional[float],
    ff_label: Optional[str],
    ff_relative_mag: Optional[float],
    vol_label: Optional[str],
    vol_ratio_20d: Optional[float],
    rsi_label: Optional[str],
    macd_label: Optional[str],
) -> tuple:
    """Apply Pred / FF / Vol conviction deltas (PA3 formula).

    Score starts at a fixed 5 (not judgement-dependent base_score).
    Adjustments:
      +2 for STRONG signal aligned with direction (FF STRONG_*, Vol STRONG_*)
      +2 for TimesFM aligned with confidence > 60
      +1 for regular signal aligned with direction (FF INFLOW/OUTFLOW, Vol BULLISH/BEARISH)
      -1 for any signal contradicting trade direction
      -1 for TimesFM contradicting with confidence > 70

    Returns (adjusted_score, notes). Score clamped to [1, 10].
    Notes are short tags; Vietnamese tags kept in no-diacritic form.
    """
    score = 5
    notes: list = []

    # ── Pred adjustment ─────────────────────────────────────────────────
    pred_usable = (
        pred_dir is not None
        and pred_dir not in ("NEUTRAL", "N/A")
        and pred_confidence is not None
    )
    if pred_usable:
        aligned = (
            (pred_dir == "BULLISH" and direction == "LONG")
            or (pred_dir == "BEARISH" and direction == "SHORT")
        )
        contradicts = (
            (pred_dir == "BEARISH" and direction == "LONG")
            or (pred_dir == "BULLISH" and direction == "SHORT")
        )
        if aligned and pred_confidence > PRED_ALIGN_CONF_THRESHOLD:
            score += 2
            notes.append("TimesFM aligned (+2)")
        elif contradicts and pred_confidence > PRED_CONTRADICT_CONF_THRESHOLD:
            score -= 1
            notes.append("TimesFM contradicts (-1)")

    # ── FF adjustment ───────────────────────────────────────────────────
    if ff_label in ("INFLOW", "STRONG_INFLOW") and direction == "LONG":
        delta = 2 if ff_label == "STRONG_INFLOW" else 1
        score += delta
        notes.append(f"{ff_label} aligned (+{delta})")
    elif ff_label in ("OUTFLOW", "STRONG_OUTFLOW") and direction == "SHORT":
        delta = 2 if ff_label == "STRONG_OUTFLOW" else 1
        score += delta
        notes.append(f"{ff_label} aligned (+{delta})")
    # FF contradicts trade direction — penalty for any FF label, not just STRONG
    elif ff_label in ("OUTFLOW", "STRONG_OUTFLOW") and direction == "LONG":
        score -= 1
        notes.append(f"{ff_label} contradicts (-1)")
    elif ff_label in ("INFLOW", "STRONG_INFLOW") and direction == "SHORT":
        score -= 1
        notes.append(f"{ff_label} contradicts (-1)")

    if ff_relative_mag is not None and ff_relative_mag > FF_RELATIVE_MAG_THRESHOLD:
        notes.append("phien dot bien khoi ngoai")

    # ── Vol adjustment ──────────────────────────────────────────────────
    if vol_label in ("BULLISH", "STRONG_BULLISH") and direction == "LONG":
        delta = 2 if vol_label == "STRONG_BULLISH" else 1
        score += delta
        notes.append(f"{vol_label} aligned (+{delta})")
    elif vol_label in ("BEARISH", "STRONG_BEARISH") and direction == "SHORT":
        delta = 2 if vol_label == "STRONG_BEARISH" else 1
        score += delta
        notes.append(f"{vol_label} aligned (+{delta})")
    # Vol contradicts trade direction
    elif vol_label in ("BULLISH", "STRONG_BULLISH") and direction == "SHORT":
        score -= 1
        notes.append("Vol contradicts (-1)")
    elif vol_label in ("BEARISH", "STRONG_BEARISH") and direction == "LONG":
        score -= 1
        notes.append("Vol contradicts (-1)")

    # Vol = NEUTRAL while RSI/MACD non-NEUTRAL → unconfirmed move warning
    if vol_label == "NEUTRAL":
        rsi_active = rsi_label in ("OVERBOUGHT", "OVERSOLD")
        macd_active = macd_label in ("BULLISH_CROSS", "BEARISH_CROSS", "BULLISH", "BEARISH")
        if rsi_active or macd_active:
            notes.append("khoi luong chua xac nhan")

    # Vol explosion note
    if vol_ratio_20d is not None and vol_ratio_20d > VOL_RATIO_THRESHOLD:
        notes.append("khoi luong dot bien")

    # Clamp to [1, 10]
    score = max(1, min(10, score))

    return score, notes


def passes_short_gate(
    rsi_value: Optional[float],
    macd_label: Optional[str],
    news_negative_count: int,
) -> bool:
    """SHORT gate: RSI > 70 AND MACD BEARISH (/CROSS) AND >=1 NEGATIVE news.

    Plan-agent F6: news_negative_count is supplied by caller because sentiment
    is classified by Claude (POSITIVE/NEGATIVE/NEUTRAL is not in DB schema).
    """
    if rsi_value is None or rsi_value <= 70:
        return False
    if macd_label not in ("BEARISH_CROSS", "BEARISH"):
        return False
    if news_negative_count < 1:
        return False
    return True
