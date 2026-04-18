"""Cleaning module — applies CHECK 2 + CHECK 3 fixes from v4.

Pure functions, no I/O. Reads validation issues from modules.validation
and applies the corresponding fixes (clamp, null, truncate, recompute).

Returns (cleaned_data, log) where:
- cleaned_data is a new dict with fixes applied (no mutation of input)
- log is {clamped: [...], nulled: [...], truncated: [...], recomputed: [...], errored: [...]}

Public:
- clean_symbol_data(data)  -> (cleaned, log)
- consensus_date(symbols)  -> (date, outliers)  for CHECK 4
- summarize_status(log)    -> "clean" | "fixed" | "errored"
"""

from __future__ import annotations

from collections import Counter
from typing import Optional

from modules.validation import (
    NUMERIC_RANGES,
    POSITIVE_REQUIRED_FIELDS,
    validate_symbol_data,
)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def clean_symbol_data(data: dict) -> tuple:
    """Apply all CHECK 2 + CHECK 3 fixes to a symbol's signal data.

    Args:
        data: dict matching the v4 SECTION 2 agent output schema.

    Returns:
        (cleaned, log) where log has lists for each fix kind.
        Use summarize_status(log) to derive validation_status.
    """
    cleaned = dict(data)  # shallow copy
    log: dict = {
        "clamped":    [],
        "nulled":     [],
        "truncated":  [],
        "recomputed": [],
        "errored":    [],
    }

    issues = validate_symbol_data(data)
    for issue in issues:
        field = issue["field"]
        kind = issue["kind"]
        before = issue["before"]
        after = issue["after"]

        log[kind].append(_format_log_entry(field, before, after, issue.get("detail")))

        if kind == "errored":
            # do not mutate value; just record
            continue

        cleaned[field] = after

    # ── Recompute pred_target_5d + pred_change_pct after forecast fix ───
    # Plan-agent edge case 1+10: truncate first, then index. Empty forecast
    # short-circuits to None.
    forecast = cleaned.get("pred_forecast_5d")
    new_target: Optional[float] = None
    if isinstance(forecast, list) and len(forecast) > 0:
        new_target = forecast[-1]

    old_target = data.get("pred_target_5d")
    if new_target != old_target:
        cleaned["pred_target_5d"] = new_target
        log["recomputed"].append(
            _format_log_entry("pred_target_5d", old_target, new_target, None)
        )

    # Re-validate the new pred_target_5d for >0 (it may have just changed)
    if new_target is not None:
        try:
            v = float(new_target)
            if v <= 0:
                log["errored"].append(
                    _format_log_entry(
                        "pred_target_5d", new_target, new_target,
                        "must be > 0 (recomputed)",
                    )
                )
        except (TypeError, ValueError):
            log["errored"].append(
                _format_log_entry(
                    "pred_target_5d", new_target, new_target,
                    "non-numeric (recomputed)",
                )
            )

    # Recompute pred_change_pct from the cleaned target + close
    close = cleaned.get("close")
    new_change_pct: Optional[float] = None
    if (
        new_target is not None
        and close is not None
        and not _is_errored(log, "close")
        and not _is_errored(log, "pred_target_5d")
    ):
        try:
            t = float(new_target)
            c = float(close)
            if c > 0:
                new_change_pct = round((t - c) / c * 100, 2)
        except (TypeError, ValueError):
            new_change_pct = None

    old_change_pct = data.get("pred_change_pct")
    if new_change_pct != old_change_pct:
        cleaned["pred_change_pct"] = new_change_pct
        log["recomputed"].append(
            _format_log_entry(
                "pred_change_pct", old_change_pct, new_change_pct, None
            )
        )

    return cleaned, log


def summarize_status(log: dict) -> str:
    """Map a cleaning log to a single status enum.

    Returns:
        "errored" if any errored entries
        "fixed"   if any clamped/nulled/truncated/recomputed entries
        "clean"   otherwise
    """
    if log.get("errored"):
        return "errored"
    if any(log.get(k) for k in ("clamped", "nulled", "truncated", "recomputed")):
        return "fixed"
    return "clean"


def consensus_date(symbol_list: list) -> tuple:
    """CHECK 4: find the consensus date across symbols and flag outliers.

    Args:
        symbol_list: list of dicts each with a 'date' field (str "YYYY-MM-DD").

    Returns:
        (consensus_date, outlier_symbols) where:
        - consensus_date is the date held by the majority (str), or None if empty input
        - outlier_symbols is the list of symbol names whose date != consensus

    Tie-breaker (Plan-agent edge case 7): later date wins (lexicographic on
    YYYY-MM-DD strings == chronological).
    """
    if not symbol_list:
        return None, []

    dates = [s.get("date") for s in symbol_list if s.get("date")]
    if not dates:
        return None, [s.get("symbol") for s in symbol_list if s.get("symbol")]

    counts = Counter(dates)
    max_count = max(counts.values())
    # Resolve ties by picking the lexicographically (chronologically) later date
    candidates = [d for d, c in counts.items() if c == max_count]
    consensus = max(candidates)

    outliers = [
        s.get("symbol") for s in symbol_list
        if s.get("symbol") and s.get("date") != consensus
    ]
    return consensus, outliers


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _format_log_entry(
    field: str, before, after, detail: Optional[str]
) -> str:
    """Compact human-readable log line."""
    base = f"{field}: {before!r} -> {after!r}"
    if detail:
        return f"{base} ({detail})"
    return base


def _is_errored(log: dict, field: str) -> bool:
    """True if log['errored'] mentions the given field."""
    prefix = f"{field}:"
    return any(entry.startswith(prefix) for entry in log.get("errored", []))


# Re-export numeric ranges for callers (e.g. server-side schema introspection)
__all__ = [
    "clean_symbol_data",
    "summarize_status",
    "consensus_date",
    "NUMERIC_RANGES",
    "POSITIVE_REQUIRED_FIELDS",
]
