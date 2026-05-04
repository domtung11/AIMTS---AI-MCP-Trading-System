# AIMTS Single-Symbol Smoke Test

Quick test to verify the MCP server + DeepSeek pipeline works end-to-end
before running the full 32-symbol dashboard.

Execute these steps sequentially and report results after each:

### Step 1 — Watchlist check
Call `get_scheduler_status(limit=1)`.
Expected: response shows watchlist.symbols array with 32 tickers.
Verify: VCB, FPT, HPG are present. Note any errors.

### Step 2 — Single symbol analysis
Call `analyze_symbol(symbol="VCB")`.
Expected: JSON with price, rsi, macd, prediction, foreign_flow, volume blocks.
Verify: price.close is a number > 0, rsi.label is a valid signal label.

### Step 3 — Prediction
Call `predict_symbol(symbol="VCB", horizon=5)`.
Expected: if TimesFM is running, returns direction + confidence + forecast array.
If TimesFM is down, returns an error dict — this is OK, the dashboard degrades gracefully.

### Step 4 — Dashboard bundle
Call `get_dashboard_bundle(symbol="VCB")`.
Expected: JSON with raw, derived (score 0-100 + breakdown), conflicts array, validation_status.
Verify: derived.score is a number between 0 and 100.

### Step 5 — OHLCV
Call `get_ohlcv(symbol="VCB", days=30)`.
Expected: JSON string with data array of OHLCV rows sorted ascending.
Verify: data length >= 5, each row has open/high/low/close/volume.

### Step 6 — News
Call `select_news_for_dashboard(limit=3)`.
Expected: articles array (may be empty if no recent news).
Verify: each article has rank/title/source_site/published_at.

### Step 7 — Render
Build a mini data dict with just one symbol and call render_dashboard:
- SYMBOLS_DATA → [VCB row from Step 2 + Step 4]
- OHLCV_DATA → [VCB chart data from Step 5]
- SCHEDULER_STATUS → from Step 1
- NEWS_DATA → from Step 6 (may be empty [])
- NEWS_SENTIMENT → "Test run — tin tức chưa được phân tích."
- TECHNICAL_SUMMARY → "Test run — VCB đang trong xu hướng tích lũy với RSI trung tính."
- COMBINED_INSIGHTS → "Test run — tín hiệu kỹ thuật và dòng tiền ngoại đang đồng thuận."
- TRADE_SETUPS → []
- SPECIAL_INTEREST_DATA → []
- DASHBOARD_DATE → today as DD/MM/YYYY

Call `render_dashboard(data, output_path="")`.
Expected: status "success", html_path points to a file.
Verify: open the HTML file in a browser — it should render a complete dashboard
with VCB in the signals table, one chart, and placeholder text for empty sections.
