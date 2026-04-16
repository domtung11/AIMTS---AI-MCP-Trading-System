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
- **symbols_list** — `[item["symbol"] for item in response["watchlist"]]`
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

> **Note:** Normalize `rsi_label` and `macd_label` to UPPERCASE before storing (e.g., `"bullish_cross"` → `"BULLISH_CROSS"`). Normalize `pred_direction` and `ff_label` to UPPERCASE as well. This prevents label-matching failures in later steps.

If a call fails for any symbol, record `{ symbol: <symbol>, error: true }` and **continue to the next symbol**.

---

## STEP 3 — Score and rank symbols

For every **non-errored** symbol from Step 2, compute a score using this exact formula.
**Max possible score: 100.** Weight distribution: RSI 25%, MACD 15%, Prediction 30%, Foreign Flow 15%, Alignment 15%.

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
- Symbol VCB: rsi_value=32.50, macd_label="BULLISH_CROSS", pred_direction="BULLISH", pred_confidence=85.0, pred_change_pct=3.20, pred_range_low=92000, pred_range_high=98000, close=95000, ff_label="STRONG_INFLOW", ff_streak=5
  → A: 8.75, B: 15
  → C: c1=3.20*0.85*3=8.16, c2=min(max(0,8-6.32*0.8),8)=2.94, c3=85*0.07=5.95 → pred_score=17.05
  → D: ff_label=STRONG_INFLOW → 15
  → E: rsi<40 agrees, macd agrees, ff agrees → 3 agreements → 15
  → score = min(8.75+15+17.05+15+15, 100) = **70.80**
- Symbol MWG: rsi=52, macd=NEUTRAL, pred=BULLISH(60%), pred_change=0.30, ff_label="INFLOW"
  → A: 1.00, B: 0, C: 4.74, D: 8, E: 1 agreement → 5
  → score = **18.74**
- Symbol HPG: rsi=28, macd=BULLISH_CROSS, pred=null, ff_label="NEUTRAL"
  → A: 11.00, B: 15, C: 0, D: 0, E: 0
  → score = **26.00**
- Symbol FPT: rsi=48, macd=NEUTRAL, pred=BULLISH(90%), pred_change=4.50, ff_label="STRONG_OUTFLOW"
  → A: 1.00, B: 0, C: 23.14, D: 15, E: ff disagrees → 0
  → score = **39.14**

Sort all symbols by `score` descending.
Errored symbols go at the end with `score: null`.
Take the top `min(10, len(symbols_list))` non-errored symbols — this is the **ranked_list**.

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

Call `query_db` with the following SQL:

```sql
SELECT id, symbol, title, source_site, url, published_at, summary, category
FROM news_articles
ORDER BY published_at DESC NULLS LAST
LIMIT 60
```

From the returned rows (`response["data"]`), select the **10 most important and recent** headlines using a two-pass approach:

**Pass 1 — Recency filter:**
- Keep only articles with `published_at` within the **last 48 hours**
- If fewer than 10 remain, expand to **72 hours**; still fewer, expand to **7 days**
- If still fewer than 10, use all available

**Pass 2 — Importance ranking** (from the recency-filtered pool):
1. **Impact level** — prioritize market-moving news: earnings reports, M&A, policy changes, regulatory actions, macroeconomic data
2. **Relevance to watchlist** — prefer articles with a non-null `symbol` matching a watchlist symbol
3. **Source diversity** — do not select more than 4 articles from any single `source_site`

Select the top 10 from this ranked pool.

For each selected headline, format `published_at` as `"DD/MM/YYYY HH:MM"` (convert from ISO if needed).

Record:
```
rank:         1..10
title:        article title
source_site:  source domain string
url:          article URL
published_at: "DD/MM/YYYY HH:MM"   ← always this format, never ISO
symbol:       matched watchlist symbol, or null
summary:      article summary if available, else null
```

If `response["data"]` is empty or `query_db` fails, set `NEWS_DATA = []` and skip Steps 6 and 8.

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

Review all data from Steps 2–8. Generate **1 to 5 trade setups**. Only include setups where conviction is **5/10 or higher (integer)**. If no symbols qualify, set `TRADE_SETUPS = []`.

**Only use symbols present in `SYMBOLS_DATA`.** Do not invent symbols.

For each setup, populate all fields:

