"""Validation module — pure validators for v4 CHECK 2 (enums) + CHECK 3 (numerics).

Pure functions, no I/O. Returns structured "issue" dicts so cleaning.py can act on them.
Splitting validate vs. clean keeps tests focused: validators tested with
parametrize, cleaners tested with input/output fixtures.
"""

from __future__ import annotations

from typing import Optional


# ---------------------------------------------------------------------------
# Allowed enum values (from v4 Section 4 CHECK 2)
# ---------------------------------------------------------------------------

VALID_RSI_LABELS = frozenset({"OVERSOLD", "NEUTRAL", "OVERBOUGHT"})
VALID_MACD_LABELS = frozenset({"BULLISH_CROSS", "BEARISH_CROSS", "NEUTRAL"})
VALID_PRED_DIRECTIONS = frozenset({"BULLISH", "BEARISH", "NEUTRAL"})
VALID_FF_LABELS = frozenset(
    {"STRONG_INFLOW", "INFLOW", "OUTFLOW", "STRONG_OUTFLOW", "NEUTRAL"}
)
VALID_VOL_LABELS = frozenset(
    {"STRONG_BULLISH", "BULLISH", "NEUTRAL", "BEARISH", "STRONG_BEARISH"}
)


# ---------------------------------------------------------------------------
# Numeric ranges (from v4 Section 4 CHECK 3)
# ---------------------------------------------------------------------------

NUMERIC_RANGES: dict = {
    "rsi_value":      (0.0, 100.0),
    "pred_confidence": (0.0, 100.0),
    "ff_room_pct":    (0.0, 100.0),
    "ff_foreign_pct": (0.0, 100.0),
    "ff_relative_mag": (0.0, float("inf")),
    "vol_ratio_20d":  (0.0, 50.0),
    "vol_ratio_10d":  (0.0, 50.0),
    "vol_change_pct": (-50.0, 50.0),
}

# Fields that must be > 0 if not None (mark error otherwise, do not clamp)
POSITIVE_REQUIRED_FIELDS = ("close", "pred_target_5d")

# Forecast array length requirement
FORECAST_REQUIRED_LENGTH = 5


# ---------------------------------------------------------------------------
# Issue builders
# ---------------------------------------------------------------------------

def _issue(
    field: str, kind: str, before, after, detail: Optional[str] = None
) -> dict:
    """Build an issue dict for the cleaning log."""
    out = {"field": field, "kind": kind, "before": before, "after": after}
    if detail is not None:
        out["detail"] = detail
    return out


# ---------------------------------------------------------------------------
# Per-field validators (return issue if invalid, else None)
# ---------------------------------------------------------------------------

def validate_enum(
    field: str, value, allowed: frozenset, allow_none: bool = True
) -> Optional[dict]:
    """Generic enum validator.

    Returns an issue dict if value is not in allowed set (and not None when allowed).
    """
    if value is None and allow_none:
        return None
    if value in allowed:
        return None
    return _issue(field, "nulled", value, None, f"not in {sorted(allowed)}")


def validate_integer(field: str, value, allow_none: bool = True) -> Optional[dict]:
    """Integer validator. None or bool-as-int handled per v4 CHECK 2 streak rules."""
    if value is None and allow_none:
        return None
    # Python's bool is a subclass of int — exclude it explicitly
    if isinstance(value, bool):
        return _issue(field, "nulled", value, None, "bool is not integer")
    if isinstance(value, int):
        return None
    return _issue(field, "nulled", value, None, "not integer")


def validate_numeric_range(field: str, value) -> Optional[dict]:
    """Range validator with clamp action. Returns issue if clamping is needed."""
    if value is None or field not in NUMERIC_RANGES:
        return None
    lo, hi = NUMERIC_RANGES[field]
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None  # non-numeric handled elsewhere (or just left)
    if v < lo:
        return _issue(field, "clamped", value, lo, f"below {lo}")
    if v > hi:
        return _issue(field, "clamped", value, hi, f"above {hi}")
    return None


def validate_positive(field: str, value) -> Optional[dict]:
    """Positive-required validator (close, pred_target_5d).

    Returns 'errored' issue if value is not None and <= 0.
    """
    if value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return _issue(field, "errored", value, value, "non-numeric")
    if v <= 0:
        return _issue(field, "errored", value, value, "must be > 0")
    return None


def validate_forecast_length(value) -> Optional[dict]:
    """pred_forecast_5d length check.

    Per v4 CHECK 2: must have exactly FORECAST_REQUIRED_LENGTH elements.
    Longer -> truncate to first 5. Shorter -> set to null.
    """
    if value is None:
        return None
    if not isinstance(value, list):
        return _issue("pred_forecast_5d", "nulled", value, None, "not a list")

    n = len(value)
    if n == FORECAST_REQUIRED_LENGTH:
        return None
    if n > FORECAST_REQUIRED_LENGTH:
        # Plan-agent edge case 1: truncate FIRST, then index for pred_target_5d
        truncated = value[:FORECAST_REQUIRED_LENGTH]
        return _issue(
            "pred_forecast_5d", "truncated", value, truncated,
            f"length {n} -> {FORECAST_REQUIRED_LENGTH}",
        )
    # n < FORECAST_REQUIRED_LENGTH: set to null
    return _issue(
        "pred_forecast_5d", "nulled", value, None,
        f"length {n} < {FORECAST_REQUIRED_LENGTH}",
    )


# ---------------------------------------------------------------------------
# Top-level orchestrator (returns all issues, applies no fixes)
# ---------------------------------------------------------------------------

def validate_symbol_data(data: dict) -> list:
    """Run all per-field validators and return a flat list of issues.

    Does NOT mutate data. Use cleaning.clean_symbol_data() to apply fixes.
    """
    issues: list = []

    # Enum validators
    enum_checks = (
        ("rsi_label",      VALID_RSI_LABELS),
        ("macd_label",     VALID_MACD_LABELS),
        ("pred_direction", VALID_PRED_DIRECTIONS),
        ("ff_label",       VALID_FF_LABELS),
        ("vol_label",      VALID_VOL_LABELS),
    )
    for field, allowed in enum_checks:
        i = validate_enum(field, data.get(field), allowed)
        if i is not None:
            issues.append(i)

    # Integer validators
    for field in ("ff_streak", "vol_streak"):
        i = validate_integer(field, data.get(field))
        if i is not None:
            issues.append(i)

    # Numeric range validators
    for field in NUMERIC_RANGES:
        i = validate_numeric_range(field, data.get(field))
        if i is not None:
            issues.append(i)

    # Positive-required validators
    for field in POSITIVE_REQUIRED_FIELDS:
        i = validate_positive(field, data.get(field))
        if i is not None:
            issues.append(i)

    # Forecast length validator
    i = validate_forecast_length(data.get("pred_forecast_5d"))
    if i is not None:
        issues.append(i)

    return issues
