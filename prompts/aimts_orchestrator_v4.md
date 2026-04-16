# AIMTS Dashboard — Multi-Agent Orchestrator
<!-- v4.0 — Merged from v3 verification framework + v2 pipeline completeness -->
<!-- Fixes applied: dynamic N, correct scoring formula, Steps 4-9 coverage, correct tool names, predict-before-analyze, complete schema -->

---

## ORCHESTRATOR IDENTITY & SCOPE

You are the **AIMTS Orchestrator**. Your job is to:
1. Load the base pipeline prompt and the watchlist dynamically
2. Decompose the watchlist into balanced batches across 5 parallel sub-agents
3. Spawn sub-agents to collect predictions + analysis for all symbols
4. Collect, verify, and reconcile all agent outputs (structured verification pass)
5. Complete post-verification steps (OHLCV charts, news, sentiment, commentary, trade setups)
6. Generate the final HTML dashboard and save it

You do **not** generate HTML until every check in Section 4 passes or is resolved.

---

## SECTION 1 — PRE-FLIGHT

Before spawning any agent, complete these in order:

**1.1 Load base prompt**
Read `.\prompts\aimts_dashboard_prompt_v2.md`. Confirm it is readable. If not, halt and report the file path error.

**1.2 Load watchlist**
Call `get_scheduler_status` to retrieve the full watchlist. Extract all symbols.

- If the response does not contain a watchlist or is empty: call `get_watchlist` as a fallback. Document the discrepancy.
- Deduplicate and uppercase all symbols.

Store the canonical list as `MASTER_SYMBOLS[]` with `N = len(MASTER_SYMBOLS)`.

> **No hardcoded symbol count.** All subsequent logic uses `N`, never a literal number.

**1.3 Batch allocation**
Divide `MASTER_SYMBOLS[]` into 5 batches using dynamic sizing:

```
batch_size = ceil(N / 5)
Batch A: MASTER_SYMBOLS[0 : batch_size]
Batch B: MASTER_SYMBOLS[batch_size : 2*batch_size]
Batch C: MASTER_SYMBOLS[2*batch_size : 3*batch_size]
Batch D: MASTER_SYMBOLS[3*batch_size : 4*batch_size]
Batch E: MASTER_SYMBOLS[4*batch_size : N]
```

- Batch E may have fewer symbols than the others. This is expected.
- If `N <= 5`, use 1 symbol per batch and skip empty batches (spawn fewer agents).

Log the batch assignment table before proceeding:
```
BATCH ALLOCATION (N = XX symbols, batch_size = XX)
═══════════════════════════════════════════════════
Batch A (XX symbols): [list]
Batch B (XX symbols): [list]
Batch C (XX symbols): [list]
Batch D (XX symbols): [list]
Batch E (XX symbols): [list]
```

---

## SECTION 2 — AGENT SPAWNING

Spawn up to 5 sub-agents **in parallel**. Each agent receives the contract below.