```
symbol:        symbol from SYMBOLS_DATA
direction:     "LONG" or "SHORT"
type:          "SWING" (3-5 trading days) or "POSITIONAL" (2-4 weeks)
timeframe:     expected holding period in Vietnamese (e.g., "3-5 ngày", "2-4 tuần")
entry:         entry price as a number (based on support/resistance from Step 4 OHLCV data)
entry_type:    "market" | "limit" | "breakout"
entry_note:    1-sentence entry instruction in Vietnamese
sl:            stop loss price as a number
               LONG constraint: sl MUST be strictly less than entry
               SHORT constraint: sl MUST be strictly greater than entry
               If sl would equal entry, discard this setup entirely.
tp1:           first take profit (conservative); must be strictly greater than entry for LONG, less for SHORT
tp2:           second take profit (ambitious); must be beyond tp1 in same direction
rr:            risk:reward ratio string "1:X.X"
               Formula for LONG:  abs(tp1 - entry) / abs(entry - sl)
               Formula for SHORT: abs(entry - tp1) / abs(sl - entry)
               Round to 1 decimal place. Minimum acceptable R:R = 1.2.
               If calculated R:R < 1.2, discard this setup.
score:         conviction score — INTEGER from 1 to 10, no decimals
position_pct:  portfolio allocation — use EXACTLY one of: 2, 3, or 5
               score 8-10 → 5 | score 6-7 → 3 | score 5 → 2
reasoning:     2-4 sentences in Vietnamese referencing technicals, fundamentals, AND AI prediction
               (or note absence of news/prediction if unavailable)
invalidation:  1 sentence in Vietnamese describing what invalidates the setup
technicals:    brief summary including prediction + foreign flow: "RSI: X.XX (label), MACD: label, TimesFM: DIRECTION (XX.X%), Khoi ngoai: LABEL (Xd, room XX.X%)" or omit absent components
prediction:    "TimesFM: DIRECTION (XX.X%), 5d target: XX.XX" or null if pred_direction is null
fundamentals:  brief news sentiment summary, or null if no news matched this symbol
```

**Conviction adjustment from AI prediction:**
- If `pred_direction` aligns with trade direction (BULLISH→LONG or BEARISH→SHORT) AND `pred_confidence` > 60 → add +1 to score (max 10)
- If `pred_direction` contradicts trade direction (BEARISH→LONG or BULLISH→SHORT) AND `pred_confidence` > 70 → subtract -1 from score (min 1)
- If `pred_direction` is null or NEUTRAL → no adjustment

**Conviction adjustment from Foreign Flow:**
- If `ff_label` is `STRONG_INFLOW` and trade direction is LONG → add +1 to score (max 10)
- If `ff_label` is `STRONG_OUTFLOW` and trade direction is SHORT → add +1 to score (max 10)
- If `ff_relative_mag` > 2.0 → note "phien dot bien khoi ngoai" in reasoning field
- If `ff_label` is null or NEUTRAL → no adjustment

**SHORT setup gate (all three required, no exceptions):**
- RSI > 70 (overbought)
- MACD label = "BEARISH_CROSS"
- At least one matched news article with sentiment = "NEGATIVE"

> Note: TimesFM BEARISH prediction and STRONG_OUTFLOW foreign flow can optionally **reinforce** a SHORT setup (boost conviction) but are NOT required to pass the gate.

**Worked example (LONG with prediction):**
```
symbol: "FPT", direction: "LONG", type: "SWING", timeframe: "3-5 ngày",
entry: 145.0, entry_type: "limit", entry_note: "Mua tại vùng hỗ trợ 144-145",
sl: 140.0, tp1: 152.0, tp2: 158.0,
rr: "1:1.4"  // abs(152-145)/abs(145-140) = 7/5 = 1.4
score: 8, position_pct: 5,
  // base conviction 7, +1 from TimesFM BULLISH (72.5%) aligning with LONG = 8
reasoning: "RSI 35 gần vùng quá bán, MACD vừa cắt lên cho thấy đà tăng ngắn hạn. TimesFM dự báo BULLISH với độ tin cậy 72.5%, mục tiêu 5 ngày 152.3 — củng cố quan điểm mua. Lợi nhuận Q1 vượt kỳ vọng 15% hỗ trợ cơ bản tích cực. Vùng hỗ trợ 144-145 được kiểm tra 3 lần trong 30 ngày qua.",
invalidation: "Phá vỡ hỗ trợ 140 với khối lượng lớn hơn trung bình 30 ngày.",
technicals: "RSI: 35.20 (OVERSOLD), MACD: BULLISH_CROSS, TimesFM: BULLISH (72.5%)",
prediction: "TimesFM: BULLISH (72.5%), 5d target: 152.3",
fundamentals: "Lợi nhuận Q1 vượt kỳ vọng 15%"
```

