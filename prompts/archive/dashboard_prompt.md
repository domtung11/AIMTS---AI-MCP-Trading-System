# AIMTS Dashboard — System Prompt for Claude Desktop

## Admin Instructions

1. Open **Claude Desktop** (confirm the vnstock MCP tools are available — look for the tools icon)
2. Start a **new conversation**
3. Copy everything between `=== PROMPT START ===` and `=== PROMPT END ===` below
4. Paste it as your message and press Enter
5. Wait ~2-3 minutes — Claude will make ~28 sequential tool calls
6. When done, Claude outputs a `html` code block — copy its contents and save as `dashboard_YYYYMMDD.html`
7. Double-click the saved file to open in your browser

**Tip:** Create a Claude Desktop Project and paste this as the Project Instructions for one-click access.

---

=== PROMPT START ===

Generate the AIMTS daily stock market dashboard as a self-contained HTML file. Follow every step in exact order. Do not skip any step.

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

If `recent_runs` is empty, set all last_run fields to `"N/A"` and `last_run_status` to `"N/A"`.

---

## STEP 2 — Analyze every watchlist symbol

For **every** symbol in `symbols_list`, call `analyze_symbol(symbol=<symbol>)`.

For each successful call, record:
```
symbol:     response["symbol"]
date:       response["price"]["date"]       // "YYYY-MM-DD"
close:      response["price"]["close"]      // float
rsi_value:  response["rsi"]["value"]        // float
rsi_label:  response["rsi"]["label"]        // "OVERBOUGHT" | "OVERSOLD" | "NEUTRAL"
macd_value: response["macd"]["value"]       // float
macd_label: response["macd"]["label"]       // "BULLISH_CROSS" | "BEARISH_CROSS" | "NEUTRAL"
error:      false
```

If a call fails for any symbol, record `{ symbol: <symbol>, error: true }` and continue.

---

## STEP 3 — Score and rank symbols

For every non-errored symbol from Step 2, compute:
```
score = abs(rsi_value - 50) * 2
if macd_label in ("BULLISH_CROSS", "BEARISH_CROSS"):
    score = score + 20
```

Sort all symbols by `score` descending.
Take the top `min(10, len(symbols_list))` — this is the **ranked_list**.

---

## STEP 4 — Fetch OHLCV for ranked symbols

For each symbol in **ranked_list** (in rank order), call `get_ohlcv(symbol=<symbol>, days=30)`.

From each response, extract:
```
symbol:        response["symbol"]
latest_close:  response["data"][-1]["close"]          // last row = most recent
dates:         [row["date"] for row in response["data"]]    // ascending, "YYYY-MM-DD"
closes:        [row["close"] for row in response["data"]]
volumes:       [row["volume"] for row in response["data"]]
```

---

## STEP 5 — Fetch latest news from database

Call `query_db` with the following SQL:

```sql
SELECT id, symbol, title, source_site, url, published_at, summary, category FROM news_articles ORDER BY published_at DESC NULLS LAST LIMIT 60
```

From the returned rows (`response["data"]`), pick the **10 most notable, important, and high-impact** headlines. Selection criteria (in priority order):
- **Impact level** — prioritize market-moving news: earnings reports, M&A, policy changes, regulatory actions, macroeconomic data over routine/minor news
- **Relevance to watchlist** — prefer articles matched to watchlist symbols (non-null `symbol`)
- **Source diversity** — don't pick 10 from the same site
- **Recency** — prefer articles from the last 48 hours

If fewer than 10 articles exist, use all available.

Record each selected headline:
```
rank:         1..10
title:        article title
source_site:  "cafef" | "vietstock" | "vneconomy"
url:          article URL
published_at: formatted as "DD/MM/YYYY HH:MM"
symbol:       matched symbol or null
summary:      article summary (if available)
```

If `response["data"]` is empty or `query_db` fails, set `NEWS_DATA = []` and skip Steps 6 and 8.

---

## STEP 6 — Analyze headlines and assess sentiment

For each of the 10 selected headlines from Step 5:

1. **Assess sentiment** based on the title and summary:
   - `POSITIVE` — good news for the stock/market (earnings beat, expansion, policy support, etc.)
   - `NEGATIVE` — bad news (losses, investigation, downturn, regulatory risk, etc.)
   - `NEUTRAL` — informational or mixed
