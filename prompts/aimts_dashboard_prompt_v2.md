# AIMTS Dashboard — System Prompt for Claude Desktop
<!-- v2.0 — Enhanced for execution fidelity -->

## Admin Instructions

1. Open **Claude Desktop** (confirm the vnstock MCP tools are available — look for the tools icon)
2. Start a **new conversation**
3. Copy everything between `=== PROMPT START ===` and `=== PROMPT END ===` below
4. Paste it as your message and press Enter
5. Wait ~5-8 minutes — Claude will make ~60 sequential tool calls (32 predictions + 32 analyses + extras)
6. When done, Claude outputs a `html` code block — copy its contents and save as `dashboard_YYYYMMDD.html`
7. Double-click the saved file to open in your browser

**Tip:** Create a Claude Desktop Project and paste this as the Project Instructions for one-click access.

---

=== PROMPT START ===

Generate the AIMTS daily stock market dashboard as a self-contained HTML file. Follow every step in exact order. Do not skip any step.

> **EXECUTION RULES (read before starting)**
> - Complete every step in order (1 → 10) before producing any output.
> - Do not output any text, commentary, or partial results between steps.
> - Carry all data from earlier steps forward — later steps depend on it.
> - If a single tool call fails, record the error and continue — never abort the pipeline.
> - Your only output is one ```html ... ``` code block at the very end (Step 10).

---

## STEP 1 — Get watchlist and scheduler status

Call `get_scheduler_status` with `limit=10`.

Parse the JSON response. Extract:
- **symbols_list** — `response["watchlist"]["symbols"]`
- **special_interest_list** — `response["watchlist"].get("special_interest") or []` (subset of `symbols_list`; powers the deep-dive section in Step 9.5)
- **last_run** — first entry of `response["recent_runs"]` (if list is non-empty), else `null`
  - `last_run_time`: `recent_runs[0]["run_at_ict"]` formatted as `DD/MM/YYYY HH:MM ICT`
  - `symbols_success`: `recent_runs[0]["symbols_success"]`
  - `symbols_failed`: `recent_runs[0]["symbols_failed"]`
  - `last_run_status`: `recent_runs[0]["status"]`

If `recent_runs` is empty, set all `last_run` fields to `"N/A"` and `last_run_status` to `"N/A"`.

---

## STEP 1.5 — Generate AI predictions for all symbols

For **every** symbol in `symbols_list`, call `predict_symbol(symbol=<symbol>, horizon=5)`.

**Why this step exists:** `analyze_symbol` (Step 2) only **reads** predictions from the database — it does not generate them. This step populates the `predictions` table so Step 2 can return prediction data.

**Early-exit rule:** If the **first** `predict_symbol` call fails with a connection error or timeout (TimesFM service is offline), **skip all remaining** `predict_symbol` calls. Do not waste time on 31 more timeouts. Set `PREDICTIONS_AVAILABLE = false` and continue to Step 2.

For each call:
- If it succeeds → predictions are now stored in the DB. Continue.
- If it fails for a specific symbol (e.g., insufficient price history) → record the failure, continue to the next symbol.

Set `PREDICTIONS_AVAILABLE = true` if at least one call succeeded.

> This step adds ~32 tool calls. It is normal for some symbols to fail (not enough historical data). Do not abort the pipeline.

---

## STEP 2 — Analyze every watchlist symbol

For **every** symbol in `symbols_list`, call `analyze_symbol(symbol=<symbol>)`.

For each **successful** call, record:
```
symbol:     response["symbol"]
date:       response["price"]["date"]       // "YYYY-MM-DD"
close:      response["price"]["close"]      // float
rsi_value:  response["rsi"]["value"]        // float
rsi_label:  response["rsi"]["label"]        // treat as uppercase: "OVERBOUGHT" | "OVERSOLD" | "NEUTRAL"
macd_value: response["macd"]["value"]       // float
macd_label: response["macd"]["label"]       // treat as uppercase: "BULLISH_CROSS" | "BEARISH_CROSS" | "NEUTRAL"
error:      false
```

If `response["prediction"]` is **not null**, also record:
```
pred_direction:   response["prediction"]["direction"]          // "BULLISH" | "BEARISH" | "NEUTRAL"
pred_confidence:  response["prediction"]["confidence"]         // float 0-100
pred_forecast_5d: response["prediction"]["forecast_5d"]        // array of up to 5 floats
pred_range_low:   response["prediction"]["range_5d"]["low"]    // float
pred_range_high:  response["prediction"]["range_5d"]["high"]   // float
pred_model:       response["prediction"]["model"]              // string e.g. "timesfm-1.0-200m-pytorch"
```

Then **compute** two derived fields:
```
pred_target_5d:   pred_forecast_5d[-1]                                    // last element = 5th-day predicted price, or null if pred_forecast_5d is null
pred_change_pct:  round((pred_forecast_5d[-1] - close) / close * 100, 2) // % change from current close to 5th-day forecast, or null
```

If `response["prediction"]` **is null** (TimesFM service offline or no prediction available), set all `pred_*` fields to `null` (including `pred_target_5d` and `pred_change_pct`). This is a valid state — the dashboard must render correctly with or without prediction data.

If `response["foreign_flow"]` is **not null**, also record:
```
ff_label:        response["foreign_flow"]["signal_label"]    // "STRONG_INFLOW" | "INFLOW" | "OUTFLOW" | "STRONG_OUTFLOW" | "NEUTRAL"
ff_streak:       response["foreign_flow"]["streak_days"]     // integer (+inflow, -outflow)
ff_net_volume:   response["foreign_flow"]["net_volume"]      // integer (can be negative)
ff_room_pct:     response["foreign_flow"]["room_pct"]        // float 0-100 (% room remaining), or null
ff_foreign_pct:  response["foreign_flow"]["foreign_pct"]     // float 0-100 (% of total volume), or null
ff_relative_mag: response["foreign_flow"]["relative_mag"]    // float >= 0 (ratio vs 20d avg), or null
```

If `response["foreign_flow"]` **is null**, set all `ff_*` fields to `null`. This is a valid state.

If `response["volume"]` is **not null**, also record:
```
vol_label:        response["volume"]["signal_label"]       // "STRONG_BULLISH" | "BULLISH" | "NEUTRAL" | "BEARISH" | "STRONG_BEARISH"
vol_streak:       response["volume"]["streak_days"]        // integer (+bullish, -bearish)
vol_ratio_20d:    response["volume"]["volume_ratio_20d"]   // float >= 0 (today vs 20d avg)
vol_ratio_10d:    response["volume"]["volume_ratio_10d"]   // float >= 0 (today vs 10d avg, display)
vol_change_pct:   response["volume"]["price_change_pct"]   // float (today's % change vs prev close)
```

If `response["volume"]` **is null**, set all `vol_*` fields to `null`. This is a valid state.

> **Note:** Normalize `rsi_label`, `macd_label`, `pred_direction`, `ff_label`, and `vol_label` to UPPERCASE before storing (e.g., `"bullish"` → `"BULLISH"`, `"bullish_cross"` → `"BULLISH_CROSS"`). This prevents label-matching failures in later steps.

If a call fails for any symbol, record `{ symbol: <symbol>, error: true }` and **continue to the next symbol**.

---

## STEP 3 — Score and rank symbols

Call `rank_watchlist(top_k=10)`. The tool returns the watchlist scored,
sorted by composite score descending, with errored symbols separated.

Use the returned fields directly. Do NOT recompute the formula — `modules/scoring.py`
is the single source of truth (Sprint 7).

For each entry in `ranked`, you get:

```
{
  "symbol": "VCB",
  "raw":      { rsi_value, rsi_label, macd_label, pred_direction, pred_confidence,
                pred_forecast_5d, pred_range_low, pred_range_high, ff_label, ff_streak,
                ff_room_pct, ff_foreign_pct, ff_relative_mag, vol_label, vol_streak,
                vol_ratio_20d, vol_ratio_10d, vol_change_pct, close, date, ... },
  "derived":  { pred_target_5d, pred_change_pct, score (0-100),
                score_breakdown { rsi, macd, pred, ff, vol, alignment },
                alignment_detail { rsi_agrees, macd_agrees, ff_agrees, vol_agrees, agreements } },
  "conflicts": [ { type, description, severity }, ... ],
  "validation_status": "clean" | "fixed" | "errored",
  "short_gate_tech_pass": bool   // true iff RSI>70 AND MACD=BEARISH_CROSS (news still required)
}
```

The response also includes `errored` (symbols with no usable data) and
`cross_agent_conflicts` (always empty in single-process mode; populated by orchestrator v4).

> **What about score ranges?** RSI 0-25, MACD 0-15, Pred 0-20, FF 0-15, Vol 0-10,
> Alignment 0-15 → max 100. See `modules/scoring.py` if you need the exact formula.

Use `ranked` as the **ranked_list** for downstream steps. Take the first
`min(10, len(ranked))` entries.

---

## STEP 4 — Fetch OHLCV for ranked symbols

For each symbol in **ranked_list** (in rank order), call `get_ohlcv(symbol=<symbol>, days=30)`.

From each response, extract:
```
symbol:        response["symbol"]
latest_close:  response["data"][-1]["close"]               // last row = most recent date
dates:         [row["date"] for row in response["data"]]   // ascending, "YYYY-MM-DD"
closes:        [row["close"] for row in response["data"]]
volumes:       [row["volume"] for row in response["data"]]
```

> The response may contain fewer than 30 rows (e.g., trading holidays). Use whatever rows are returned — do not pad or fabricate data.

---

## STEP 5 — Fetch latest news from database

Call `select_news_for_dashboard(limit=10)`. The tool runs the mechanical
filters from Sprint 7 (`modules/news_filter.py`):
- Pass 1 (recency): expands 48h → 72h → 7d window until enough articles
- Pass 2 (source diversity): caps max 4 articles per source_site
- Formats `published_at` as `"DD/MM/YYYY HH:MM"` (already done — never ISO)
- Attaches `matched_symbol` via the same regex used at crawl time

Use the returned `articles` array directly. Each entry has:
```
{ rank, title, source_site, url, published_at, summary, category,
  symbol, matched_symbol }
```

