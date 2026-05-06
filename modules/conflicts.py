"""Conflict detection module — implements all 14 CHECK 5 rules from v4.

Pure functions, no I/O. Each rule fires independently and returns a dict
describing the conflict. Conflicts are non-blocking (logged only) per v4.

Rules 1-13 are detected per-symbol (single signal_data dict).
Rule 14 (cross-agent direction disagreement) requires multiple agent
outputs and lives in modules/orchestration.py.
"""

from __future__ import annotations


# ---------------------------------------------------------------------------
# Rule helpers — each returns a conflict dict if triggered, else None
# ---------------------------------------------------------------------------

def _make(conflict_type: str, description: str) -> dict:
    """Build a conflict dict with a fixed shape."""
    return {
        "type": conflict_type,
        "description": description,
        "severity": "warning",
    }


def _rsi_forecast_oversold_bearish(d: dict):
    if d.get("rsi_label") == "OVERSOLD" and d.get("pred_direction") == "BEARISH":
        return _make(
            "RSI/Forecast",
            "RSI=OVERSOLD but TimesFM predicts BEARISH",
        )
    return None


def _rsi_forecast_overbought_bullish(d: dict):
    if d.get("rsi_label") == "OVERBOUGHT" and d.get("pred_direction") == "BULLISH":
        return _make(
            "RSI/Forecast",
            "RSI=OVERBOUGHT but TimesFM predicts BULLISH",
        )
    return None


def _ff_forecast_inflow_bearish(d: dict):
    if d.get("ff_label") in ("STRONG_INFLOW", "INFLOW") and d.get(
        "pred_direction"
    ) == "BEARISH":
        return _make(
            "FF/Forecast",
            f"FF={d.get('ff_label')} but TimesFM predicts BEARISH",
        )
    return None


def _ff_forecast_outflow_bullish(d: dict):
    if d.get("ff_label") in ("STRONG_OUTFLOW", "OUTFLOW") and d.get(
        "pred_direction"
    ) == "BULLISH":
        return _make(
            "FF/Forecast",
            f"FF={d.get('ff_label')} but TimesFM predicts BULLISH",
        )
    return None


def _ff_rsi_strong_inflow_overbought(d: dict):
    if d.get("ff_label") == "STRONG_INFLOW" and d.get("rsi_label") == "OVERBOUGHT":
        return _make(
            "FF/RSI",
            "STRONG_INFLOW into an OVERBOUGHT name (late chase risk)",
        )
    return None


def _ff_rsi_strong_outflow_oversold(d: dict):
    if d.get("ff_label") == "STRONG_OUTFLOW" and d.get("rsi_label") == "OVERSOLD":
        return _make(
            "FF/RSI",
            "STRONG_OUTFLOW from an OVERSOLD name (capitulation risk)",
        )
    return None


def _vol_forecast_bullish_bearish_pred(d: dict):
    if d.get("vol_label") in ("STRONG_BULLISH", "BULLISH") and d.get(
        "pred_direction"
    ) == "BEARISH":
        return _make(
            "Vol/Forecast",
            f"Vol={d.get('vol_label')} but TimesFM predicts BEARISH",
        )
    return None


def _vol_forecast_bearish_bullish_pred(d: dict):
    if d.get("vol_label") in ("STRONG_BEARISH", "BEARISH") and d.get(
        "pred_direction"
    ) == "BULLISH":
        return _make(
            "Vol/Forecast",
            f"Vol={d.get('vol_label')} but TimesFM predicts BULLISH",
        )
    return None


def _vol_macd_bullish_bearish_cross(d: dict):
    if d.get("vol_label") in ("STRONG_BULLISH", "BULLISH") and d.get(
        "macd_label"
    ) in ("BEARISH_CROSS", "BEARISH"):
        return _make(
            "Vol/MACD",
            f"Vol={d.get('vol_label')} but MACD={d.get('macd_label')}",
        )
    return None