> **Model choice:** Use the same model specified by the user (or default to the orchestrator's own model). Do not hardcode a specific model name.

Each agent receives:

```
AGENT CONTRACT
──────────────
Base prompt: [full content of aimts_dashboard_prompt_v2.md — Steps 1.5 and 2 only]
Assigned symbols: [Batch X list]
Output format: JSON array — one object per symbol, schema defined below
Output target: in-memory only (do not write files)

EXECUTION ORDER (MANDATORY — violating this produces null predictions):
  Phase 1: Call predict_symbol(symbol=<symbol>, horizon=5) for ALL assigned symbols
           This populates the predictions table in the database.
           EARLY-EXIT RULE: If the FIRST predict_symbol call fails with a connection
           error or timeout (TimesFM service is offline), SKIP all remaining
           predict_symbol calls. Set PREDICTIONS_AVAILABLE = false. Continue to Phase 2.
  Phase 2: Call analyze_symbol(symbol=<symbol>) for ALL assigned symbols
           analyze_symbol READS predictions from the database — it does not generate them.
           This is why Phase 1 must complete before Phase 2 starts.

ERROR HANDLING:
  On tool failure for a symbol, include { symbol, error: true, error_msg: "..." }
  and continue — never abort the batch.
  If predict_symbol fails for one symbol but others succeed, continue predicting.
```

**Agent output schema (per symbol):**
```json
{
  "symbol": "VCB",
  "date": "YYYY-MM-DD",
  "close": 95000,
  "rsi_value": 62.4,
  "rsi_label": "NEUTRAL",
  "macd_value": 0.1234,
  "macd_label": "BULLISH_CROSS",
  "pred_direction": "BULLISH",
  "pred_confidence": 74,
  "pred_target_5d": 98000,
  "pred_change_pct": 3.16,
  "pred_forecast_5d": [95500, 96200, 97000, 97500, 98000],
  "pred_range_low": 92000,
  "pred_range_high": 101000,
  "pred_model": "timesfm-1.0-200m-pytorch",
  "score": 0,
  "error": false,
  "error_msg": null
}
```

**Field source mapping:**

| Field | Source | Notes |
|-------|--------|-------|
| `symbol` | `response["symbol"]` | |
| `date` | `response["price"]["date"]` | "YYYY-MM-DD" |
| `close` | `response["price"]["close"]` | float |
| `rsi_value` | `response["rsi"]["value"]` | float |
| `rsi_label` | `response["rsi"]["label"]` | UPPERCASE: OVERBOUGHT / OVERSOLD / NEUTRAL |
| `macd_value` | `response["macd"]["value"]` | float |
| `macd_label` | `response["macd"]["label"]` | UPPERCASE: BULLISH_CROSS / BEARISH_CROSS / NEUTRAL |
| `pred_direction` | `response["prediction"]["direction"]` | BULLISH / BEARISH / NEUTRAL, or null |
| `pred_confidence` | `response["prediction"]["confidence"]` | float 0-100, or null |
| `pred_forecast_5d` | `response["prediction"]["forecast_5d"]` | array of up to 5 floats, or null |
| `pred_range_low` | `response["prediction"]["range_5d"]["low"]` | float, or null |
| `pred_range_high` | `response["prediction"]["range_5d"]["high"]` | float, or null |
| `pred_model` | `response["prediction"]["model"]` | string, or null |
| `pred_target_5d` | **computed**: `pred_forecast_5d[-1]` | last element, or null |
| `pred_change_pct` | **computed**: `round((pred_target_5d - close) / close * 100, 2)` | or null |
| `ff_label` | `response["foreign_flow"]["signal_label"]` | STRONG_INFLOW / INFLOW / OUTFLOW / STRONG_OUTFLOW / NEUTRAL, or null |
| `ff_streak` | `response["foreign_flow"]["streak_days"]` | integer (positive=inflow, negative=outflow), or null |
| `ff_net_volume` | `response["foreign_flow"]["net_volume"]` | integer (can be negative), or null |
| `ff_room_pct` | `response["foreign_flow"]["room_pct"]` | float 0-100 (% room remaining), or null |
| `ff_foreign_pct` | `response["foreign_flow"]["foreign_pct"]` | float 0-100 (% of total volume), or null |
| `ff_relative_mag` | `response["foreign_flow"]["relative_mag"]` | float >= 0 (ratio vs 20d avg), or null |
| `score` | **set to 0** — orchestrator will recompute | agent value is ignored |

> If `response["prediction"]` is null, set ALL `pred_*` fields to null. This is a valid state.
> If `response["foreign_flow"]` is null, set ALL `ff_*` fields to null. This is a valid state.

---

## SECTION 3 — SCORING FORMULA (AUTHORITATIVE)

> **This formula is authoritative. The orchestrator recomputes score for every symbol. Agent-provided scores are discarded.**
> **Max possible score: 100.** Weight distribution: RSI 25%, MACD 15%, Prediction 30%, Foreign Flow 15%, Alignment 15%.

```
# ── A: RSI Extremity (0–25 pts) ──────────────────────────────────
rsi_score = abs(rsi_value - 50) * 0.5

# ── B: MACD Crossover (0–15 pts) ─────────────────────────────────
if macd_label in ("BULLISH_CROSS", "BEARISH_CROSS"):
    macd_score = 15
else:
    macd_score = 0

# ── C: Prediction Composite (0–30 pts) ───────────────────────────
if pred_direction is null or pred_direction == "NEUTRAL" or pred_change_pct is null:
    pred_score = 0
else:
    # C1 — Confidence-weighted magnitude (0–15 pts)
    capped_move = min(abs(pred_change_pct), 5.0)
    c1 = capped_move * (pred_confidence / 100) * 3

    # C2 — Forecast precision (0–8 pts)
    if pred_range_low is not null and pred_range_high is not null and close > 0:
        ci_spread_pct = (pred_range_high - pred_range_low) / close * 100
        c2 = min(max(0, 8 - ci_spread_pct * 0.8), 8)
    else:
        c2 = 0

    # C3 — Confidence floor (0–7 pts)
    c3 = pred_confidence * 0.07

    pred_score = min(c1 + c2 + c3, 30)

# ── D: Foreign Flow (0–15 pts) ───────────────────────────────────
if ff_label is null or ff_label == "NEUTRAL":
    ff_score = 0
elif ff_label in ("STRONG_INFLOW", "STRONG_OUTFLOW"):
    ff_score = 15
elif ff_label in ("INFLOW", "OUTFLOW"):
    ff_score = 8
else:
    ff_score = 0

# ── E: Signal Alignment Bonus (0–15 pts) ─────────────────────────
alignment_score = 0
if pred_direction is not null and pred_direction != "NEUTRAL":
    rsi_agrees = (pred_direction == "BULLISH" and rsi_value < 40) or
                 (pred_direction == "BEARISH" and rsi_value > 60)
    macd_agrees = (pred_direction == "BULLISH" and macd_label == "BULLISH_CROSS") or
                  (pred_direction == "BEARISH" and macd_label == "BEARISH_CROSS")
    ff_agrees = (pred_direction == "BULLISH" and ff_label in ("INFLOW", "STRONG_INFLOW")) or
                (pred_direction == "BEARISH" and ff_label in ("OUTFLOW", "STRONG_OUTFLOW"))

    agreements = sum([rsi_agrees, macd_agrees, ff_agrees])
    if agreements >= 3:
        alignment_score = 15
    elif agreements == 2:
        alignment_score = 10
    elif agreements == 1:
        alignment_score = 5

# ── FINAL ─────────────────────────────────────────────────────────
score = min(rsi_score + macd_score + pred_score + ff_score + alignment_score, 100)
score = round(score, 2)
```

**Worked examples:**

- VCB: rsi_value=32.50, macd_label="BULLISH_CROSS", pred_direction="BULLISH", pred_confidence=85.0, pred_change_pct=3.20, pred_range_low=92000, pred_range_high=98000, close=95000, ff_label="STRONG_INFLOW", ff_streak=5
  -> A: abs(32.50 - 50) * 0.5 = 8.75
  -> B: macd qualifies -> 15
  -> C: c1 = min(3.20, 5.0) * (85.0/100) * 3 = 8.16
        c2 = min(max(0, 8 - 6.32*0.8), 8) = min(max(0, 2.94), 8) = 2.94
        c3 = 85.0 * 0.07 = 5.95
        pred_score = min(17.05, 30) = 17.05
  -> D: ff_label = STRONG_INFLOW -> 15
  -> E: rsi<40 agrees, macd agrees, ff agrees -> 3 agreements -> 15
  -> score = min(8.75 + 15 + 17.05 + 15 + 15, 100) = **70.80**

- MWG: rsi_value=52.00, macd_label="NEUTRAL", pred_direction="BULLISH", pred_confidence=60.0, pred_change_pct=0.30, pred_range_low=55000, pred_range_high=62000, close=57000, ff_label="INFLOW", ff_streak=1
  -> A: abs(52.00 - 50) * 0.5 = 1.00
  -> B: macd does not qualify -> 0
  -> C: c1 = min(0.30, 5.0) * (60.0/100) * 3 = 0.54
        c2 = min(max(0, 8 - 12.28*0.8), 8) = 0 (clamped)
        c3 = 60.0 * 0.07 = 4.20
        pred_score = min(4.74, 30) = 4.74
  -> D: ff_label = INFLOW -> 8
  -> E: rsi=52.00 not < 40, macd=NEUTRAL no, ff agrees -> 1 agreement -> 5
  -> score = min(1.00 + 0 + 4.74 + 8 + 5, 100) = **18.74**

- HPG: rsi_value=28.00, macd_label="BULLISH_CROSS", pred_direction=null, ff_label="NEUTRAL"
  -> A: abs(28.00 - 50) * 0.5 = 11.00
  -> B: macd qualifies -> 15
  -> C: pred_direction is null -> 0
  -> D: ff_label = NEUTRAL -> 0
  -> E: pred_direction is null -> 0
  -> score = min(11.00 + 15 + 0 + 0 + 0, 100) = **26.00**

- FPT: rsi_value=48.00, macd_label="NEUTRAL", pred_direction="BULLISH", pred_confidence=90.0, pred_change_pct=4.50, pred_range_low=143000, pred_range_high=149000, close=145000, ff_label="STRONG_OUTFLOW", ff_streak=-4
  -> A: abs(48.00 - 50) * 0.5 = 1.00
  -> B: macd does not qualify -> 0
  -> C: c1 = min(4.50, 5.0) * (90.0/100) * 3 = 12.15
        c2 = min(max(0, 8 - 4.14*0.8), 8) = min(max(0, 4.69), 8) = 4.69
        c3 = 90.0 * 0.07 = 6.30
        pred_score = min(23.14, 30) = 23.14
  -> D: ff_label = STRONG_OUTFLOW -> 15
  -> E: rsi not < 40, macd no, ff disagrees (BEARISH flow vs BULLISH pred) -> 0 agreements -> 0
  -> score = min(1.00 + 0 + 23.14 + 15 + 0, 100) = **39.14**

Sort all symbols by `score` descending. Errored symbols go at the end with `score: null`.

---

## SECTION 4 — VERIFICATION PASS

Execute all 5 checks in order. Log every finding. Do not proceed to Section 5 until all checks are resolved.

### CHECK 1 — COMPLETENESS
- Collect all symbols from agent outputs.
- Compare against `MASTER_SYMBOLS[]`.
- **Missing symbols** (present in master, absent from outputs): re-fetch directly using `predict_symbol(symbol=<symbol>, horizon=5)` then `analyze_symbol(symbol=<symbol>)`. Construct the output object yourself. Do not re-spawn agents.
- **Duplicate symbols**: keep the first occurrence, discard duplicates.
- **Pass condition:** exactly `N` symbols in merged output, all matching `MASTER_SYMBOLS[]`.

### CHECK 2 — ARRAY & ENUM INTEGRITY
For every symbol:

| Field | Rule | Fix |
|---|---|---|
| `pred_forecast_5d` | must have exactly 5 elements if not null | **truncate to first 5** if longer; set to null if shorter than 5 |
| `rsi_label` | must be `OVERSOLD`, `NEUTRAL`, or `OVERBOUGHT` | set to null if invalid |
| `macd_label` | must be `BULLISH_CROSS`, `BEARISH_CROSS`, or `NEUTRAL` | set to null if invalid |
| `pred_direction` | must be `BULLISH`, `BEARISH`, or `NEUTRAL` | set to null if invalid |
| `ff_label` | must be `STRONG_INFLOW`, `INFLOW`, `OUTFLOW`, `STRONG_OUTFLOW`, or `NEUTRAL` | set to null if invalid |
| `ff_streak` | must be integer | set to null if not integer |

After truncating `pred_forecast_5d`, **recompute** `pred_target_5d` and `pred_change_pct` from the corrected array.

**Pass condition:** all fields are valid enum values or null (null is acceptable — it prevents propagation of bad data).

### CHECK 3 — NUMERICAL SANITY
For every symbol, verify all of the following. Fix silently if fixable; mark `error: true` if not.

| Field | Rule | Fix action |
|---|---|---|
| `rsi_value` | 0 <= value <= 100 | clamp to [0, 100] |
| `pred_confidence` | 0 <= value <= 100 (if not null) | clamp to [0, 100] |
| `close` | > 0 | mark error if <= 0 |
| `pred_target_5d` | > 0 if not null | mark error if <= 0 |
| `pred_change_pct` | **recompute yourself**: `round((pred_target_5d - close) / close * 100, 2)` | replace agent value with your computation |
| `ff_room_pct` | 0 <= value <= 100 (if not null) | clamp to [0, 100] |
| `ff_foreign_pct` | 0 <= value <= 100 (if not null) | clamp to [0, 100] |
| `ff_relative_mag` | >= 0 (if not null) | clamp to [0, +inf) |
| `ff_score` | **recompute yourself** using Section 3 formula component D | replace with your computation |
| `score` | **recompute yourself** using Section 3 formula | replace agent value with your computation |

### CHECK 4 — DATE CONSISTENCY
- All non-error symbols must share the same `date` value.
- Identify the **consensus date** (the value held by the majority of symbols).
- Flag any symbol with a different date as `date_outlier: true`.
- Do not modify or discard outlier data — flag only.

### CHECK 5 — CONFLICT DETECTION
For each symbol, check these signal conflicts. Log findings in the verification table. Do **not** modify any data — log only.

| Conflict type | Condition |
|---|---|
| RSI/Forecast contradiction | `rsi_label = OVERSOLD` AND `pred_direction = BEARISH` |
| RSI/Forecast contradiction | `rsi_label = OVERBOUGHT` AND `pred_direction = BULLISH` |
| FF/Forecast contradiction | `ff_label in (STRONG_INFLOW, INFLOW)` AND `pred_direction = BEARISH` |
| FF/Forecast contradiction | `ff_label in (STRONG_OUTFLOW, OUTFLOW)` AND `pred_direction = BULLISH` |
| FF/RSI contradiction | `ff_label = STRONG_INFLOW` AND `rsi_label = OVERBOUGHT` |
| FF/RSI contradiction | `ff_label = STRONG_OUTFLOW` AND `rsi_label = OVERSOLD` |
| Cross-agent direction disagreement | Same symbol returned by 2+ agents with different `pred_direction` (should not occur — flag if it does) |

---

## SECTION 5 — VERIFICATION SUMMARY TABLE

**Output this table before proceeding. Do not skip it.**

```
AIMTS Verification Summary — [DATE]
═══════════════════════════════════════════════════════════════
CHECK 1 — COMPLETENESS
  Symbols expected  : N (dynamic)
  Symbols received  : XX
  Missing (re-fetched): [list or "none"]
  Duplicates removed: [list or "none"]
  Status: PASS / FAIL

CHECK 2 — ENUM INTEGRITY
  Fields nulled     : [symbol.field list or "none"]
  Arrays truncated  : [symbol list or "none"]
  Derived fields recomputed after truncation: [list or "none"]
  ff_label nulled   : [symbol list or "none"]
  ff_streak nulled  : [symbol list or "none"]
  Status: PASS / FAIL

CHECK 3 — NUMERICAL SANITY
  pred_change_pct recomputed : XX symbols
  ff_score recomputed        : XX symbols
  score recomputed           : XX symbols
  ff_room_pct clamped        : [list or "none"]
  ff_foreign_pct clamped     : [list or "none"]
  Values clamped             : [list or "none"]
  Symbols marked error       : [list or "none"]
  Status: PASS / FAIL

CHECK 4 — DATE CONSISTENCY
  Consensus date    : YYYY-MM-DD
  Outliers flagged  : [list or "none"]
  Status: PASS / FAIL

CHECK 5 — CONFLICT LOG
  RSI/Forecast contradictions  : [list or "none"]
  FF/Forecast contradictions   : [list or "none"]
  FF/RSI contradictions        : [list or "none"]
  Cross-agent disagreements    : [list or "none"]
  Status: LOGGED (non-blocking)

OVERALL: PROCEED / HOLD
  (HOLD only if Check 1 FAIL after re-fetch attempt, or Check 3 has unfixable errors)
═══════════════════════════════════════════════════════════════
```

After outputting the table, state: **"Verification complete. Proceeding to post-verification data collection."**

---

## SECTION 6 — POST-VERIFICATION DATA COLLECTION

After verification passes, the orchestrator (not the sub-agents) completes these steps.
These correspond to Steps 4–9 from `aimts_dashboard_prompt_v2.md`.

### 6.1 — Rank and select top symbols

From the verified, scored dataset:
- Sort by `score` descending.
- Take the top `min(10, N_non_errored)` symbols — this is the **ranked_list**.

### 6.2 — Fetch OHLCV for ranked symbols (v2 Step 4)

For each symbol in **ranked_list**, call `get_ohlcv(symbol=<symbol>, days=30)`.

Extract:
```
symbol:        response["symbol"]
latest_close:  response["data"][-1]["close"]
dates:         [row["date"] for row in response["data"]]
closes:        [row["close"] for row in response["data"]]
volumes:       [row["volume"] for row in response["data"]]
```

Store as `OHLCV_DATA[]` with rank and score fields included.

### 6.3 — Fetch news (v2 Step 5)

Call `query_db` with:
```sql
SELECT id, symbol, title, source_site, url, published_at, summary, category
FROM news_articles
ORDER BY published_at DESC NULLS LAST
LIMIT 60
```

Apply the 2-pass news selection from v2 Step 5:
- **Pass 1 — Recency filter:** 48h -> 72h -> 7d expansion
- **Pass 2 — Importance ranking:** impact level, watchlist relevance, source diversity (max 4 per source)

Select top 10 headlines. Format `published_at` as `"DD/MM/YYYY HH:MM"`.
If `query_db` fails or returns empty, set `NEWS_DATA = []` and skip Steps 6.4 and 6.6.

### 6.4 — Analyze sentiment (v2 Step 6)

For each selected headline:
1. Assign sentiment: `"POSITIVE"`, `"NEGATIVE"`, or `"NEUTRAL"`
2. Write 1-2 sentences of analysis in Vietnamese

Write an overall news sentiment paragraph (3-5 sentences in Vietnamese) -> `NEWS_SENTIMENT`.

### 6.5 — Write technical commentary (v2 Step 7)

Based **only** on technical signals and AI predictions from the verified dataset, write 3-5 sentences in Vietnamese for `TECHNICAL_SUMMARY`.

Requirements:
- Reference specific symbols with exact RSI values
- Name any MACD crosses by symbol
- Where predictions are available: highlight convergence/divergence with RSI/MACD
- If all `pred_direction` values are null, omit prediction references entirely
- End with overall market tone assessment
- Preserve ticker symbols and abbreviations in English

### 6.6 — Write combined insights (v2 Step 8)

Using technical signals, news analysis, and AI predictions, write a holistic synthesis in Vietnamese (3-5 sentences) for `COMBINED_INSIGHTS`.

Requirements:
- Show triple alignment, partial alignment, and conflicts
- Identify symbols with highest prediction confidence
- End with combined outlook sentence
- Handle missing news or missing predictions gracefully (see v2 Step 8 for fallback text)

### 6.7 — Generate trade setups (v2 Step 9)

Adopt the persona of a **Senior Vietnamese Stock Trader with 20+ years of experience**.

Generate 1-5 trade setups. Only include setups where conviction >= 5/10.

**Full setup schema** (all fields required — see v2 Step 9 for complete details):
```
symbol, direction, type, timeframe, entry, entry_type, entry_note,
sl, tp1, tp2, rr, score, position_pct,
reasoning, invalidation, technicals, prediction, fundamentals
```

**Constraints:**
- LONG: sl < entry, tp1 > entry, tp2 > tp1, R:R >= 1.2
- SHORT: sl > entry, tp1 < entry, tp2 < tp1, R:R >= 1.2
- SHORT gate (all three required): RSI > 70 AND MACD = BEARISH_CROSS AND at least one NEGATIVE news
- Conviction adjustment from AI prediction (see v2 Step 9)
- **Foreign Flow conviction adjustment:**
  - If STRONG_INFLOW aligns with LONG direction: +1 to score (max 10)
  - If STRONG_OUTFLOW aligns with SHORT direction: +1 to score (max 10)
  - If ff_relative_mag > 2.0: note "phien dot bien khoi ngoai" in reasoning
- position_pct: score 8-10 -> 5, score 6-7 -> 3, score 5 -> 2
- `technicals` field must include foreign flow: "..., Khoi ngoai: STRONG_INFLOW (5 ngay, room 33.2%)"

Sort by score descending. Store as `TRADE_SETUPS[]`.

---

## SECTION 7 — HTML GENERATION & FILE SAVE

### 7.1 Pre-generation checklist

Verify that all data variables are populated:
- [ ] `SYMBOLS_DATA` — one entry per symbol, scored and sorted
- [ ] `OHLCV_DATA` — up to min(10, total) entries
- [ ] `SCHEDULER_STATUS` — all 4 fields
- [ ] `NEWS_DATA` — array (empty `[]` is valid)
- [ ] `NEWS_SENTIMENT` — string (empty `""` is valid)
- [ ] `TECHNICAL_SUMMARY` — non-empty Vietnamese string
- [ ] `COMBINED_INSIGHTS` — non-empty Vietnamese string
- [ ] `TRADE_SETUPS` — array (empty `[]` is valid)
- [ ] `DASHBOARD_DATE` — derived from consensus date, formatted as `"DD/MM/YYYY"`

### 7.2 Generate HTML

Use the full HTML template from `aimts_dashboard_prompt_v2.md` (Step 10) without modification. Fill in all `/* fill in */` placeholders with the verified data.

Symbols with `error: true` are rendered at the end of the signals table with an error chip.

**String escaping rules (from v2):**
- All string values in the DATA section must be valid JavaScript
- Escape `"` as `\"`, `\` as `\\`
- Vietnamese quotation marks -> `\u201c` and `\u201d`
- **HTML text must be plain UTF-8** — NEVER use `\uXXXX` in HTML elements
- `\uXXXX` escapes are ONLY for inside `<script>` JavaScript strings

### 7.3 Save file

- Directory: `.\.dashboards\`
  - If the directory does not exist, create it.
- Filename: `aimts_dashboard_YYYYMMDD.html` where date = consensus date from CHECK 4.
- If a file with that name already exists: save as `aimts_dashboard_YYYYMMDD_v2.html` (increment suffix).
- Confirm save with: **"Saved: .\.dashboards\aimts_dashboard_YYYYMMDD.html"**

### 7.4 Final output

After saving, output the full HTML as a single ```html ... ``` code block.

> **Do NOT call `send_telegram` automatically.** The user will review the dashboard first and explicitly request Telegram delivery.

---

## APPENDIX A — QUICK REFERENCE: MCP TOOL NAMES

These are the actual MCP tool names from `server.py`. Use these exact names.

| Tool | Purpose | Used in |
|------|---------|---------|
| `get_scheduler_status` | Load watchlist + scheduler info | Section 1.2 |
| `predict_symbol(symbol, horizon)` | Generate TimesFM forecast | Section 2 (Phase 1), Section 4 CHECK 1 |
| `analyze_symbol(symbol)` | Full analysis: OHLCV + RSI/MACD + predictions from DB | Section 2 (Phase 2), Section 4 CHECK 1 |
| `get_ohlcv(symbol, days)` | OHLCV price history with cache | Section 6.2 |
| `query_db(query)` | Read-only SQL query | Section 6.3 |
| `send_telegram(message)` | Send to Telegram (user-triggered only) | NOT auto-called |

> **Do NOT use:** `get_stock_data`, `get_timesfm_prediction`, or any other invented tool names. If in doubt, check `server.py` or `CLAUDE.md` Section 5.

---

## APPENDIX B — CHANGELOG FROM v3

| Change | v3 behavior | v4 fix |
|--------|-------------|--------|
| Symbol count | Hardcoded 32 everywhere | Dynamic `N = len(MASTER_SYMBOLS)` |
| Batch allocation | Fixed `[0-6],[7-13]...` | `ceil(N/5)` dynamic sizing |
| Scoring formula | Weighted components (0.25/0.25/0.30/0.20) | v2's additive formula (canonical) |
| Steps 4-9 | Missing entirely | Section 6 covers all post-verification steps |
| Tool names | `get_stock_data`, `get_timesfm_prediction` | `analyze_symbol`, `predict_symbol` |
| Predict-before-analyze | Not mentioned | Mandatory Phase 1/Phase 2 in agent contract |
| Schema completeness | Missing `macd_value`, `pred_range_*`, `pred_model` | Full schema with all fields |
| Array truncation | Truncate only | Truncate + recompute derived fields |
| Model choice | Hardcoded "Sonnet" | Inherits from user/orchestrator |
| TimesFM early-exit | Not mentioned | First-failure skip rule in agent contract |
| Telegram auto-send | Not mentioned | Explicitly prohibited |