Also returned: `window_used` ∈ `{"48h", "72h", "7d"}` so you can mention
the time horizon in `NEWS_SENTIMENT` if relevant.

**Your remaining job (judgment, not math)**: decide which of the returned
headlines are most market-moving. The tool already capped per-source diversity
and applied recency, but it did NOT rank by impact (earnings vs. M&A vs.
generic) — that's still your call. If you want fewer than 10 in the final
dashboard, drop the lowest-impact entries.

If `articles` is empty (no news in 7d, or query_db failed), set `NEWS_DATA = []`
and skip Steps 6 and 8. Check the response's `error` field for diagnostics.

---

## STEP 6 — Analyze headlines and assess sentiment

For each of the selected headlines from Step 5:

1. **Assign sentiment** (UPPERCASE):
   - `"POSITIVE"` — good news for the stock/market
   - `"NEGATIVE"` — bad news (losses, investigation, downturn, regulatory risk)
   - `"NEUTRAL"` — informational or mixed
2. **Write 1–2 sentences of analysis in Vietnamese** explaining why this headline matters for investors. Preserve all ticker symbols (VCB, FPT, etc.) and technical abbreviations (RSI, MACD, EPS) in English within Vietnamese text.

After processing all headlines, write an **overall news sentiment paragraph** (`NEWS_SENTIMENT`): 3–5 sentences in Vietnamese summarizing the dominant sentiment trend, key themes, and any notable outliers.

Store results:
- Add `sentiment` and `analysis` fields to each headline object → `NEWS_DATA`
- Store the paragraph → `NEWS_SENTIMENT`

---

## STEP 7 — Write the Vietnamese technical market commentary

Based **only** on technical signals and AI predictions from Step 2 (no news), write **3–5 sentences in Vietnamese** for `TECHNICAL_SUMMARY`.

Requirements:
- Reference specific symbols with their exact RSI values (e.g., "VCB có RSI 65.25")
- Name any MACD crosses (bullish or bearish) by symbol
- Where TimesFM predictions are available (`pred_direction` is not null):
  - Highlight symbols where TimesFM direction **aligns** with RSI/MACD (convergence strengthens the signal)
  - Flag symbols where TimesFM **contradicts** RSI/MACD (e.g., "RSI qua ban nhung TimesFM du bao BEARISH — tin hieu mau thuan")
  - Include confidence levels for notable predictions (e.g., "TimesFM du bao BULLISH voi do tin cay 72.5%")
- If all `pred_direction` values are null (service offline), omit prediction references — do not mention TimesFM at all
- Cross-reference against `SYMBOLS_DATA` before writing — do not invent or misattribute values
- End with a one-sentence overall market tone assessment
- Preserve ticker symbols and abbreviations (RSI, MACD, TimesFM) in English

---

## STEP 8 — Combined Technical + News + AI Prediction insights

Using technical signals (Step 2), news analysis (Step 6), and AI predictions (Step 2 `pred_*` fields), write a **holistic synthesis in Vietnamese** (3–5 sentences) for `COMBINED_INSIGHTS`.

Requirements:
- Show interaction between all three data sources:
  - **Triple alignment** (e.g., "FPT co MACD cat len, tin tuc loi nhuan tich cuc, VA TimesFM du bao BULLISH (72.5%) — tin hieu dong thuan manh")
  - **Partial alignment** (e.g., "VCB: RSI + MACD bullish va TimesFM BULLISH, nhung tin tuc trung tinh — theo xu huong ky thuat")
  - **Conflicts** (e.g., "HPG cho thay RSI qua ban nhung TimesFM du bao BEARISH voi do tin cay 80% — tin hieu mau thuan, can than trong")
- Identify symbols with highest prediction confidence and note whether it reinforces or contradicts other signals
- End with a combined outlook sentence

If `NEWS_DATA` is empty and all `pred_direction` are null:
  → `COMBINED_INSIGHTS` = `"Hôm nay không có dữ liệu tin tức và dự báo AI. Nhận định chỉ dựa trên phân tích kỹ thuật."`

If `NEWS_DATA` is empty but predictions are available:
  → Synthesize technicals + predictions only. Note the absence of news data.

If predictions are all null but news is available:
  → Synthesize technicals + news only. Do not mention TimesFM.

---

## STEP 9 — Generate Trade Setups

Adopt the persona of a **Senior Vietnamese Stock Trader with 20+ years of experience** in swing trading and positional trading, with deep knowledge of Vietnamese market microstructure, sector rotation, and price action.

Review all data from Steps 2–8. Generate **1 to 5 trade setups**. Only include setups where the tool returns `valid: true`. If no symbols qualify, set `TRADE_SETUPS = []`.

**Only use symbols present in `SYMBOLS_DATA`.** Do not invent symbols.

This step has TWO phases: judgment (you) → validation (tool). Don't merge them.

---

### Phase A — Judgment (your job, no tool call)

For each candidate symbol, decide:

| Field | What to pick | How |
|---|---|---|
| `symbol` | one from `SYMBOLS_DATA` | scan ALL symbols — your read of S/R + at least one strong signal (FF/Vol/Pred). Do NOT filter by composite score (see note below). |
| `direction` | `"LONG"` or `"SHORT"` | RSI/MACD/Pred posture + price action |
| `type` | `"SWING"` (3-5 trading days) or `"POSITIONAL"` (2-4 weeks) | timeframe of thesis |
| `timeframe` | Vietnamese e.g. `"3-5 ngày"`, `"2-4 tuần"` | matches `type` |
| `entry` | number | from Step 4 OHLCV — pick a real S/R level, not the closing price |
| `entry_type` | `"market"` \| `"limit"` \| `"breakout"` | how you'd execute |
| `sl` | number | LONG: below recent swing low. SHORT: above recent swing high. Must NOT equal entry. |
| `tp1` | number | Conservative target — usually next S/R |
| `tp2` | number | Ambitious target — must be beyond tp1 in same direction |
| `base_conviction` | INTEGER 1-10 | your raw read BEFORE Pred/FF/Vol adjustments. Be honest — adjustments will add/subtract |

> **Do not filter candidates by composite score.** A low-ranked symbol with one strong signal and clean S/R can produce a higher setup score (1-10) than a top-10 symbol with bad R:R. Composite score measures signal strength now; setup score measures trade-idea quality — different metrics. Scan the full watchlist.

You ALSO write the narrative fields (`entry_note`, `reasoning`, `invalidation`,
`technicals`, `prediction`, `fundamentals`) — these stay fully in your hands;
they're not part of the validation tool. Format them as before.

---

### Phase B — Validation (call the tool)

For each candidate, call:

```
compute_trade_setup_metrics(
  symbol=<your pick>,
  direction=<LONG|SHORT>,
  entry=<your pick>, sl=<your pick>, tp1=<your pick>, tp2=<your pick>,
  base_conviction=<your 1-10 integer>,
  pred_direction=<from bundle.raw>,
  pred_confidence=<from bundle.raw>,
  ff_label=<from bundle.raw>,
  ff_relative_mag=<from bundle.raw>,
  vol_label=<from bundle.raw>,
  vol_ratio_20d=<from bundle.raw>,
  rsi_value=<from bundle.raw>,
  rsi_label=<from bundle.raw>,
  macd_label=<from bundle.raw>,
  news_negative_count=<count of NEGATIVE-sentiment matched news for this symbol>,
)
```

Tool response shape:
```json
{
  "symbol": "FPT", "direction": "LONG", "valid": true,
  "rr": "1:1.4", "rr_value": 1.4, "passes_min_rr": true,
  "passes_short_gate": null,        // null for LONG; bool for SHORT
  "tp2_valid": true,
  "base_conviction": 7, "adjusted_score": 8, "position_pct": 5,
  "conviction_notes": ["TimesFM aligned (+1)", "STRONG_INFLOW aligned (+1)"],
  "error_msg": null
}
```

**If `valid: false`** → discard the setup. Read `error_msg` to learn why
(R:R too low, sl==entry, SHORT gate failed, adjusted_score < 5, etc.).

**If `valid: true`** → use the returned `rr`, `adjusted_score` (as `score`),
`position_pct`, and `conviction_notes` directly. Optionally weave the
`conviction_notes` Vietnamese tags (`"phien dot bien khoi ngoai"`,
`"khoi luong dot bien"`, `"khoi luong chua xac nhan"`) into your `reasoning`.

> **The tool's contract**: `base_conviction` is the integer you commit BEFORE
> calling. The tool adjusts ±1 per Pred/FF/Vol rule, then clamps to [1, 10].
> Don't try to second-guess by passing a higher base — the formula is
> `modules/scoring.py::apply_conviction_adjustments`, fully deterministic.

**Final setup schema** (after Phase A + B):
```
symbol, direction, type, timeframe, entry, entry_type, entry_note,
sl, tp1, tp2,
rr,             ← from tool
score,          ← from tool's adjusted_score
position_pct,   ← from tool
reasoning, invalidation, technicals, prediction, fundamentals
```

Where `technicals` follows the format:
`"RSI: X.XX (label), MACD: label, TimesFM: DIRECTION (XX.X%), Khoi ngoai: LABEL (Xd, room XX.X%), Vol: LABEL (X.XXx)"` (omit absent components).

Sort setups by `score` descending. Store as `TRADE_SETUPS`.

---

## STEP 9.5 — Special Interest deep-dive (conditional)

If `special_interest_list` from STEP 1 is empty, set `SPECIAL_INTEREST_DATA = []` and skip this step entirely.