def _vol_macd_bearish_bullish_cross(d: dict):
    if d.get("vol_label") in ("STRONG_BEARISH", "BEARISH") and d.get(
        "macd_label"
    ) in ("BULLISH_CROSS", "BULLISH"):
        return _make(
            "Vol/MACD",
            f"Vol={d.get('vol_label')} but MACD={d.get('macd_label')}",
        )
    return None


def _vol_ff_bullish_outflow(d: dict):
    if d.get("vol_label") in ("BULLISH", "STRONG_BULLISH") and d.get(
        "ff_label"
    ) in ("OUTFLOW", "STRONG_OUTFLOW"):
        return _make(
            "Vol/FF",
            f"Vol={d.get('vol_label')} but FF={d.get('ff_label')}",
        )
    return None


def _vol_ff_bearish_inflow(d: dict):
    if d.get("vol_label") in ("BEARISH", "STRONG_BEARISH") and d.get(
        "ff_label"
    ) in ("INFLOW", "STRONG_INFLOW"):
        return _make(
            "Vol/FF",
            f"Vol={d.get('vol_label')} but FF={d.get('ff_label')}",
        )
    return None


def _unconfirmed_move(d: dict):
    if d.get("vol_label") != "NEUTRAL":
        return None
    rsi_active = d.get("rsi_label") in ("OVERBOUGHT", "OVERSOLD")
    macd_active = d.get("macd_label") in ("BULLISH_CROSS", "BEARISH_CROSS", "BULLISH", "BEARISH")
    if rsi_active or macd_active:
        return _make(
            "Unconfirmed move",
            "Vol=NEUTRAL while RSI/MACD active — khoi luong yeu, can than trong",
        )
    return None


# Ordered registry — used by detect_conflicts and by tests for completeness.
PER_SYMBOL_RULES = (
    _rsi_forecast_oversold_bearish,
    _rsi_forecast_overbought_bullish,
    _ff_forecast_inflow_bearish,
    _ff_forecast_outflow_bullish,
    _ff_rsi_strong_inflow_overbought,
    _ff_rsi_strong_outflow_oversold,
    _vol_forecast_bullish_bearish_pred,
    _vol_forecast_bearish_bullish_pred,
    _vol_macd_bullish_bearish_cross,
    _vol_macd_bearish_bullish_cross,
    _vol_ff_bullish_outflow,
    _vol_ff_bearish_inflow,
    _unconfirmed_move,
)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def detect_conflicts(signal_data: dict) -> list:
    """Run all 13 per-symbol CHECK 5 rules and return triggered conflicts.

    Rule 14 (cross-agent direction disagreement) is NOT included here —
    it requires multi-symbol view and lives in modules/orchestration.py.

    Args:
        signal_data: dict with keys rsi_label, macd_label, pred_direction,
                     ff_label, vol_label. Missing keys are treated as None.

    Returns:
        list of conflict dicts: [{"type": ..., "description": ..., "severity": ...}, ...]
        Empty list if no conflicts triggered.
    """
    conflicts: list = []
    for rule in PER_SYMBOL_RULES:
        result = rule(signal_data)
        if result is not None:
            conflicts.append(result)
    return conflicts


def detect_cross_agent_disagreements(merged_outputs: list) -> list:
    """CHECK 5 rule 14: same symbol from 2+ agents with different pred_direction.

    Should not occur because each symbol is assigned to exactly one batch,
    but flag if it does (could indicate orchestrator bug or agent retry leak).

    Args:
        merged_outputs: list of agent output dicts (each must have 'symbol'
                        and 'pred_direction' keys)

    Returns:
        list of conflict dicts. One per symbol with disagreement.
    """
    by_symbol: dict = {}
    for entry in merged_outputs:
        sym = entry.get("symbol")
        pred = entry.get("pred_direction")
        if sym is None:
            continue
        by_symbol.setdefault(sym, set()).add(pred)

    conflicts: list = []
    for sym, dirs in by_symbol.items():
        # Multiple non-None directions for same symbol is a disagreement
        non_null = {d for d in dirs if d is not None}
        if len(non_null) > 1:
            conflicts.append(
                _make(
                    "Cross-agent disagreement",
                    f"Symbol {sym} returned with conflicting directions: {sorted(non_null)}",
                )
            )
    return conflicts
