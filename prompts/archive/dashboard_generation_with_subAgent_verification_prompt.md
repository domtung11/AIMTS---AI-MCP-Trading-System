Use 5 parallel Opus sub-agents to carry out the prompt inside
.\prompts\aimts_dashboard_prompt_v2.md.

After all agents return, perform a VERIFICATION PASS before
generating the HTML:

1. COMPLETENESS — Confirm exactly 32 unique symbols are present
   across all batches. If any are missing, re-fetch them directly
   (do not re-launch a full agent for 1-2 missing symbols).

2. CROSS-BATCH CONSISTENCY
   - All pred_forecast_5d arrays must have exactly 5 elements.
     If any agent returned more or fewer, truncate or flag as null.
   - All label fields (rsi_label, macd_label, pred_direction)
     must be valid enum values: verify against the allowed sets
     defined in the prompt. Reject and set to null if invalid.
   - date fields must be identical across all symbols (same
     trading day). Flag any outlier.

3. NUMERICAL SANITY — For every symbol, verify:
   - 0 ≤ rsi_value ≤ 100
   - 0 ≤ pred_confidence ≤ 100
   - close > 0, pred_target_5d > 0 (if not null)
   - pred_change_pct = round((pred_target_5d − close) / close × 100, 2)
     Recompute this yourself; do not trust the agent's calculation.
   - Scoring formula: recompute score for every symbol yourself
     using the Step 3 formula. Do not carry forward agent scores.

4. CONFLICT DETECTION — Log (but do not block) cases where:
   - RSI says OVERSOLD but TimesFM says BEARISH (or vice versa)
   - Two agents reported different pred_direction for the same
     symbol (should not happen, but check)

5. FIX, THEN PROCEED — If any check fails:
   - For fixable issues (wrong array length, bad calculation):
     fix silently and note it in a summary table.
   - For data-missing issues: re-call the specific MCP tool
     yourself for that symbol.
   - For unfixable issues (tool returned error, service down):
     mark symbol as error: true and continue.

Show me the verification summary table before generating the
dashboard. Then save the HTML into .\.dashboards