Otherwise, for each symbol `s` in `special_interest_list` (iterate in user's priority order):

1. **Reuse the bundle for `s`** from the Step 3 `rank_watchlist` output (technicals, prediction, FF, Vol, score already there — no re-fetch needed). Special-interest symbols are guaranteed to be in the main watchlist (subset invariant enforced by `modules/watchlist.py`).

2. **Cache check (skip API + web if fresh):** call `get_special_interest_cache(symbol=s, max_age_hours=24)`. If `hit=true`, use the returned `bundle.fundamental` and `bundle.related_news` directly and jump to step 6 (trade setup). If `hit=false`, continue with steps 3-5 to rebuild the bundle.

3. **API fundamentals:**
   - `fetch_company_info(symbol=s)` → `industry`, `company_profile` / `business_summary`, `charter_capital` / `market_cap`
   - `fetch_financial_report(symbol=s, report="income", period="quarter")` → latest 4 rows (quarter, revenue, operating_profit, net_income) — convert to billions VND for readability.
   - **Per-symbol news** from the already-selected `NEWS_DATA` pool (Step 5): filter where `item.symbol === s || item.matched_symbol === s`, cap 5. Do NOT call `search_news` again.

4. **Web fallback for empty fields.** If ANY field below is empty/missing after step 3, use the built-in `WebSearch` tool (Anthropic) to fill them. Track the source of each field in `fundamental.source_notes[]` (list of strings like `"industry: API"` or `"quarters: web — <url>"`).

   | Missing field | `WebSearch` query template | Extract |
   |---|---|---|
   | `industry` or `business_summary` | `"{symbol} Việt Nam ngành nghề kinh doanh công ty"` | Ngành chính + 1 câu mô tả. |
   | `market_cap_bn_vnd` | `"{symbol} vốn hóa thị trường tỷ VND 2026"` | Số trong tỷ VND, hoặc null nếu không chắc chắn. |
   | `recent_quarters` (toàn bộ empty) | `"{symbol} doanh thu lợi nhuận sau thuế quý gần nhất 2026 2025"` | Tối đa 4 row; bỏ qua quarter không chắc nguồn. |
   | `related_news` (zero items từ pool) | `"{symbol} cổ phiếu tin tức mới nhất 2026"` | Tối đa 5 tin từ cafef / vneconomy / vietstock / ndh… với `url`, `source_site`, `title`, `published_at` (best-effort DD/MM/YYYY), `summary` 1-2 câu. |

   Rules:
   - Ưu tiên nguồn tiếng Việt. Không chế dữ liệu — field chưa chắc chắn → để null + ghi `"<field>: not found"` trong `source_notes`.
   - Cap 4 `WebSearch` calls / symbol. Nếu 1 search đã có đủ để fill nhiều field → reuse.
   - URL của news phải chuẩn và dẫn về nguồn chính (không phải Google result page).

5. **Cache write.** Sau khi hoàn tất steps 3-4:
   ```
   save_special_interest_cache(
     symbol=s,
     bundle_json=JSON.stringify({
       fundamental: { industry, market_cap_bn_vnd, business_summary, recent_quarters, source_notes },
       related_news: [ ... ]
     })
   )
   ```
   Skip this call if step 2 was a cache hit (data was already cached).

6. **Trade setup without score gate**: pick `direction`, `entry`, `sl`, `tp1`, `tp2`, `base_conviction` using the same S/R + price-action rules as Step 9. Then call:
   ```
   compute_trade_setup_metrics(
     symbol=s, direction=..., entry=..., sl=..., tp1=..., tp2=...,
     base_conviction=..., pred_direction=..., pred_confidence=...,
     ff_label=..., ff_relative_mag=..., vol_label=..., vol_ratio_20d=...,
     rsi_value=..., rsi_label=..., macd_label=...,
     news_negative_count=<count of NEGATIVE-sentiment items in related_news>,
     allow_low_score=True,     # <-- THE KEY DIFFERENCE vs. Step 9
   )
   ```
   - `valid=false` → discard the candidate (R:R or SHORT gate failed — low score alone does NOT fail anymore).
   - `valid=true` → take returned `rr`, `adjusted_score`, `position_pct`, `conviction_notes`. When `low_score_override=true`, surface as informational card (not a real signal).

7. **Narrative — 8-12 Vietnamese sentences (target 10)**: compose a single paragraph with this sentence distribution (±2 sentences tolerance):
   - 2 sentences — **technical**: RSI/MACD pose + FF streak + Volume ratio commentary
   - 2 sentences — **prediction**: TimesFM direction + 5d target + confidence (skip if prediction is null)
   - 2 sentences — **fundamental**: industry + latest-quarter revenue/profit trend + any notable YoY shift
   - 2 sentences — **news**: what happened in the last 14 days (use `related_news` — skip if empty)
   - 2 sentences — **thesis**: entry rationale tying everything together + primary risk / invalidation

   Preserve ticker symbols and technical abbreviations in English within the Vietnamese text (RSI, MACD, TimesFM, FF, SL, TP1, R:R).

8. Accumulate into `SPECIAL_INTEREST_DATA` using the schema below.

**`SPECIAL_INTEREST_DATA` schema (per entry):**
```js
{
  symbol:      "FPT",
  date:        "2026-04-20",
  close:       145300,
  score:       72.5,                   // from bundle.derived.score
  narrative:   "FPT duy trì...",       // 8-12 Vietnamese sentences
  fundamental: {
    industry:           "Công nghệ thông tin",
    market_cap_bn_vnd:  225400,         // optional; null if unknown
    business_summary:   "FPT là tập đoàn...",
    recent_quarters: [
      { quarter: "Q4/2025", revenue_bn: 16800, operating_profit_bn: 2350, net_income_bn: 1820 },
      // ...up to 4 rows, newest first
    ],
    source_notes: [                      // per-field provenance (API vs web)
      "industry: API",
      "quarters: web — https://vietstock.vn/..."
    ]
  },
  prediction: { direction, confidence, target_5d, change_pct },  // null fields OK
  technicals: { rsi_value, rsi_label, macd_label, ff_label, vol_label },
  trade_setup: {
    direction, entry, sl, tp1, tp2, rr,
    score:              7,               // base_conviction picked by Claude
    adjusted_score:     8,               // from tool
    position_pct:       5,               // 0 when low_score_override active
    conviction_notes:   [ "..." ],
    valid:              true,
    low_score_override: false,
    reasoning:          "RSI phá 50..." // 1-2 Vietnamese sentences
  },
  related_news: [
    { title, source_site, url, published_at, summary },           // up to 5
  ]
}
```

---

## PRE-STEP 10 CHECKLIST

Before generating HTML, verify that all of these are populated (non-null, non-empty unless explicitly allowed):

- [ ] `symbols_list` — at least 1 symbol
- [ ] `SYMBOLS_DATA` — one entry per symbol in symbols_list, errors recorded
- [ ] `OHLCV_DATA` — up to min(10, total) entries with dates/closes/volumes arrays
- [ ] `SCHEDULER_STATUS` — all 4 fields set (use "N/A" if no runs)
- [ ] `NEWS_DATA` — array (empty array `[]` is valid if DB returned no rows)
- [ ] `NEWS_SENTIMENT` — string (empty string `""` is valid if NEWS_DATA is empty)
- [ ] `TECHNICAL_SUMMARY` — non-empty Vietnamese string
- [ ] `COMBINED_INSIGHTS` — non-empty Vietnamese string
- [ ] `TRADE_SETUPS` — array (empty array `[]` is valid)
- [ ] `SPECIAL_INTEREST_DATA` — array (empty array `[]` is valid; when empty the whole section is hidden)
- [ ] `DASHBOARD_DATE` — derived from `SYMBOLS_DATA[0].date`, reformatted as `"DD/MM/YYYY"`
- [ ] `pred_direction` values — each is `null` (service down, valid) or one of `"BULLISH"` / `"BEARISH"` / `"NEUTRAL"`
- [ ] If any `pred_direction` is non-null, `pred_confidence` must be a number 0–100

If any required variable is missing, complete the missing step before proceeding.

---

## STEP 10 — Generate the complete HTML file

> **CRITICAL OUTPUT RULES:**
> - Output **exactly one** ` ```html ... ``` ` code block.
> - Do **not** output any text, explanation, or commentary before or after the code block.
> - Output the **complete** HTML file — do not truncate, summarize, or abbreviate it.
> - Preserve all CSS and JavaScript **exactly as written** in the template below.
> - Only replace the `/* fill in */` placeholders and the empty string/array literals in the DATA section.
> - If generation is interrupted, restart from `<!DOCTYPE html>` — do not emit a partial file.
> - All data must be embedded as JavaScript variables (no runtime fetches).
> - **String escaping (MANDATORY):** All string values in the DATA section must be valid JavaScript. Escape `"` as `\"`, `\` as `\\`, and backticks as `\`` inside template literals. News titles often contain Vietnamese quotation marks (`"..."`) — replace them with `\u201c` and `\u201d`. **A single unescaped quote will crash the entire dashboard.**
> - **HTML text must be plain UTF-8 (MANDATORY):** All Vietnamese text in HTML elements (headings, labels, table cells, `<span>`, `<div>`, etc.) must remain as **plain UTF-8 characters** — NEVER convert them to `\uXXXX` Unicode escapes. Unicode escapes like `\u1EA5t` only work inside `<script>` JavaScript strings; in HTML they render as literal text `\u1EA5t`, not `ất`. Only use `\uXXXX` escapes inside JavaScript string literals in the `<script>` DATA section.
> - Chart.js CDN only: `https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js`
> - File must work by double-clicking in Windows Explorer (no local server required).

---

### DATA VARIABLES

Embed data using these exact variable names and structures:

```javascript
// ── SYMBOLS_DATA ────────────────────────────────────────────────────
// All watchlist symbols, sorted by score descending.
// Errored symbols go at the end with score: null, error: true.
const SYMBOLS_DATA = [
  {
    symbol:          "VCB",
    date:            "2026-04-07",
    close:           123.45,
    rsi_value:       65.25,
    rsi_label:       "NEUTRAL",
    macd_value:      0.1234,
    macd_label:      "BULLISH_CROSS",
    score:           52.25,
    error:           false,
    pred_direction:  "BULLISH",       // or null if prediction unavailable
    pred_confidence: 72.5,            // or null
    pred_forecast_5d: [124.1, 124.5, 125.0, 124.8, 125.3],  // or null
    pred_range_low:  121.0,           // or null
    pred_range_high: 128.5,           // or null
    pred_model:      "timesfm-1.0-200m-pytorch",  // or null
    pred_target_5d:  125.3,           // pred_forecast_5d[-1], or null
    pred_change_pct: 1.50             // ((125.3 - 123.45) / 123.45 * 100), or null
  },
  // ... one entry per watchlist symbol
];

// ── OHLCV_DATA ───────────────────────────────────────────────────────
const OHLCV_DATA = [
  {
    symbol:       "FPT",
    rank:         1,
    score:        85.0,
    latest_close: 145.00,
    dates:        ["2026-03-10", "2026-03-11" /*, ...*/],
    closes:       [140.00, 141.50 /*, ...*/],
    volumes:      [1500000, 1200000 /*, ...*/]
  },
  // ... up to min(10, total) entries
];

// ── SCHEDULER_STATUS ─────────────────────────────────────────────────
const SCHEDULER_STATUS = {
  last_run_time:    "07/04/2026 15:02 ICT",
  symbols_success:  16,
  symbols_failed:   0,
  status:           "success"   // "success" | "partial" | "failed" | "N/A"
};

// ── NEWS_DATA ────────────────────────────────────────────────────────
// ⚠ ESCAPE all " inside title/analysis strings as \" or use Unicode \u201c \u201d
const NEWS_DATA = [
  {
    rank:         1,
    title:        "FPT đạt lợi nhuận kỷ lục quý I/2026",
    source_site:  "cafef",
    url:          "https://cafef.vn/...",
    published_at: "08/04/2026 13:30",   // DD/MM/YYYY HH:MM — always this format
    symbol:       "FPT",
    sentiment:    "POSITIVE",
    analysis:     "Kết quả kinh doanh vượt kỳ vọng..."
  },
  // ... up to 10 entries
];

// ── NEWS_SENTIMENT ───────────────────────────────────────────────────
const NEWS_SENTIMENT = `...overall news sentiment summary in Vietnamese...`;

// ── TECHNICAL_SUMMARY ────────────────────────────────────────────────
const TECHNICAL_SUMMARY = `...Vietnamese technical commentary...`;

// ── COMBINED_INSIGHTS ────────────────────────────────────────────────
const COMBINED_INSIGHTS = `...combined Technical + Fundamental analysis in Vietnamese...`;

// ── TRADE_SETUPS ─────────────────────────────────────────────────────
const TRADE_SETUPS = [
  {
    symbol:        "FPT",
    direction:     "LONG",
    type:          "SWING",
    timeframe:     "3-5 ngày",
    entry:         145.00,
    entry_type:    "limit",
    entry_note:    "Mua tại vùng hỗ trợ 144-145",
    sl:            140.00,
    tp1:           152.00,
    tp2:           158.00,
    rr:            "1:1.4",
    score:         8,
    position_pct:  5,
    reasoning:     "RSI 35 gần vùng quá bán, MACD cắt lên. TimesFM dự báo BULLISH (72.5%)...",
    invalidation:  "Phá vỡ hỗ trợ 140 với khối lượng lớn",
    technicals:    "RSI: 35.2 (OVERSOLD), MACD: BULLISH_CROSS, TimesFM: BULLISH (72.5%)",
    prediction:    "TimesFM: BULLISH (72.5%), 5d target: 152.3",  // or null
    fundamentals:  "Lợi nhuận Q1 vượt kỳ vọng 15%"
  },
  // ... 1-5 entries, sorted by score descending
];

// ── DASHBOARD_DATE ───────────────────────────────────────────────────
// Derived from SYMBOLS_DATA[0].date, reformatted as DD/MM/YYYY
const DASHBOARD_DATE = "07/04/2026";
```

---

### FULL HTML TEMPLATE

```html
<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>AIMTS Dashboard</title>
  <script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>
  <script src="https://cdnjs.cloudflare.com/ajax/libs/html2canvas/1.4.1/html2canvas.min.js"></script>
  <style>
    *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }
    body { font-family: system-ui, -apple-system, sans-serif; background: #f8fafc; color: #1e293b; font-size: 14px; }

    .container { max-width: 1200px; margin: 0 auto; padding: 24px 16px; }

    /* Header */
    .header { display: flex; align-items: center; justify-content: space-between; margin-bottom: 28px; flex-wrap: wrap; gap: 12px; }
    .header-title { font-size: 22px; font-weight: 700; color: #0f172a; }
    .header-title span { color: #2563eb; }
    .header-meta { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
    .badge { display: inline-flex; align-items: center; gap: 5px; padding: 4px 12px; border-radius: 999px; font-size: 12px; font-weight: 600; }
    .badge-success { background: #dcfce7; color: #166534; }
    .badge-partial  { background: #fef9c3; color: #854d0e; }
    .badge-failed   { background: #fee2e2; color: #991b1b; }
    .badge-na       { background: #f1f5f9; color: #64748b; }
    .header-detail  { font-size: 12px; color: #64748b; }

    /* Section */
    .section { background: white; border-radius: 12px; box-shadow: 0 1px 3px rgba(0,0,0,.07); margin-bottom: 20px; overflow: hidden; }
    .section-header { padding: 14px 20px; border-bottom: 1px solid #f1f5f9; display: flex; align-items: center; gap: 8px; }
    .section-title { font-size: 15px; font-weight: 600; color: #0f172a; }
    .section-body { padding: 20px; }

    /* Table */
    .table-wrap { overflow-x: auto; }
    table { width: 100%; border-collapse: collapse; font-size: 13px; }
    th { background: #f8fafc; color: #64748b; font-weight: 600; padding: 10px 12px; text-align: left; border-bottom: 1px solid #e2e8f0; white-space: nowrap; }
    td { padding: 9px 12px; border-bottom: 1px solid #f1f5f9; white-space: nowrap; }
    tr:last-child td { border-bottom: none; }
    tr:hover td { background: #f8fafc; }
    .sym { font-weight: 600; color: #1e40af; }

    /* Column group headers */
    .group-header th { text-align: center; font-size: 12px; font-weight: 700; padding: 6px 12px; border-bottom: 2px solid; }
    .group-rsi  { background: #dbeafe; color: #1e40af; border-color: #93c5fd !important; }
    .group-macd { background: #dcfce7; color: #166534; border-color: #86efac !important; }
    .group-ff   { background: #fef9c3; color: #854d0e; border-color: #fde047 !important; }
    .group-vol  { background: #ffedd5; color: #9a3412; border-color: #fdba74 !important; }
    .group-pred { background: #ede9fe; color: #5b21b6; border-color: #c4b5fd !important; }

    /* Column background tinting */
    th:nth-child(5), th:nth-child(6), td:nth-child(5), td:nth-child(6) { background-color: #eff6ff; }
    th:nth-child(7), th:nth-child(8), td:nth-child(7), td:nth-child(8) { background-color: #f0fdf4; }
    th:nth-child(9), th:nth-child(10), th:nth-child(11), td:nth-child(9), td:nth-child(10), td:nth-child(11) { background-color: #fefce8; }
    th:nth-child(12), th:nth-child(13), th:nth-child(14), td:nth-child(12), td:nth-child(13), td:nth-child(14) { background-color: #fff7ed; }
    th:nth-child(n+15), td:nth-child(n+15) { background-color: #faf5ff; }
    tr:hover td:nth-child(5), tr:hover td:nth-child(6) { background-color: #dbeafe; }
    tr:hover td:nth-child(7), tr:hover td:nth-child(8) { background-color: #dcfce7; }
    tr:hover td:nth-child(9), tr:hover td:nth-child(10), tr:hover td:nth-child(11) { background-color: #fef9c3; }
    tr:hover td:nth-child(12), tr:hover td:nth-child(13), tr:hover td:nth-child(14) { background-color: #ffedd5; }
    tr:hover td:nth-child(n+15) { background-color: #ede9fe; }
    .num { font-variant-numeric: tabular-nums; }

    /* Signal chips */
    .sig { display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 11px; font-weight: 600; }
    .sig-overbought    { background: #fee2e2; color: #991b1b; }
    .sig-oversold      { background: #dcfce7; color: #166534; }
    .sig-neutral       { background: #f1f5f9; color: #64748b; }
    .sig-bullish-cross { background: #bbf7d0; color: #166534; }
    .sig-bearish-cross { background: #fecaca; color: #991b1b; }
    .sig-error         { background: #f1f5f9; color: #94a3b8; font-style: italic; }

    /* Muted neutral glyph (replaces "Trung tính" / "Chưa xác nhận" to declutter the table) */
    .sig-muted { color: #cbd5e1; font-weight: 600; font-size: 13px; display: inline-block; min-width: 18px; text-align: center; }

    /* Row dimming when every signal column is neutral/missing */
    tr.row-all-neutral td { opacity: 0.65; }
    tr.row-all-neutral:hover td { opacity: 1; }

    /* Table legend block below the signals table */
    .table-legend { margin-top: 16px; padding: 12px 14px; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; font-size: 11px; color: #64748b; line-height: 1.6; }
    .legend-glyph-row { margin-bottom: 8px; padding-bottom: 8px; border-bottom: 1px dashed #e2e8f0; }
    .legend-glyph-row .sig-muted { margin-right: 6px; font-size: 14px; }
    .legend-indicators { list-style: none; padding-left: 0; display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 4px 18px; }
    .legend-indicators li { padding: 2px 0; }
    .legend-indicators strong { color: #334155; font-weight: 600; }

    /* Positive/negative number coloring */
    .num-positive { color: #16a34a; font-weight: 600; }
    .num-negative { color: #dc2626; font-weight: 600; }

    /* AI prediction chips */
    .sig-ai-bullish  { background: #d1fae5; color: #065f46; }
    .sig-ai-bearish  { background: #ffe4e6; color: #9f1239; }
    .sig-ai-neutral  { background: #f1f5f9; color: #64748b; }
    .sig-ai-na       { background: #f8fafc; color: #cbd5e1; font-style: italic; }

    /* Foreign Flow chips */
    .sig-ff-strong-inflow  { background: #bbf7d0; color: #166534; }
    .sig-ff-inflow         { background: #d1fae5; color: #065f46; }
    .sig-ff-outflow        { background: #fecaca; color: #991b1b; }
    .sig-ff-strong-outflow { background: #fee2e2; color: #991b1b; font-weight: 700; }
    .sig-ff-neutral        { background: #f1f5f9; color: #64748b; }

    /* Volume Confirmation chips */
    .sig-vol-strong-bullish { background: #bbf7d0; color: #166534; font-weight: 700; }
    .sig-vol-bullish        { background: #d1fae5; color: #065f46; }
    .sig-vol-bearish        { background: #fecaca; color: #991b1b; }
    .sig-vol-strong-bearish { background: #fee2e2; color: #991b1b; font-weight: 700; }
    .sig-vol-neutral        { background: #f1f5f9; color: #64748b; }

    /* Sentiment chips (news) */
    .sig-positive { background: #dcfce7; color: #166534; }
    .sig-negative { background: #fee2e2; color: #991b1b; }

    /* News section */
    .news-list { display: flex; flex-direction: column; gap: 0; }
    .news-item { display: grid; grid-template-columns: 36px 1fr auto; gap: 12px; align-items: start; padding: 12px 0; border-bottom: 1px solid #f1f5f9; }
    .news-item:last-child { border-bottom: none; }
    .news-rank { font-size: 13px; font-weight: 700; color: #64748b; text-align: center; padding-top: 2px; }
    .news-content { min-width: 0; }
    .news-title { font-size: 13px; font-weight: 600; color: #0f172a; margin-bottom: 4px; }
    .news-title a { color: inherit; text-decoration: none; }
    .news-title a:hover { color: #2563eb; text-decoration: underline; }
    .news-meta { font-size: 11px; color: #94a3b8; margin-bottom: 6px; }
    .news-analysis { font-size: 13px; color: #475569; line-height: 1.6; }
    .news-sentiment-badge { justify-self: start; padding-top: 2px; }
    .news-overall { margin-top: 16px; padding-top: 16px; border-top: 2px solid #e2e8f0; }

    /* Combined insights card */
    .combined-card { background: #fefce8; border: 1px solid #fde68a; border-radius: 8px; padding: 16px 20px; line-height: 1.75; color: #713f12; font-size: 14px; }

    /* Chart toggle */
    .chart-toggle { display: flex; gap: 8px; margin-bottom: 16px; }
    .toggle-btn { padding: 6px 18px; border: 1px solid #e2e8f0; border-radius: 6px; background: white; color: #64748b; font-size: 13px; font-weight: 500; cursor: pointer; transition: all .15s; }
    .toggle-btn:hover { border-color: #2563eb; color: #2563eb; }
    .toggle-btn.active { background: #2563eb; border-color: #2563eb; color: white; }

    /* Charts grid */
    .charts-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(360px, 1fr)); gap: 16px; }
    .chart-card { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 14px; }
    .chart-card.hidden { display: none; }
    .chart-title { font-size: 13px; font-weight: 600; color: #0f172a; margin-bottom: 10px; }
    .chart-wrap { position: relative; height: 200px; }

    /* AI summary */
    .ai-card { background: #f0f9ff; border: 1px solid #bae6fd; border-radius: 8px; padding: 16px 20px; line-height: 1.75; color: #0c4a6e; font-size: 14px; }

    /* Footer */
    .footer { text-align: center; font-size: 11px; color: #94a3b8; margin-top: 16px; }

    /* Export buttons */
    .export-btn { padding: 6px 16px; border: 1px solid #e2e8f0; border-radius: 6px; background: white; color: #64748b; font-size: 13px; font-weight: 500; cursor: pointer; transition: all .15s; }
    .export-btn:hover { border-color: #2563eb; color: #2563eb; }
    .export-btn:disabled { opacity: 0.5; cursor: not-allowed; }

    /* Trade Setups */
    .setups-disclaimer { background: #fef2f2; border: 1px solid #fecaca; border-radius: 8px; padding: 12px 16px; font-size: 12px; color: #991b1b; line-height: 1.6; margin-bottom: 16px; }
    .setups-grid { display: flex; flex-direction: column; gap: 16px; }
    .setups-empty { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 24px; text-align: center; color: #64748b; font-size: 14px; line-height: 1.6; }

    .setup-card { background: #faf5ff; border: 1px solid #e9d5ff; border-radius: 8px; padding: 16px 20px; }
    .setup-header { display: flex; align-items: center; gap: 12px; margin-bottom: 12px; flex-wrap: wrap; }
    .setup-symbol { font-size: 16px; font-weight: 700; color: #1e40af; }
    .setup-badges { display: flex; gap: 6px; }

    .sig-long  { background: #dcfce7; color: #166534; }
    .sig-short { background: #fee2e2; color: #991b1b; }
    .sig-swing { background: #e0e7ff; color: #3730a3; }
    .sig-positional { background: #fef3c7; color: #92400e; }

    .setup-score { display: flex; align-items: center; gap: 8px; margin-left: auto; }
    .score-bar { width: 80px; height: 8px; background: #e2e8f0; border-radius: 4px; overflow: hidden; }
    .score-fill { height: 100%; border-radius: 4px; }
    .score-fill-high   { background: #22c55e; }
    .score-fill-medium { background: #f59e0b; }
    .score-fill-low    { background: #ef4444; }
    .score-label { font-size: 13px; font-weight: 700; color: #581c87; }

    .setup-levels { display: grid; grid-template-columns: repeat(5, 1fr); gap: 8px; margin-bottom: 12px; }
    .level-item { background: white; border-radius: 6px; padding: 8px 10px; text-align: center; border: 1px solid #f1f5f9; }
    .level-label { display: block; font-size: 10px; font-weight: 600; color: #94a3b8; text-transform: uppercase; margin-bottom: 2px; }
    .level-value { display: block; font-size: 14px; font-weight: 600; font-variant-numeric: tabular-nums; }
    .level-note { display: block; font-size: 10px; color: #64748b; margin-top: 2px; }
    .level-entry .level-value { color: #2563eb; }
    .level-sl .level-value { color: #dc2626; }
    .level-tp1 .level-value, .level-tp2 .level-value { color: #16a34a; }
    .level-rr .level-value { color: #7c3aed; }

    .setup-meta { display: flex; gap: 16px; font-size: 12px; color: #64748b; margin-bottom: 10px; }
    .setup-reasoning { font-size: 13px; color: #475569; line-height: 1.6; margin-bottom: 8px; }
    .reasoning-tech, .reasoning-fund { font-size: 12px; color: #64748b; margin-bottom: 4px; }
    .reasoning-text { margin-top: 6px; }
    .setup-invalidation { font-size: 12px; color: #b91c1c; background: #fff1f2; border-radius: 4px; padding: 6px 10px; }

    /* Special Interest deep-dive */
    .special-intro { font-size: 12px; color: #64748b; margin-bottom: 16px; line-height: 1.6; }
    .special-grid { display: flex; flex-direction: column; gap: 20px; }
    .special-symbol-card { background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 10px; padding: 18px 22px; }
    .special-header { display: flex; align-items: center; gap: 12px; margin-bottom: 12px; flex-wrap: wrap; }
    .special-sym { font-size: 18px; font-weight: 700; color: #1e40af; }
    .special-close { font-size: 12px; color: #64748b; font-variant-numeric: tabular-nums; }
    .special-score-chip { margin-left: auto; padding: 3px 10px; border-radius: 999px; background: #e0e7ff; color: #3730a3; font-size: 12px; font-weight: 700; font-variant-numeric: tabular-nums; }
    .special-narrative { font-size: 14px; color: #1e293b; line-height: 1.75; margin-bottom: 14px; }
    .special-fundamental-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; margin-bottom: 14px; }
    @media (max-width: 720px) { .special-fundamental-grid { grid-template-columns: 1fr; } }
    .special-fund-block { background: white; border: 1px solid #e2e8f0; border-radius: 6px; padding: 10px 12px; }
    .special-fund-block h4 { font-size: 11px; font-weight: 700; color: #64748b; text-transform: uppercase; letter-spacing: 0.5px; margin-bottom: 6px; }
    .special-fund-block p { font-size: 12px; color: #1e293b; line-height: 1.5; }
    .special-fund-table { width: 100%; border-collapse: collapse; font-size: 12px; }
    .special-fund-table th, .special-fund-table td { padding: 4px 6px; border-bottom: 1px solid #f1f5f9; text-align: right; }
    .special-fund-table th:first-child, .special-fund-table td:first-child { text-align: left; }
    .special-fund-table th { color: #64748b; font-weight: 600; }
    .special-fund-table td { font-variant-numeric: tabular-nums; }
    .special-setup-wrapper { margin-bottom: 14px; }
    .special-setup-wrapper .setup-card { background: white; }
    .low-score-chip { display: inline-block; padding: 3px 10px; border-radius: 999px; background: #fef3c7; color: #92400e; font-size: 11px; font-weight: 700; margin-left: 8px; }
    .special-news-list { display: flex; flex-direction: column; gap: 0; border-top: 1px solid #dbeafe; padding-top: 10px; }
    .special-news-list h4 { font-size: 12px; color: #64748b; margin-bottom: 6px; text-transform: uppercase; letter-spacing: 0.5px; }
    .special-news-item { padding: 8px 0; border-bottom: 1px solid #f1f5f9; }
    .special-news-item:last-child { border-bottom: none; }
    .special-news-item a { color: #1e40af; text-decoration: none; font-weight: 600; font-size: 12px; }
    .special-news-item a:hover { text-decoration: underline; }
    .special-news-meta { font-size: 10px; color: #94a3b8; margin-top: 2px; }
    .special-news-empty { font-size: 12px; color: #94a3b8; font-style: italic; }
  </style>
</head>
<body>
<div class="container">

  <!-- HEADER -->
  <div class="header">
    <div class="header-title">AIMTS <span>Dashboard</span></div>
    <div class="header-meta">
      <span id="dash-date" style="font-size:13px;color:#64748b;font-weight:500;"></span>
      <span class="badge" id="sched-badge"></span>
      <span class="header-detail" id="sched-detail"></span>
      <button class="export-btn" id="png-btn" onclick="exportPNG()">⬇ Xuất PNG</button>
    </div>
  </div>

  <!-- SIGNALS TABLE -->
  <div class="section">
    <div class="section-header">
      <span>📊</span>
      <span class="section-title">Tín hiệu kỹ thuật</span>
    </div>
    <div class="section-body">
      <div class="table-wrap">
        <table>
          <thead>
            <tr class="group-header">
              <th colspan="4"></th>
              <th colspan="2" class="group-rsi">RSI</th>
              <th colspan="2" class="group-macd">MACD</th>
              <th colspan="3" class="group-ff">Khối Ngoại</th>
              <th colspan="3" class="group-vol">Khối Lượng</th>
              <th colspan="4" class="group-pred">Dự báo Time Series</th>
            </tr>
            <tr>
              <th>#</th>
              <th>Mã CK</th>
              <th>Ngày</th>
              <th>Giá đóng cửa</th>
              <th>RSI (14)</th>
              <th>Tín hiệu RSI</th>
              <th>MACD</th>
              <th>Tín hiệu MACD</th>
              <th>Tín hiệu KN</th>
              <th>Chuỗi</th>
              <th>Cường độ</th>
              <th>Tín hiệu Vol</th>
              <th>Vol/20d</th>
              <th>Chuỗi Vol</th>
              <th>Xu hướng</th>
              <th>Độ tin cậy</th>
              <th>Giá dự báo 5 phiên</th>
              <th>% thay đổi</th>
            </tr>
          </thead>
          <tbody id="signals-tbody"></tbody>
        </table>
      </div>
      <div class="table-legend">
        <div class="legend-glyph-row">
          <span class="sig-muted">—</span>
          <strong>= Trung tính / Chưa xác nhận.</strong> Để bảng dễ đọc, các tín hiệu trung tính hoặc chưa xác nhận được hiển thị bằng dấu gạch ngang màu xám thay cho chữ. Dòng có toàn bộ 5 chỉ số đều trung tính sẽ được làm mờ nhẹ.
        </div>
        <ul class="legend-indicators">
          <li><strong>RSI (14):</strong> chỉ số sức mạnh tương đối 14 phiên. &gt;70 = quá mua, &lt;30 = quá bán.</li>
          <li><strong>MACD (12,26,9):</strong> động lượng xu hướng. Cắt lên = tín hiệu tăng, cắt xuống = tín hiệu giảm.</li>
          <li><strong>Khối Ngoại:</strong> dòng tiền nhà đầu tư nước ngoài (mua ròng / bán ròng) kèm độ dài chuỗi và cường độ vs 20 phiên.</li>
          <li><strong>Khối Lượng:</strong> so sánh volume phiên vs trung bình 20 ngày (≥1.5x = có lực, ≥2.0x = đột biến).</li>
          <li><strong>Dự báo Time Series:</strong> mô hình TimesFM dự đoán giá 5 phiên tới + độ tin cậy + % thay đổi.</li>
        </ul>
      </div>
    </div>
  </div>

  <!-- OHLCV CHARTS -->
  <div class="section">
    <div class="section-header">
      <span>📈</span>
      <span class="section-title">Biểu đồ giá (30 ngày gần nhất)</span>
    </div>
    <div class="section-body">
      <div class="chart-toggle">
        <button class="toggle-btn active" data-n="3"  onclick="showTopN(3)">Top 3</button>
        <button class="toggle-btn"        data-n="5"  onclick="showTopN(5)">Top 5</button>
        <button class="toggle-btn"        data-n="10" onclick="showTopN(10)">Top 10</button>
      </div>
      <div class="charts-grid" id="charts-grid"></div>
    </div>
  </div>

  <!-- NEWS ANALYSIS -->
  <div class="section" id="news-section">
    <div class="section-header">
      <span>📰</span>
      <span class="section-title">Phân tích tin tức</span>
    </div>
    <div class="section-body">
      <div class="news-list" id="news-list"></div>
      <div class="news-overall ai-card" id="news-sentiment" style="display:none;"></div>
    </div>
  </div>

  <!-- TECHNICAL SUMMARY -->
  <div class="section">
    <div class="section-header">
      <span>🧠</span>
      <span class="section-title">Nhận định kỹ thuật</span>
    </div>
    <div class="section-body">
      <div class="ai-card" id="ai-summary"></div>
    </div>
  </div>

  <!-- COMBINED INSIGHTS -->
  <div class="section" id="combined-section">
    <div class="section-header">
      <span>🔗</span>
      <span class="section-title">Tổng hợp kỹ thuật, tin tức & dự báo Time Series</span>
    </div>
    <div class="section-body">
      <div class="combined-card" id="combined-insights"></div>
    </div>
  </div>

  <!-- TRADE SETUPS -->
  <div class="section" id="setups-section">
    <div class="section-header">
      <span>💼</span>
      <span class="section-title">Thiết lập giao dịch tham khảo</span>
    </div>
    <div class="section-body">
      <div class="setups-disclaimer">
        ⚠️ Đây là phân tích tham khảo từ góc nhìn kỹ thuật và cơ bản, KHÔNG phải khuyến nghị đầu tư.
        Mọi quyết định giao dịch là trách nhiệm của nhà đầu tư.
        Luôn quản lý rủi ro và chỉ đầu tư số tiền bạn có thể chấp nhận mất.
      </div>
      <div class="setups-grid" id="setups-grid"></div>
      <div class="setups-empty" id="setups-empty" style="display:none;">
        Hôm nay không có thiết lập giao dịch nào đạt mức tin cậy tối thiểu (5/10).
        Đứng ngoài thị trường cũng là một chiến lược.
      </div>
    </div>
  </div>

  <!-- SPECIAL INTEREST DEEP-DIVE -->
  <div class="section" id="special-interest-section" style="display:none;">
    <div class="section-header">
      <span>⭐</span>
      <span class="section-title">Phân tích chuyên sâu (Special Interest)</span>
    </div>
    <div class="section-body">
      <div class="special-intro">
        Các mã được đánh dấu ưu tiên theo dõi. Nội dung gồm tổng hợp kỹ thuật, thông tin cơ bản, dự báo TimesFM, tin tức liên quan, và thiết lập giao dịch tham khảo (được hiển thị dù điểm thấp — đánh dấu "Điểm thấp" là chỉ báo tham khảo, không phải khuyến nghị).
      </div>
      <div class="special-grid" id="special-grid"></div>
    </div>
  </div>

  <div class="footer">AIMTS · Tạo lúc <span id="gen-time"></span></div>
</div>

<script>
// ═══════════════════════════════════════════════════════════════
//  DATA  (replaced by Claude at generation time)
// ═══════════════════════════════════════════════════════════════
const SYMBOLS_DATA = [ /* fill in */ ];
const OHLCV_DATA   = [ /* fill in */ ];
const SCHEDULER_STATUS = { /* fill in */ };
const NEWS_DATA    = [ /* fill in */ ];
const NEWS_SENTIMENT = ``;
const TECHNICAL_SUMMARY = ``;
const COMBINED_INSIGHTS = ``;
const TRADE_SETUPS = [ /* fill in */ ];
const SPECIAL_INTEREST_DATA = [ /* fill in — empty array keeps the section hidden */ ];
const DASHBOARD_DATE = "";

// ═══════════════════════════════════════════════════════════════
//  LOOKUP TABLES
// ═══════════════════════════════════════════════════════════════
const SIG_CSS = {
  OVERBOUGHT:    "sig-overbought",
  OVERSOLD:      "sig-oversold",
  NEUTRAL:       "sig-neutral",
  BULLISH_CROSS: "sig-bullish-cross",
  BEARISH_CROSS: "sig-bearish-cross"
};
const SIG_VI = {
  OVERBOUGHT:    "Quá mua",
  OVERSOLD:      "Quá bán",
  NEUTRAL:       "Trung tính",
  BULLISH_CROSS: "Cắt lên",
  BEARISH_CROSS: "Cắt xuống"
};
const PRED_CSS = {
  BULLISH: "sig-ai-bullish",
  BEARISH: "sig-ai-bearish",
  NEUTRAL: "sig-ai-neutral"
};
const PRED_VI = {
  BULLISH: "Tăng",
  BEARISH: "Giảm",
  NEUTRAL: "Đi ngang"
};
const FF_CSS = {
  STRONG_INFLOW:  "sig-ff-strong-inflow",
  INFLOW:         "sig-ff-inflow",
  OUTFLOW:        "sig-ff-outflow",
  STRONG_OUTFLOW: "sig-ff-strong-outflow",
  NEUTRAL:        "sig-ff-neutral"
};
const FF_VI = {
  STRONG_INFLOW:  "Mua ròng mạnh",
  INFLOW:         "Mua ròng",
  OUTFLOW:        "Bán ròng",
  STRONG_OUTFLOW: "Bán ròng mạnh",
  NEUTRAL:        "Trung tính"
};
const VOL_CSS = {
  STRONG_BULLISH: "sig-vol-strong-bullish",
  BULLISH:        "sig-vol-bullish",
  BEARISH:        "sig-vol-bearish",
  STRONG_BEARISH: "sig-vol-strong-bearish",
  NEUTRAL:        "sig-vol-neutral"
};
const VOL_VI = {
  STRONG_BULLISH: "Tăng mạnh",
  BULLISH:        "Tăng có lực",
  BEARISH:        "Giảm có lực",
  STRONG_BEARISH: "Giảm mạnh",
  NEUTRAL:        "Chưa xác nhận"
};
const SENTIMENT_CSS = {
  POSITIVE: "sig-positive",
  NEGATIVE: "sig-negative",
  NEUTRAL:  "sig-neutral"
};
const SENTIMENT_VI = {
  POSITIVE: "Tích cực",
  NEGATIVE: "Tiêu cực",
  NEUTRAL:  "Trung tính"
};

// ═══════════════════════════════════════════════════════════════
//  RENDER FUNCTIONS
// ═══════════════════════════════════════════════════════════════
function renderHeader() {
  document.getElementById("dash-date").textContent = DASHBOARD_DATE;
  const s = SCHEDULER_STATUS;
  const badge  = document.getElementById("sched-badge");
  const detail = document.getElementById("sched-detail");
  const map = { success: ["badge-success", "● Scheduler OK"], partial: ["badge-partial", "◑ Một phần"], failed: ["badge-failed", "✕ Lỗi"], "N/A": ["badge-na", "Chưa có dữ liệu"] };
  const [cls, txt] = map[s.status] || map["N/A"];
  badge.className = "badge " + cls;
  badge.textContent = txt;
  if (s.status !== "N/A") {
    detail.textContent = s.last_run_time + " · ✓" + s.symbols_success + " ✗" + s.symbols_failed;
  }
}

function renderTable() {
  const tbody = document.getElementById("signals-tbody");
  const MUTED = '<span class="sig-muted">\u2014</span>';
  const isNeutralSignal = v => v == null || v === "" || v === "NEUTRAL" || v === "N/A";
  const chipOrMuted = (label, cssMap, viMap) => {
    if (isNeutralSignal(label)) return MUTED;
    const css = cssMap[label] || "sig-neutral";
    const vi  = viMap[label] || label;
    return `<span class="sig ${css}">${vi}</span>`;
  };
  SYMBOLS_DATA.forEach((row, i) => {
    const tr = document.createElement("tr");
    if (row.error) {
      tr.innerHTML = `<td>${i+1}</td><td class="sym">${row.symbol}</td><td colspan="16"><span class="sig sig-error">Không có dữ liệu</span></td>`;
    } else {
      // Tag row if every signal column is neutral/missing — visually de-emphasized
      const allNeutral =
        isNeutralSignal(row.rsi_label) &&
        isNeutralSignal(row.macd_label) &&
        isNeutralSignal(row.ff_label) &&
        isNeutralSignal(row.vol_label) &&
        isNeutralSignal(row.pred_direction);
      if (allNeutral) tr.classList.add("row-all-neutral");

      const rsiChip = chipOrMuted(row.rsi_label, SIG_CSS, SIG_VI);
      const macdChip = chipOrMuted(row.macd_label, SIG_CSS, SIG_VI);
      const ffChip  = chipOrMuted(row.ff_label, FF_CSS, FF_VI);
      const volChip = chipOrMuted(row.vol_label, VOL_CSS, VOL_VI);
      // Prediction: null (service offline) keeps the italic N/A chip to stay distinct from "NEUTRAL"
      const predChip = row.pred_direction == null
        ? '<span class="sig sig-ai-na">N/A</span>'
        : chipOrMuted(row.pred_direction, PRED_CSS, PRED_VI);

      const ffStreak = row.ff_streak != null ? (row.ff_streak > 0 ? "+" : "") + row.ff_streak + "d" : MUTED;
      const ffMag = row.ff_relative_mag != null ? row.ff_relative_mag.toFixed(2) + "x" : MUTED;
      const ffMagCls = row.ff_relative_mag != null && row.ff_relative_mag > 2.0 ? "num-negative" : "";
      const vRatio = row.vol_ratio_20d != null ? row.vol_ratio_20d.toFixed(2) + "x" : MUTED;
      const vRatioCls = row.vol_ratio_20d != null && row.vol_ratio_20d >= 2.0 ? "num-positive" : "";
      const vStreak = row.vol_streak != null ? (row.vol_streak > 0 ? "+" : "") + row.vol_streak + "d" : MUTED;
      const pConf = row.pred_confidence != null ? row.pred_confidence.toFixed(1) + "%" : MUTED;
      tr.innerHTML = `
        <td>${i+1}</td>
        <td class="sym">${row.symbol}</td>
        <td>${row.date}</td>
        <td class="num">${row.close.toLocaleString("vi-VN")}</td>
        <td class="num">${row.rsi_value.toFixed(2)}</td>
        <td>${rsiChip}</td>
        <td class="num">${row.macd_value.toFixed(4)}</td>
        <td>${macdChip}</td>
        <td>${ffChip}</td>
        <td class="num">${ffStreak}</td>
        <td class="num ${ffMagCls}">${ffMag}</td>
        <td>${volChip}</td>
        <td class="num ${vRatioCls}">${vRatio}</td>
        <td class="num">${vStreak}</td>
        <td>${predChip}</td>
        <td class="num">${pConf}</td>
        <td class="num">${row.pred_target_5d != null ? row.pred_target_5d.toLocaleString("vi-VN") : MUTED}</td>
        <td class="num ${row.pred_change_pct != null ? (row.pred_change_pct >= 0 ? "num-positive" : "num-negative") : ""}">${row.pred_change_pct != null ? (row.pred_change_pct >= 0 ? "+" : "") + row.pred_change_pct.toFixed(2) + "%" : MUTED}</td>`;
    }
    tbody.appendChild(tr);
  });
}

function renderCharts() {
  const grid = document.getElementById("charts-grid");
  OHLCV_DATA.forEach((item, idx) => {
    const card = document.createElement("div");
    card.className = "chart-card" + (idx >= 3 ? " hidden" : "");
    card.dataset.rank = idx + 1;
    card.innerHTML = `
      <div class="chart-title">${item.symbol} &nbsp;·&nbsp; ${item.latest_close.toLocaleString("vi-VN")} &nbsp;·&nbsp; <span style="color:#64748b;font-weight:400">Rank #${item.rank}</span></div>
      <div class="chart-wrap"><canvas id="c-${item.symbol}"></canvas></div>`;
    grid.appendChild(card);

    new Chart(document.getElementById("c-" + item.symbol).getContext("2d"), {
      data: {
        labels: item.dates,
        datasets: [
          {
            type: "line",
            label: "Giá đóng cửa",
            data: item.closes,
            borderColor: "#2563eb",
            backgroundColor: "rgba(37,99,235,0.07)",
            fill: true,
            yAxisID: "y",
            tension: 0.25,
            pointRadius: 2,
            pointHoverRadius: 5
          },
          {
            type: "bar",
            label: "Khối lượng",
            data: item.volumes,
            backgroundColor: "rgba(148,163,184,0.35)",
            yAxisID: "y1"
          }
        ]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        plugins: { legend: { display: false } },
        scales: {
          x: { ticks: { maxTicksLimit: 8, font: { size: 10 } }, grid: { display: false } },
          y: {
            type: "linear", position: "left",
            ticks: { font: { size: 10 } },
            title: { display: true, text: "Giá (nghìn đ)", font: { size: 10 } }
          },
          y1: {
            type: "linear", position: "right",
            grid: { drawOnChartArea: false },
            ticks: {
              font: { size: 9 },
              callback: v => v >= 1e6 ? (v/1e6).toFixed(1)+"M" : v >= 1e3 ? (v/1e3).toFixed(0)+"K" : v
            },
            title: { display: true, text: "KL", font: { size: 10 } }
          }
        }
      }
    });
  });
}

function renderNews() {
  const section = document.getElementById("news-section");
  const combinedSection = document.getElementById("combined-section");
  if (!NEWS_DATA || NEWS_DATA.length === 0) {
    section.style.display = "none";
    combinedSection.style.display = "none";
    return;
  }
  const list = document.getElementById("news-list");
  NEWS_DATA.forEach(item => {
    const sCss = SENTIMENT_CSS[item.sentiment] || "sig-neutral";
    const sLbl = SENTIMENT_VI[item.sentiment]  || item.sentiment;
    const symbolTag = item.symbol ? ` · <span class="sym">${item.symbol}</span>` : "";
    const div = document.createElement("div");
    div.className = "news-item";
    div.innerHTML = `
      <div class="news-rank">${item.rank}</div>
      <div class="news-content">
        <div class="news-title"><a href="${item.url}" target="_blank" rel="noopener">${item.title}</a></div>
        <div class="news-meta">${item.source_site} · ${item.published_at}${symbolTag}</div>
        <div class="news-analysis">${item.analysis}</div>
      </div>
      <div class="news-sentiment-badge"><span class="sig ${sCss}">${sLbl}</span></div>`;
    list.appendChild(div);
  });
  if (NEWS_SENTIMENT) {
    const overall = document.getElementById("news-sentiment");
    overall.textContent = NEWS_SENTIMENT;
    overall.style.display = "block";
  }
}

function renderSetups() {
  const section = document.getElementById("setups-section");
  if (!TRADE_SETUPS || TRADE_SETUPS.length === 0) {
    document.getElementById("setups-grid").style.display = "none";
    document.getElementById("setups-empty").style.display = "block";
    return;
  }
  const grid = document.getElementById("setups-grid");
  const ENTRY_VI = { market: "Lệnh thị trường", limit: "Lệnh giới hạn", breakout: "Mua khi breakout" };
  const DIR_CSS  = { LONG: "sig-long", SHORT: "sig-short" };
  const DIR_VI   = { LONG: "MUA", SHORT: "BÁN" };
  const TYPE_CSS = { SWING: "sig-swing", POSITIONAL: "sig-positional" };
  const TYPE_VI  = { SWING: "Swing", POSITIONAL: "Positional" };

  TRADE_SETUPS.forEach(s => {
    const scorePct = s.score * 10;
    const fillCls = s.score >= 8 ? "score-fill-high" : s.score >= 5 ? "score-fill-medium" : "score-fill-low";
    const predHtml = s.prediction
      ? `<div class="reasoning-tech">🤖 ${s.prediction}</div>`
      : "";
    const fundHtml = s.fundamentals
      ? `<div class="reasoning-fund">📰 ${s.fundamentals}</div>`
      : "";
    const card = document.createElement("div");
    card.className = "setup-card";
    card.innerHTML = `
      <div class="setup-header">
        <div class="setup-symbol">${s.symbol}</div>
        <div class="setup-badges">
          <span class="sig ${DIR_CSS[s.direction]}">${DIR_VI[s.direction]}</span>
          <span class="sig ${TYPE_CSS[s.type]}">${TYPE_VI[s.type]}</span>
        </div>
        <div class="setup-score">
          <div class="score-bar"><div class="score-fill ${fillCls}" style="width:${scorePct}%"></div></div>
          <span class="score-label">${s.score}/10</span>
        </div>
      </div>
      <div class="setup-levels">
        <div class="level-item level-entry">
          <span class="level-label">Entry</span>
          <span class="level-value">${s.entry.toLocaleString("vi-VN")}</span>
          <span class="level-note">${ENTRY_VI[s.entry_type] || s.entry_type}</span>
        </div>
        <div class="level-item level-sl">
          <span class="level-label">Stop Loss</span>
          <span class="level-value">${s.sl.toLocaleString("vi-VN")}</span>
        </div>
        <div class="level-item level-tp1">
          <span class="level-label">TP1</span>
          <span class="level-value">${s.tp1.toLocaleString("vi-VN")}</span>
        </div>
        <div class="level-item level-tp2">
          <span class="level-label">TP2</span>
          <span class="level-value">${s.tp2.toLocaleString("vi-VN")}</span>
        </div>
        <div class="level-item level-rr">
          <span class="level-label">R:R</span>
          <span class="level-value">${s.rr}</span>
        </div>
      </div>
      <div class="setup-meta">
        <span>⏱ ${s.timeframe}</span>
        <span>💰 ${s.position_pct}% danh mục</span>
      </div>
      <div class="setup-reasoning">
        <div class="reasoning-tech">📊 ${s.technicals}</div>
        ${predHtml}
        ${fundHtml}
        <div class="reasoning-text">${s.reasoning}</div>
      </div>
      <div class="setup-invalidation">❌ Hủy bỏ nếu: ${s.invalidation}</div>`;
    grid.appendChild(card);
  });
}

function renderSpecialInterest() {
  const section = document.getElementById("special-interest-section");
  if (!SPECIAL_INTEREST_DATA || SPECIAL_INTEREST_DATA.length === 0) {
    section.style.display = "none";
    return;
  }
  section.style.display = "";
  const grid = document.getElementById("special-grid");
  const DIR_CSS  = { LONG: "sig-long", SHORT: "sig-short" };
  const DIR_VI   = { LONG: "MUA", SHORT: "BÁN" };
  const ENTRY_VI = { market: "Lệnh thị trường", limit: "Lệnh giới hạn", breakout: "Mua khi breakout" };
  const fmtBn = v => v != null ? v.toLocaleString("vi-VN") + " tỷ" : "—";

  SPECIAL_INTEREST_DATA.forEach(item => {
    const fd = item.fundamental || {};
    const ts = item.trade_setup || null;
    const news = Array.isArray(item.related_news) ? item.related_news : [];
    const quarters = Array.isArray(fd.recent_quarters) ? fd.recent_quarters : [];
    const scoreChipTone = item.score >= 60 ? "sig-ff-inflow"
                         : item.score >= 40 ? "sig-neutral"
                         : "sig-ff-outflow";

    // Fundamental block
    const industryLine = fd.industry ? `<p><strong>Ngành:</strong> ${fd.industry}</p>` : "";
    const capLine = fd.market_cap_bn_vnd != null
      ? `<p><strong>Vốn hóa:</strong> ${fd.market_cap_bn_vnd.toLocaleString("vi-VN")} tỷ VND</p>`
      : "";
    const summaryLine = fd.business_summary
      ? `<p>${fd.business_summary}</p>`
      : "";
    const quarterRows = quarters.map(q => `
      <tr>
        <td>${q.quarter || "—"}</td>
        <td>${fmtBn(q.revenue_bn)}</td>
        <td>${fmtBn(q.operating_profit_bn)}</td>
        <td>${fmtBn(q.net_income_bn)}</td>
      </tr>`).join("");
    const quarterBlock = quarters.length ? `
      <table class="special-fund-table">
        <thead>
          <tr><th>Quý</th><th>Doanh thu</th><th>LN hoạt động</th><th>LNST</th></tr>
        </thead>
        <tbody>${quarterRows}</tbody>
      </table>` : `<p class="special-news-empty">Không có dữ liệu tài chính gần nhất.</p>`;

    // Trade setup block (reuse setup-card structure; add low-score chip if needed)
    let setupHtml = "";
    if (ts && ts.valid) {
      const scorePct = (ts.adjusted_score || 0) * 10;
      const fillCls = (ts.adjusted_score || 0) >= 8 ? "score-fill-high"
                     : (ts.adjusted_score || 0) >= 5 ? "score-fill-medium"
                     : "score-fill-low";
      const lowChip = ts.low_score_override
        ? `<span class="low-score-chip">Điểm thấp — tham khảo</span>` : "";
      const notes = Array.isArray(ts.conviction_notes) && ts.conviction_notes.length
        ? `<div class="reasoning-tech">📝 ${ts.conviction_notes.join(" · ")}</div>` : "";
      setupHtml = `
        <div class="setup-card">
          <div class="setup-header">
            <div class="setup-symbol">${item.symbol}</div>
            <div class="setup-badges">
              <span class="sig ${DIR_CSS[ts.direction] || ""}">${DIR_VI[ts.direction] || ts.direction}</span>
              ${lowChip}
            </div>
            <div class="setup-score">
              <div class="score-bar"><div class="score-fill ${fillCls}" style="width:${scorePct}%"></div></div>
              <span class="score-label">${ts.adjusted_score ?? ts.score ?? 0}/10</span>
            </div>
          </div>
          <div class="setup-levels">
            <div class="level-item level-entry">
              <span class="level-label">Entry</span>
              <span class="level-value">${ts.entry != null ? ts.entry.toLocaleString("vi-VN") : "—"}</span>
            </div>
            <div class="level-item level-sl">
              <span class="level-label">Stop Loss</span>
              <span class="level-value">${ts.sl != null ? ts.sl.toLocaleString("vi-VN") : "—"}</span>
            </div>
            <div class="level-item level-tp1">
              <span class="level-label">TP1</span>
              <span class="level-value">${ts.tp1 != null ? ts.tp1.toLocaleString("vi-VN") : "—"}</span>
            </div>
            <div class="level-item level-tp2">
              <span class="level-label">TP2</span>
              <span class="level-value">${ts.tp2 != null ? ts.tp2.toLocaleString("vi-VN") : "—"}</span>
            </div>
            <div class="level-item level-rr">
              <span class="level-label">R:R</span>
              <span class="level-value">${ts.rr || "—"}</span>
            </div>
          </div>
          <div class="setup-meta">
            <span>💰 ${ts.position_pct}% danh mục</span>
          </div>
          ${notes}
          <div class="reasoning-text">${ts.reasoning || ""}</div>
        </div>`;
    }

    // Related news
    const newsItems = news.map(n => `
      <div class="special-news-item">
        <a href="${n.url}" target="_blank" rel="noopener">${n.title}</a>
        <div class="special-news-meta">${n.source_site} · ${n.published_at}</div>
      </div>`).join("");
    const newsBlock = news.length
      ? `<div class="special-news-list"><h4>Tin liên quan</h4>${newsItems}</div>`
      : `<div class="special-news-list"><h4>Tin liên quan</h4><div class="special-news-empty">Không có tin liên quan trong 14 ngày gần nhất.</div></div>`;

    const card = document.createElement("article");
    card.className = "special-symbol-card";
    card.innerHTML = `
      <header class="special-header">
        <span class="special-sym">${item.symbol}</span>
        <span class="special-close">Giá đóng cửa ${item.close != null ? item.close.toLocaleString("vi-VN") : "—"} · ${DASHBOARD_DATE}</span>
        <span class="special-score-chip ${scoreChipTone}">Điểm ${(item.score ?? 0).toFixed(1)}/100</span>
      </header>
      <div class="special-narrative">${item.narrative || ""}</div>
      <div class="special-fundamental-grid">
        <div class="special-fund-block">
          <h4>Thông tin cơ bản</h4>
          ${industryLine}${capLine}${summaryLine || '<p class="special-news-empty">Chưa có mô tả.</p>'}
        </div>
        <div class="special-fund-block">
          <h4>Kết quả quý gần nhất (tỷ VND)</h4>
          ${quarterBlock}
        </div>
      </div>
      <div class="special-setup-wrapper">${setupHtml}</div>
      ${newsBlock}`;
    grid.appendChild(card);
  });
}

function showTopN(n) {
  const total = OHLCV_DATA.length;
  document.querySelectorAll(".chart-card").forEach(card => {
    card.classList.toggle("hidden", parseInt(card.dataset.rank) > n);
  });
  document.querySelectorAll(".toggle-btn").forEach(btn => {
    btn.classList.toggle("active", parseInt(btn.dataset.n) === n);
    const btnN = parseInt(btn.dataset.n);
    btn.disabled = btnN > total;
    btn.style.opacity = btnN > total ? "0.4" : "1";
  });
}

function exportPNG() {
  const btn = document.getElementById("png-btn");
  btn.disabled = true;
  btn.textContent = "Đang xuất...";
  showTopN(10);
  setTimeout(() => {
    html2canvas(document.querySelector(".container"), {
      scale: 2,
      useCORS: true,
      backgroundColor: "#f8fafc"
    }).then(canvas => {
      const link = document.createElement("a");
      const dateStr = DASHBOARD_DATE.replace(/\//g, "");
      link.download = "dashboard_" + dateStr + ".png";
      link.href = canvas.toDataURL("image/png");
      link.click();
      btn.disabled = false;
      btn.textContent = "⬇ Xuất PNG";
    }).catch(() => {
      btn.disabled = false;
      btn.textContent = "⬇ Xuất PNG";
    });
  }, 500);
}

window.onload = function () {
  renderHeader();
  renderTable();
  renderCharts();
  renderNews();
  renderSetups();
  renderSpecialInterest();
  document.getElementById("ai-summary").textContent = TECHNICAL_SUMMARY;
  document.getElementById("combined-insights").textContent = COMBINED_INSIGHTS;
  document.getElementById("gen-time").textContent = new Date().toLocaleString("vi-VN");
  const total = OHLCV_DATA.length;
  document.querySelectorAll(".toggle-btn").forEach(btn => {
    const n = parseInt(btn.dataset.n);
    if (n > total) { btn.disabled = true; btn.style.opacity = "0.4"; }
  });
};
</script>
</body>
</html>
```

> **IMPORTANT: DO NOT call `send_telegram` automatically.**
> The user will review the dashboard HTML first. Only send to Telegram when the user explicitly asks for it in a follow-up message.

=== PROMPT END ===