Sort setups by `score` descending. Store as `TRADE_SETUPS`.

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
    .group-pred { background: #ede9fe; color: #5b21b6; border-color: #c4b5fd !important; }

    /* Column background tinting */
    th:nth-child(5), th:nth-child(6), td:nth-child(5), td:nth-child(6) { background-color: #eff6ff; }
    th:nth-child(7), th:nth-child(8), td:nth-child(7), td:nth-child(8) { background-color: #f0fdf4; }
    th:nth-child(9), th:nth-child(10), th:nth-child(11), td:nth-child(9), td:nth-child(10), td:nth-child(11) { background-color: #fefce8; }
    th:nth-child(n+12), td:nth-child(n+12) { background-color: #faf5ff; }
    tr:hover td:nth-child(5), tr:hover td:nth-child(6) { background-color: #dbeafe; }
    tr:hover td:nth-child(7), tr:hover td:nth-child(8) { background-color: #dcfce7; }
    tr:hover td:nth-child(9), tr:hover td:nth-child(10), tr:hover td:nth-child(11) { background-color: #fef9c3; }
    tr:hover td:nth-child(n+12) { background-color: #ede9fe; }
    .num { font-variant-numeric: tabular-nums; }

    /* Signal chips */
    .sig { display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 11px; font-weight: 600; }
    .sig-overbought    { background: #fee2e2; color: #991b1b; }
    .sig-oversold      { background: #dcfce7; color: #166534; }
    .sig-neutral       { background: #f1f5f9; color: #64748b; }
    .sig-bullish-cross { background: #bbf7d0; color: #166534; }
    .sig-bearish-cross { background: #fecaca; color: #991b1b; }
    .sig-error         { background: #f1f5f9; color: #94a3b8; font-style: italic; }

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
              <th>Xu hướng</th>
              <th>Độ tin cậy</th>
              <th>Giá dự báo 5 phiên</th>
              <th>% thay đổi</th>
            </tr>
          </thead>
          <tbody id="signals-tbody"></tbody>
        </table>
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
  SYMBOLS_DATA.forEach((row, i) => {
    const tr = document.createElement("tr");
    if (row.error) {
      tr.innerHTML = `<td>${i+1}</td><td class="sym">${row.symbol}</td><td colspan="13"><span class="sig sig-error">Không có dữ liệu</span></td>`;
    } else {
      const rCss = SIG_CSS[row.rsi_label]  || "sig-neutral";
      const mCss = SIG_CSS[row.macd_label] || "sig-neutral";
      const rLbl = SIG_VI[row.rsi_label]   || row.rsi_label;
      const mLbl = SIG_VI[row.macd_label]  || row.macd_label;
      const ffCss = row.ff_label ? (FF_CSS[row.ff_label] || "sig-ff-neutral") : "sig-ff-neutral";
      const ffLbl = row.ff_label ? (FF_VI[row.ff_label] || row.ff_label) : "\u2014";
      const ffStreak = row.ff_streak != null ? (row.ff_streak > 0 ? "+" : "") + row.ff_streak + "d" : "\u2014";
      const ffMag = row.ff_relative_mag != null ? row.ff_relative_mag.toFixed(2) + "x" : "\u2014";
      const ffMagCls = row.ff_relative_mag != null && row.ff_relative_mag > 2.0 ? "num-negative" : "";
      const pCss = row.pred_direction ? (PRED_CSS[row.pred_direction] || "sig-ai-neutral") : "sig-ai-na";
      const pLbl = row.pred_direction ? (PRED_VI[row.pred_direction] || row.pred_direction) : "N/A";
      const pConf = row.pred_confidence != null ? row.pred_confidence.toFixed(1) + "%" : "—";
      tr.innerHTML = `
        <td>${i+1}</td>
        <td class="sym">${row.symbol}</td>
        <td>${row.date}</td>
        <td class="num">${row.close.toLocaleString("vi-VN")}</td>
        <td class="num">${row.rsi_value.toFixed(2)}</td>
        <td><span class="sig ${rCss}">${rLbl}</span></td>
        <td class="num">${row.macd_value.toFixed(4)}</td>
        <td><span class="sig ${mCss}">${mLbl}</span></td>
        <td><span class="sig ${ffCss}">${ffLbl}</span></td>
        <td class="num">${ffStreak}</td>
        <td class="num ${ffMagCls}">${ffMag}</td>
        <td><span class="sig ${pCss}">${pLbl}</span></td>
        <td class="num">${pConf}</td>
        <td class="num">${row.pred_target_5d != null ? row.pred_target_5d.toLocaleString("vi-VN") : "—"}</td>
        <td class="num ${row.pred_change_pct != null ? (row.pred_change_pct >= 0 ? "num-positive" : "num-negative") : ""}">${row.pred_change_pct != null ? (row.pred_change_pct >= 0 ? "+" : "") + row.pred_change_pct.toFixed(2) + "%" : "—"}</td>`;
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
