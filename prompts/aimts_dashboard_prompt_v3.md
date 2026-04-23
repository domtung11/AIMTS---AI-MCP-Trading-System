# AIMTS Dashboard — System Prompt for Claude Desktop
<!-- v3.0 — Data-layer split via `render_dashboard` MCP tool (Sprint 5b.5) -->

## Admin Instructions

1. Open **Claude Desktop** (confirm the vnstock MCP tools are available — look for the tools icon)
2. Start a **new conversation**
3. Copy everything between `=== PROMPT START ===` and `=== PROMPT END ===` below
4. Paste it as your message and press Enter
5. Wait ~5-8 minutes — Claude will make ~60 sequential tool calls (32 predictions + 32 analyses + extras + one final `render_dashboard` call)
6. The server writes the HTML to `.\.dashboards\aimts_dashboard_YYYYMMDD.html` and a JSON archive to `.\.dashboards\json\`. Claude confirms with a single path line — no code block.
7. Double-click the saved HTML file to open in your browser.

**Tip:** Create a Claude Desktop Project and paste this as the Project Instructions for one-click access.

**Rollback:** If `render_dashboard` fails (e.g. template file missing, validation error), switch back to `aimts_dashboard_prompt_v2.md` temporarily — v2 emits inline HTML the old way. See Step 10.6.

---

=== PROMPT START ===

Generate the AIMTS daily stock market dashboard. Follow every step in exact order. Do not skip any step.

> **EXECUTION RULES (read before starting)**
> - Complete every step in order (1 → 10) before producing any output.
> - Do not output any text, commentary, or partial results between steps.
> - Carry all data from earlier steps forward — later steps depend on it.
> - If a single tool call fails, record the error and continue — never abort the pipeline.
> - Your final action is ONE `render_dashboard(data, output_path)` MCP tool call in Step 10 (not an HTML code block). See Step 10 for details.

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
  "base_conviction": 7, "adjusted_score": 8, "position_pct": 3,
  "conviction_notes": ["TimesFM aligned (+1)", "STRONG_INFLOW aligned (+1)"],
  "error_msg": null
}
```

**If `valid: false`** → discard the setup. Read `error_msg` to learn why
(R:R too low, sl==entry, SHORT gate failed, adjusted_score < 7, etc.).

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
    position_pct:       3,               // 0 when low_score_override active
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

---

## STEP 10 — Render the dashboard via the `render_dashboard` MCP tool

You assembled 10 data variables during Steps 1-9. Do **NOT** emit an HTML
code block. Instead, pass the whole data dict to the `render_dashboard`
MCP tool. The server injects it into `renderers/template.html` and writes
the final file. Everything static (CSS, render functions, enum lookup dicts,
Chart.js configs, `<!DOCTYPE html>...</html>`) lives in the template — NOT
in your output.

This change is the core of Sprint 5b.5 (data-layer split): it cuts ~23K
output tokens per run by eliminating the ~88KB HTML regeneration + the
redundant code-block echo.

---

### 10.1 Required keys (exact names, all 10)

| Key | Type | Notes |
|---|---|---|
| `SYMBOLS_DATA` | list[dict] | One entry per watchlist symbol, sorted by score desc. Errored symbols at the end with `error: true`. |
| `OHLCV_DATA` | list[dict] | Up to `min(10, total)` top-ranked entries from Step 4. |
| `SCHEDULER_STATUS` | dict | `{last_run_time, symbols_success, symbols_failed, status}` |
| `NEWS_DATA` | list[dict] | Up to 10 filtered articles from Step 5 (empty `[]` is valid — hides the news section). |
| `NEWS_SENTIMENT` | str | Vietnamese prose, 3-5 sentences (empty `""` allowed). |
| `TECHNICAL_SUMMARY` | str | Vietnamese prose from Step 7 (non-empty required). |
| `COMBINED_INSIGHTS` | str | Vietnamese prose from Step 8 (non-empty required). |
| `TRADE_SETUPS` | list[dict] | 1-5 setups from Step 9 (empty `[]` valid — shows "no setups today" card). |
| `SPECIAL_INTEREST_DATA` | list[dict] | 0-5 deep-dive cards from Step 9.5 (empty `[]` hides the whole section). |
| `DASHBOARD_DATE` | str | `"DD/MM/YYYY"` derived from `SYMBOLS_DATA[0].date`. |

Full per-field schema (including optional fields for each list-of-dict key)
lives in **`renderers/SCHEMA.md`** — consult it if in doubt about field
names or types. Do NOT reinvent keys.

---

### 10.2 The ONE tool call

```
render_dashboard(
  data = {
    "SYMBOLS_DATA":          [ ... ],
    "OHLCV_DATA":            [ ... ],
    "SCHEDULER_STATUS":      { ... },
    "NEWS_DATA":             [ ... ],
    "NEWS_SENTIMENT":        "...",
    "TECHNICAL_SUMMARY":     "...",
    "COMBINED_INSIGHTS":     "...",
    "TRADE_SETUPS":          [ ... ],
    "SPECIAL_INTEREST_DATA": [ ... ],
    "DASHBOARD_DATE":        "20/04/2026"
  },
  output_path = ""
)
```