2. **Write 1–2 sentences of analysis in Vietnamese** explaining why this headline matters for investors

After processing all headlines, write an **overall news sentiment paragraph** (3–5 sentences in Vietnamese) that summarizes:
- The dominant sentiment trend across all headlines
- Key themes emerging from the news (e.g., banking sector strength, real estate concerns)
- Any notable outliers or surprising headlines

Store results as:
- `NEWS_DATA` — array of 10 headline objects with sentiment and analysis fields added
- `NEWS_SENTIMENT` — the overall sentiment paragraph

---

## STEP 7 — Write the Vietnamese technical market commentary

Based on all signals data from Step 2 (technical indicators only — news is analyzed separately), write **3–5 sentences in Vietnamese**.

Requirements:
- Name specific symbols with their RSI values and signals
- Mention any MACD crosses (bullish or bearish) by symbol name
- End with a one-sentence overall market tone assessment
- Store this text as `TECHNICAL_SUMMARY`

---

## STEP 8 — Combined Technical + Fundamental insights

Using both the technical signals (from Step 2) and the news analysis (from Step 6), write a **holistic synthesis in Vietnamese** (3–5 sentences).

Requirements:
- Show how technical signals and news interact (e.g., "FPT has a bullish MACD cross AND positive earnings news, reinforcing the uptrend signal")
- Identify any conflicts between signals and news (e.g., "HPG shows oversold RSI but news reports weak steel demand — caution warranted")
- End with a combined outlook sentence
- Store this text as `COMBINED_INSIGHTS`

If `NEWS_DATA` is empty (no news available), set `COMBINED_INSIGHTS` to a sentence noting that only technical analysis is available today.

---

## STEP 9 — Generate Trade Setups

Adopt the persona of a **Senior Vietnamese Stock Trader with 20+ years of experience in both swing trading and positional trading**. You have deep knowledge of Vietnamese market microstructure, sector rotation, and price action. You are reviewing all data from Steps 2–8 to identify the highest-conviction trade setups.

Using the technical signals (Step 2), OHLCV price data (Step 4), and news analysis (Step 6), generate **1 to 5 trade setups**. Only include setups where your conviction is **5/10 or higher**.

For each setup, determine:

```
symbol:        watchlist symbol
direction:     "LONG" or "SHORT"
type:          "SWING" (3-5 trading days) or "POSITIONAL" (2-4 weeks)
timeframe:     expected holding period in Vietnamese (e.g., "3-5 ngày", "2-4 tuần")
entry:         entry price (based on support/resistance levels from OHLCV data)
entry_type:    "market" (enter at next open) | "limit" (wait for price) | "breakout" (enter on confirmation above/below key level)
entry_note:    1-sentence entry instruction in Vietnamese
sl:            stop loss price (below entry for LONG, above entry for SHORT)
tp1:           first take profit target (conservative)
tp2:           second take profit target (ambitious)
rr:            risk:reward ratio as string "1:X.X" — formula: abs(tp1 - entry) / abs(entry - sl) for LONG
score:         conviction score 1-10 (integer)
position_pct:  suggested portfolio allocation: score 8-10 → 5, score 6-7 → 3, score 5 → 2
reasoning:     2-4 sentences in Vietnamese explaining the setup logic — MUST reference BOTH technicals and fundamentals (or note absence of news)
invalidation:  1 sentence in Vietnamese describing what would invalidate this setup
technicals:    brief summary of RSI + MACD status for this symbol
fundamentals:  brief summary of relevant news sentiment, or null if no news matched this symbol
```

**Setup selection criteria (in priority order):**
1. Strong technical signal alignment (RSI oversold/overbought + MACD cross in same direction)
2. News confirmation (positive news + bullish technicals, or negative news + bearish technicals)
3. Clear support/resistance levels visible in OHLCV 30-day data (recent swing highs/lows)
4. Favorable risk:reward ratio (minimum 1:1.2)

**SHORT setups:** Only generate SHORT setups when ALL of these align: RSI > 70 (overbought), MACD bearish cross, AND negative news sentiment. SHORT setups are rare — most days will have LONG-only setups.

**If no symbols meet the minimum 5/10 score**, set `TRADE_SETUPS = []`. This is a valid outcome — staying out of the market is a strategy.

If `NEWS_DATA` is empty, base all setups purely on technical analysis. Set `fundamentals` to `null` for every setup and note in the `reasoning` that no news data was available for confirmation.

