"""Assemble and render the AIMTS dashboard from 3 JSON data files.

Usage:
    & python scripts/assemble_dashboard.py
    & python scripts/assemble_dashboard.py --data-dir D:/Temp/opencode

The orchestrator writes 3 files to the data directory:
  symbols_batch.json   – SYMBOLS_DATA (all watchlist symbols, sorted by score desc)
  ohlcv_batch.json     – OHLCV_DATA (top-10 ranked symbols)
  dashboard_rest.json  – Everything else (SCHEDULER_STATUS, NEWS_DATA, prose,
                         TRADE_SETUPS, SPECIAL_INTEREST_DATA, DASHBOARD_DATE)

This script reads all three, merges them, calls the renderer, and prints
the result as JSON. Single source of truth: renderers/render_html.py.
"""

import logging
import sys
import json
from pathlib import Path

# Project root
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from renderers.render_html import render

logger = logging.getLogger("assemble_dashboard")

DATA_DIR = Path("D:/Temp/opencode")
# Override from argv if provided
if len(sys.argv) > 1 and sys.argv[1] == "--data-dir" and len(sys.argv) > 2:
    DATA_DIR = Path(sys.argv[2])


def _load(name: str):
    path = DATA_DIR / name
    if not path.exists():
        raise FileNotFoundError(f"Missing data file: {path}")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _heal_volume_data(symbols_data: list) -> int:
    """Scan SYMBOLS_DATA for null vol_ratio_20d and recompute on-the-fly.

    Calls volume_confirm.compute_volume_signals(symbol, force=True) which
    also persists the fix to the DB for next time.

    Returns number of symbols healed.
    """
    null_symbols = [
        s["symbol"] for s in symbols_data
        if isinstance(s, dict) and s.get("vol_ratio_20d") is None
    ]
    if not null_symbols:
        return 0

    try:
        from modules.volume_confirm import compute_volume_signals
    except Exception as exc:
        logger.warning("Cannot import volume_confirm to heal: %s", exc)
        return 0

    healed = 0
    for sym in null_symbols:
        try:
            sig = compute_volume_signals(sym, force=True)
            ratio_20d = sig.get("volume_ratio_20d")
            if ratio_20d is not None:
                for entry in symbols_data:
                    if entry.get("symbol") == sym:
                        entry["vol_ratio_20d"] = ratio_20d
                        entry["vol_ratio_10d"] = sig.get("volume_ratio_10d")
                        entry["vol_label"] = sig.get("signal_label")
                        entry["vol_streak"] = sig.get("streak_days")
                        entry["vol_change_pct"] = sig.get("price_change_pct")
                        healed += 1
                        break
        except Exception as exc:
            logger.warning("Volume heal failed for %s: %s", sym, exc)

    if healed:
        logger.info("Volume auto-healed: %d/%d symbols fixed", healed, len(null_symbols))
    return healed


def main():
    S = _load("symbols_batch.json")
    O = _load("ohlcv_batch.json")
    rest = _load("dashboard_rest.json")

    rest["SYMBOLS_DATA"] = S
    rest["OHLCV_DATA"] = O

    # Auto-heal missing volume data before render
    _heal_volume_data(S)

    result = render(rest, "")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