Leave `output_path=""` — the server auto-names as
`.dashboards/aimts_dashboard_YYYYMMDD.html` (today's date) and applies
`_v2`, `_v3`, ..., `_v99` collision suffix if the target already exists.

The companion JSON archive is written automatically to
`.dashboards/json/<same-stem>.json` — you don't need to touch it.

---

### 10.3 Do NOT do any manual string escaping

**This is the single biggest behavior change from v2.** In v2 you were
responsible for escaping `"`, `\`, backticks, Vietnamese quotation marks
(`\u201c`, `\u201d`), and `</script>` — and a single missed escape
crashed the entire dashboard. That burden is GONE in v3.

Pass Vietnamese prose as plain Python strings (UTF-8):

```
"NEWS_SENTIMENT": "Tin tức nổi bật: VIC và VHM bứt phá..."
```

Not:

```
"NEWS_SENTIMENT": "Tin t\u1ee9c n\u1ed5i b\u1eadt: VIC v\u00e0 VHM..."  # ❌ unnecessary
```

The server runs `json.dumps(..., ensure_ascii=False)` internally and
escapes every JS-hostile byte (quotes, backslashes, `</script>` via
`</ → <\\/`). If you accidentally include `/*<<KEY>>*/`-looking markers in
user prose, the server catches that too (returns `status: "error"` with
a clear message — no silent corruption).

---

### 10.4 After the tool returns

The tool returns a JSON string with these fields:

| Field | Type | Meaning |
|---|---|---|
| `status` | str | `"success"` or `"error"` |
| `html_path` | str | Absolute path of written HTML (empty on error) |
| `json_archive_path` | str | Absolute path of companion JSON (empty on error) |
| `bytes_written` | int | HTML byte count (0 on error) |
| `errors` | list[str] | Validation / IO errors (empty on success) |
| `warnings` | list[str] | Informational (e.g. "TRADE_SETUPS empty - setups-empty placeholder shown") |

**On `status: "success"`:** output exactly ONE short confirmation line.
No HTML code block. No data recap. Example:

```
Dashboard saved: .\.dashboards\aimts_dashboard_20260421.html
(87341 bytes · JSON archive: .\.dashboards\json\aimts_dashboard_20260421.json)
```

If `warnings` is non-empty, include them in the confirmation line — they
are expected behavior for days with no trade setups or no special interest
entries, but surfacing them helps the user sanity-check the output.

**On `status: "error"`:** stop and report the `errors` list verbatim. Do
NOT fall back to emitting inline HTML. The v2 prompt remains on disk for
manual rollback if the renderer itself is broken.

---

### 10.5 What is GONE from v2 (you no longer see or write these)

- The 1,040-line `<!DOCTYPE html>...</html>` template block — now at
  `renderers/template.html` (server-side).
- All CSS (200 rules, ~7.2KB) — template-side.
- All JavaScript render functions (`renderHeader`, `renderTable`,
  `renderCharts`, `renderNews`, `renderSetups`, `renderSpecialInterest`,
  `showTopN`, `exportPNG`, `window.onload`) — template-side.
- The 10 enum lookup dicts (`SIG_CSS`, `SIG_VI`, `PRED_CSS`, `PRED_VI`,
  `FF_CSS`, `FF_VI`, `VOL_CSS`, `VOL_VI`, `SENTIMENT_CSS`, `SENTIMENT_VI`).
- The two mandatory-escaping paragraphs (v2 lines 513-514) — server handles
  all escaping via `json.dumps(ensure_ascii=False)`.
- The "emit HTML as single code block" rule — tool call output replaces
  this entirely.

Everything before Step 10 (Steps 1-9, Step 9.5, PRE-STEP 10 CHECKLIST) is
unchanged from v2. If you are reading Step 1.5 or Step 6 and see
instructions that contradict v3, treat v3 as authoritative.

---

### 10.6 Rollback path (if renderer breaks)

1. Temporarily switch back to `prompts/aimts_dashboard_prompt_v2.md`
   (one-line reference change in the orchestrator).
2. v2 still emits inline HTML; nothing in the DB / config / schema needs
   to change.
3. Report the `render_dashboard` error to the maintainer — most likely
   either a missing key in the data dict or a template-file issue.

---

### Appendix: why this change

v2 had Claude emit ~88KB of HTML per run, plus an extra redundant echo in
orchestrator Section 7.4 — ~28K output tokens/run. With `render_dashboard`,
Claude emits only the ~5KB data dict. The template file on disk is
versioned in git alongside the prompts, so the UI stays pixel-identical
across runs — a bonus over v2 where minor prose formatting drift could
subtly change the HTML.