Sort setups by `score` descending. Store the result as `TRADE_SETUPS`.

---

## STEP 10 — Generate the complete HTML file

Using all data collected above, produce the full HTML below with every `/* fill in */` placeholder replaced with real data.

**Output rules:**
- Output the result inside a single ```html ... ``` code block
- No explanation text before or after the code block
- All data must be embedded as JavaScript variables (no runtime fetches)
- Chart.js CDN only: `https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js`
- File must work by double-clicking in Windows Explorer (no local server)

---

### DATA VARIABLES

Embed data using these exact variable names and structures:

```javascript
// ── SYMBOLS_DATA ────────────────────────────────────────────────────
// All watchlist symbols, sorted by score descending.
// Errored symbols go at the end with score: null, error: true.
const SYMBOLS_DATA = [
  {
    symbol:     "VCB",
    date:       "2026-04-07",      // response["price"]["date"]
    close:      123.45,            // response["price"]["close"]
    rsi_value:  65.25,             // response["rsi"]["value"]
    rsi_label:  "NEUTRAL",         // response["rsi"]["label"]
    macd_value: 0.1234,            // response["macd"]["value"]
    macd_label: "BULLISH_CROSS",   // response["macd"]["label"]
    score:      30.5,
    error:      false
  },
  // ... one entry per watchlist symbol
];

// ── OHLCV_DATA ───────────────────────────────────────────────────────
// Top min(10, total) symbols by score, in rank order (rank 1 = best score).
const OHLCV_DATA = [
  {
    symbol:       "FPT",
    rank:         1,
    score:        85.0,
    latest_close: 145.00,          // response["data"][-1]["close"]
    dates:        ["2026-03-10", "2026-03-11" /*, ...30 entries*/],
    closes:       [140.00, 141.50 /*, ...*/],
    volumes:      [1500000, 1200000 /*, ...*/]
  },
  // ... up to min(10, total) entries
];

// ── SCHEDULER_STATUS ─────────────────────────────────────────────────
const SCHEDULER_STATUS = {
  last_run_time:    "07/04/2026 15:02 ICT",  // DD/MM/YYYY HH:MM ICT
  symbols_success:  16,
  symbols_failed:   0,
  status:           "success"   // "success" | "partial" | "failed" | "N/A"
};

// ── NEWS_DATA ────────────────────────────────────────────────────────
// 10 most notable headlines from Step 5, with sentiment from Step 6.
const NEWS_DATA = [
  {
    rank:         1,
    title:        "FPT đạt lợi nhuận kỷ lục quý I/2026",
    source_site:  "cafef",
    url:          "https://cafef.vn/...",
    published_at: "08/04/2026 13:30",  // DD/MM/YYYY HH:MM
    symbol:       "FPT",               // matched watchlist symbol, or null
    sentiment:    "POSITIVE",          // "POSITIVE" | "NEGATIVE" | "NEUTRAL"
    analysis:     "Kết quả kinh doanh vượt kỳ vọng..."  // 1-2 sentences in Vietnamese
  },
  // ... 10 entries total (or fewer if database has less)
];

// ── NEWS_SENTIMENT ───────────────────────────────────────────────────
// Overall news sentiment paragraph from Step 6.
const NEWS_SENTIMENT = `...overall news sentiment summary in Vietnamese...`;

// ── TECHNICAL_SUMMARY ────────────────────────────────────────────────
// Vietnamese technical market commentary from Step 7 (signals-based only).
const TECHNICAL_SUMMARY = `...Vietnamese technical commentary from Step 7...`;

// ── COMBINED_INSIGHTS ────────────────────────────────────────────────
// Synthesis of technical signals + news from Step 8.
const COMBINED_INSIGHTS = `...combined Technical + Fundamental analysis in Vietnamese...`;

// ── TRADE_SETUPS ─────────────────────────────────────────────────────
// Top 1-5 highest-conviction trade setups from Step 9.
// Empty array [] if no setups meet the minimum 5/10 score threshold.
const TRADE_SETUPS = [
  {
    symbol:        "FPT",
    direction:     "LONG",              // "LONG" | "SHORT"
    type:          "SWING",             // "SWING" | "POSITIONAL"
    timeframe:     "3-5 ngày",          // expected holding period
    entry:         145.00,              // entry price
    entry_type:    "limit",             // "market" | "limit" | "breakout"
    entry_note:    "Mua tại vùng hỗ trợ 144-145", // Vietnamese
    sl:            140.00,              // stop loss
    tp1:           152.00,              // take profit 1 (conservative)
    tp2:           158.00,              // take profit 2 (ambitious)
    rr:            "1:1.4",             // risk:reward ratio (to TP1)
    score:         8,                   // 1-10 conviction score
    position_pct:  5,                   // suggested % of portfolio
    reasoning:     "RSI 35 gần vùng quá bán...",  // 2-4 sentences in Vietnamese
    invalidation:  "Phá vỡ hỗ trợ 140 với khối lượng lớn", // Vietnamese
    technicals:    "RSI: 35.2 (gần quá bán), MACD: Cắt lên", // summary
    fundamentals:  "Lợi nhuận Q1 vượt kỳ vọng 15%"  // or null if no news
  },
  // ... 1-5 entries, sorted by score descending
];

// ── DASHBOARD_DATE ───────────────────────────────────────────────────
const DASHBOARD_DATE = "07/04/2026";   // DD/MM/YYYY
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
    .num { font-variant-numeric: tabular-nums; }

    /* Signal chips */
    .sig { display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 11px; font-weight: 600; }
    .sig-overbought    { background: #fee2e2; color: #991b1b; }
    .sig-oversold      { background: #dcfce7; color: #166534; }
    .sig-neutral       { background: #f1f5f9; color: #64748b; }
    .sig-bullish-cross { background: #bbf7d0; color: #166534; }
    .sig-bearish-cross { background: #fecaca; color: #991b1b; }
    .sig-error         { background: #f1f5f9; color: #94a3b8; font-style: italic; }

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
            <tr>
              <th>#</th>
              <th>Mã CK</th>
              <th>Ngày</th>
              <th>Giá đóng cửa</th>
              <th>RSI (14)</th>
              <th>Tín hiệu RSI</th>
              <th>MACD</th>
              <th>Tín hiệu MACD</th>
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
      <span class="section-title">Tổng hợp kỹ thuật & tin tức</span>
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
      tr.innerHTML = `<td>${i+1}</td><td class="sym">${row.symbol}</td><td colspan="6"><span class="sig sig-error">Không có dữ liệu</span></td>`;
    } else {
      const rCss = SIG_CSS[row.rsi_label]  || "sig-neutral";
      const mCss = SIG_CSS[row.macd_label] || "sig-neutral";
      const rLbl = SIG_VI[row.rsi_label]   || row.rsi_label;
      const mLbl = SIG_VI[row.macd_label]  || row.macd_label;
      tr.innerHTML = `
        <td>${i+1}</td>
        <td class="sym">${row.symbol}</td>
        <td>${row.date}</td>
        <td class="num">${row.close.toLocaleString("vi-VN")}</td>
        <td class="num">${row.rsi_value.toFixed(2)}</td>
        <td><span class="sig ${rCss}">${rLbl}</span></td>
        <td class="num">${row.macd_value.toFixed(4)}</td>
        <td><span class="sig ${mCss}">${mLbl}</span></td>`;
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
    // Disable buttons that exceed available data
    const btnN = parseInt(btn.dataset.n);
    btn.disabled = btnN > total;
    btn.style.opacity = btnN > total ? "0.4" : "1";
  });
}

function exportPNG() {
  const btn = document.getElementById("png-btn");
  btn.disabled = true;
  btn.textContent = "Đang xuất...";
  // Expand all charts first, then wait for Chart.js to repaint
  showTopN(10);
  setTimeout(() => {
    html2canvas(document.querySelector(".container"), {
      scale: 2,           // 2× resolution — crisp on retina / mobile
      useCORS: true,
      backgroundColor: "#f8fafc"
    }).then(canvas => {
      const link = document.createElement("a");
      const dateStr = DASHBOARD_DATE.replace(/\//g, "");   // "07042026"
      link.download = "dashboard_" + dateStr + ".png";
      link.href = canvas.toDataURL("image/png");
      link.click();
      btn.disabled = false;
      btn.textContent = "⬇ Xuất PNG";
    }).catch(() => {
      btn.disabled = false;
      btn.textContent = "⬇ Xuất PNG";
    });
  }, 500);   // 500 ms — enough for Chart.js to finish re-rendering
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
  // Disable buttons that exceed available data on load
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

=== PROMPT END ===
