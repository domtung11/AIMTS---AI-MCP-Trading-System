"""Orchestration module — pre-flight + post-merge helpers for v4 orchestrator.

Pure functions, no I/O. Implements:
- Section 1.3: batch allocation (ceil(N/5) slicing)
- Section 4 CHECK 1: dedup + missing-symbol detection across agent outputs
"""

from __future__ import annotations

import math


# ---------------------------------------------------------------------------
# Section 1.3 — Batch allocation
# ---------------------------------------------------------------------------

def allocate_batches(symbols: list, n_batches: int = 5) -> list:
    """Divide symbols into n_batches balanced groups using ceil(N / n_batches) slicing.

    Per v4 Section 1.3:
    - Last batch may have fewer symbols than the others (this is expected).
    - If N <= n_batches, use 1 symbol per batch and skip empty batches.
    - If symbols is empty, returns [].

    Returns:
        list of lists; the outer list has at most n_batches entries, no empty batches.
    """
    if not symbols:
        return []

    n = len(symbols)
    if n <= n_batches:
        # 1 symbol per batch, skip empties
        return [[s] for s in symbols]

    batch_size = math.ceil(n / n_batches)
    batches: list = []
    for i in range(n_batches):
        start = i * batch_size
        end = start + batch_size
        chunk = symbols[start:end]
        if chunk:
            batches.append(chunk)
    return batches


# ---------------------------------------------------------------------------
# Section 4 CHECK 1 — Merge agent outputs
# ---------------------------------------------------------------------------

def merge_agent_outputs(
    batches: list, master_symbols: list,
) -> tuple:
    """Merge per-batch agent outputs and reconcile against master watchlist.

    Per v4 Section 4 CHECK 1:
    - Deduplicate symbols (keep first occurrence).
    - Detect missing symbols (in master but not in any batch).
    - Surface duplicates so the orchestrator can log them.

    Args:
        batches: list of list[dict] (one inner list per agent, each dict has 'symbol').
        master_symbols: canonical watchlist (uppercase, deduped).

    Returns:
        (merged, duplicates_removed, missing) where:
        - merged: list[dict] in order of first appearance, one entry per unique symbol
        - duplicates_removed: list[str] of symbols dropped (already seen)
        - missing: list[str] of symbols in master but absent from merged
    """
    seen: set = set()
    merged: list = []
    duplicates: list = []

    for batch in batches:
        for entry in batch:
            sym = entry.get("symbol")
            if sym is None:
                continue
            sym_u = sym.upper()
            if sym_u in seen:
                duplicates.append(sym_u)
                continue
            seen.add(sym_u)
            merged.append(entry)

    master_set = {s.upper() for s in master_symbols}
    missing = sorted(master_set - seen)

    return merged, duplicates, missing
