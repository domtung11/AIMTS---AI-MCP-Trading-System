# AIMTS — AI MCP Trading System
**Developer:** Tùng (Đỗ Mạnh Tùng) | **CEO / Project Owner:** Vũ Quang Thụy (ATG)
**Current version:** v0.8.5-dev (Sprint 5b.5 — Data-Layer Split) | Claude now emits the 10 dashboard data constants only and calls `render_dashboard(data, output_path)`; server injects into `renderers/template.html` and writes both the HTML file and a companion JSON archive. Saves ~23K output tokens per dashboard run vs v4. Prompts v2/v4 remain on disk as fallback.
**Next:** Sprint 5b — Docker + CI
**Last updated:** 2026-04-23

---

## 1. PROJECT OVERVIEW

AIMTS is a Vietnamese stock market AI assistant built on top of the Model Context Protocol (MCP). Claude Desktop acts as the "brain" — it calls MCP tools to fetch data, compute signals, and synthesize analysis. The system runs locally on a Windows 11 machine with a PostgreSQL database.

**Approved architecture:** Human-in-the-loop hybrid (Direction 1). The scheduler runs automatically at `SCHEDULER_EOD_TIME` (default 15:00 ICT, deployment 15:15), but Claude Desktop does NOT auto-push reports. The user reviews Claude's synthesis and manually approves before sending to Telegram.

**End-state vision (Sprint 7):**
```
scheduler.py:
  → gap-fill: check last 7 days, backfill any missing data
  → fetch today's EOD prices for all symbols
  → compute RSI/MACD signals
  → fetch foreign flow (khối ngoại)
  → compute volume confirmation signals
  → crawl news (vnstock_news)
  → run TimesFM AI predictions (if enabled)
  → user opens Claude Desktop after all jobs complete
  → Claude synthesizes analysis from DB
  → user approves → send_telegram tool pushes report to Telegram group
```

---

## 2. TECHNICAL ENVIRONMENT

**All commands must be Windows PowerShell native. Never assume bash/macOS/Linux.**

| Component | Detail |
|---|---|
| OS | Windows 11 |
| Python (venv) | 3.14.4 via `C:\Users\Tung Manh Do\.venv` (upgraded from 3.10.6) |
| Python (system) | 3.10 + 3.13 installed — use ONLY the venv |
| PostgreSQL | v18, running locally, DB name: `vnstock_mcp`, user: `vnstock` |
| Claude Desktop | Latest version, MCP via STDIO transport |
| Project path | `C:\Users\Tung Manh Do\Desktop\ATG\Trading Task\Sprint 1\vnstock-mcp` |
| MCP config | `%APPDATA%\Claude\claude_desktop_config.json` |
| MCP logs | `%APPDATA%\Claude\logs\mcp-server-vnstock.log` |

**claude_desktop_config.json:**
```json
{
  "mcpServers": {
    "vnstock": {
      "command": "C:\\Users\\Tung Manh Do\\.venv\\Scripts\\python.exe",
      "args": ["C:\\Users\\Tung Manh Do\\Desktop\\ATG\\Trading Task\\Sprint 1\\vnstock-mcp\\server.py"]
    }
  }
}
```

**Standard PowerShell command pattern:**
```powershell
& "C:\Users\Tung Manh Do\.venv\Scripts\python.exe" -m pytest tests/ -v
& "C:\Users\Tung Manh Do\.venv\Scripts\python.exe" -m pip install <package>
& "C:\Users\Tung Manh Do\.venv\Scripts\python.exe" server.py
```

---

## 3. CRITICAL TECHNICAL CONSTRAINTS

These have all been learned through real bugs. Violating any of these will cause runtime errors.

### 3.1 — stdout is sacred
MCP uses STDIO transport. Any `print()` to stdout destroys the JSON stream and crashes Claude Desktop with a JSON parse error. **All output must go through `logging` (stderr only).** Before calling any third-party library that prints to stdout (e.g., `vnstock.register_user()`), temporarily redirect `sys.stdout = sys.stderr` with a `finally` block to restore.

### 3.2 — English-only log messages
Windows CP1252 encoding crashes on Vietnamese characters in log output. **All `logger.info()`, `logger.error()`, etc. must be in English.** No Vietnamese in any log message anywhere in the codebase.

### 3.3 — Always use full venv path
Never use bare `python` or `pip` — these may hit system Python instead of the venv.
```powershell
# CORRECT
& "C:\Users\Tung Manh Do\.venv\Scripts\python.exe" -m pip install ...
# WRONG
pip install ...
python server.py
```

### 3.4 — UTF-8 without BOM for config files
`claude_desktop_config.json` must be saved as UTF-8 **without** BOM. PowerShell's `Out-File` adds BOM → causes JSON parse error at position 4. Use Notepad (save as UTF-8) or:
```powershell
[System.IO.File]::WriteAllText($path, $content, [System.Text.UTF8Encoding]::new($false))
```

### 3.5 — Python version (RESOLVED)
Python upgraded from 3.10.6 → 3.14.4. `vnstock_news` v2.2.0 and `scipy` are now available. The `lxml` package must also be installed for XML sitemap parsing (`pip install lxml`).

Reinstall path (if venv ever needs rebuilding): see README §9 Steps 2–4.

### 3.6 — Vnstock API rules
- `source=` parameter is **mandatory** in ALL `vnstock_data` calls (since v2.1.0)
- TCBS screener is broken — use `Insights().screener()` (VCI) instead
- Auth prints to stdout → must redirect before calling `register_user()`
- Default source: `VCI` (most stable); fallback: `KBS` (works on cloud)

### 3.7 — Monkeypatch target rule
In pytest, monkeypatch must target the module **where the name is used**, not where it is defined.
```python
# server.py imports: from modules.analyst import get_latest_signals
# CORRECT patch target:
monkeypatch.setattr("server.get_latest_signals", mock_fn)
# WRONG:
monkeypatch.setattr("modules.analyst.get_latest_signals", mock_fn)
```

### 3.8 — Database naming
- Database name: `vnstock_mcp` (NOT `vnstock`)
- Application user: `vnstock` (NOT `postgres`)
- All migrations must include `ALTER TABLE <table_name> OWNER TO vnstock;`
- PostgreSQL CLI: `& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -U postgres -d vnstock_mcp`

### 3.9 — Config computed fields
TTL conversions are plain inline multiplication, NOT Python properties:
```python
PRICE_CACHE_TTL_SECONDS = price_cache_ttl_minutes * 60   # not a @property
OHLCV_CACHE_TTL_SECONDS = ohlcv_cache_ttl_minutes * 60  # not a @property
```
The only `@property` in config.py is `postgres_dsn` (computed connection string). Do not add more properties.

### 3.10 — Scheduler time parsing
`scheduler.py` parses HH:MM format directly:
```python
hour = int(settings.SCHEDULER_EOD_TIME.split(":")[0])
minute = int(settings.SCHEDULER_EOD_TIME.split(":")[1])
```

### 3.11 — NEVER guess function names
This is the #1 source of bugs. Before writing any code that imports from existing modules:
1. Ask Tùng to paste the relevant source file
2. Use the exact names from the actual code
3. If unsure, ask — never invent

```python
# BAD (assumed _data suffix):
from modules.fetcher import fetch_price_history_data
# GOOD: paste fetcher.py first, use the real function name
```

### 3.12 — Always pass `write_through=True` when reconfiguring stderr in MCP subprocess
`sys.stderr.reconfigure(encoding='utf-8')` (without `write_through=True`) silently switches stderr to a buffered TextIOWrapper. Because Claude Desktop pipes stderr (it's not a TTY), the underlying `BufferedWriter` accumulates ~8KB before flushing — so `logger.info()` calls during normal MCP tool execution never reach the log file until process shutdown. Only startup entries (vnstock banner + migrations + handshake = ~2KB) flush once and then everything else gets stuck.
```python
# CORRECT:
sys.stderr.reconfigure(encoding='utf-8', line_buffering=True, write_through=True)
# WRONG (logs frozen after startup):
sys.stderr.reconfigure(encoding='utf-8')
```
`PYTHONUNBUFFERED=1` env var does NOT help once `reconfigure()` has run — the new wrapper has its own buffering state independent of the env var. Also: always pair the stderr stream handler with a `RotatingFileHandler` writing to `logs/mcp-server.log` (mirror `scheduler.py` pattern) so logs survive even if Claude Desktop's stderr capture changes between releases.

---

## 4. CODEBASE ARCHITECTURE

```
vnstock-mcp/
├── server.py              # FastMCP server, 36 MCP tools, STDIO transport
├── scheduler.py           # Standalone APScheduler process (7 jobs)
├── config.py              # pydantic-settings, loads from .env
├── conftest.py            # pytest path fix: sys.path.insert(0, ...) for Windows
├── start_with_timesfm.py  # Launcher: starts TimesFM service + MCP server together
├── watchlist.json         # 32 symbols (see Section 6)
├── holidays.json          # Vietnam public holidays (needs 2027 data update)
├── requirements.txt       # All public package dependencies
├── cloudflared.yml        # Cloudflare tunnel config
├── .env                   # Secrets — NEVER hardcode; no defaults in config.py
├── .env.template          # Template for new machines
├── prompts/
│   ├── aimts_dashboard_prompt_v3.md  # ACTIVE — v3 (Sprint 5b.5) Step 10 calls render_dashboard MCP tool; ~880 lines lighter than v2
│   ├── aimts_orchestrator_v5.md      # ACTIVE — v5 (Sprint 5b.5) Section 7 calls render_dashboard; no HTML echo
│   ├── manual_prompts.md             # Manual prompt templates for daily analysis
│   └── archive/                      # Older prompt versions — fallbacks + historical
│       ├── aimts_dashboard_prompt_v2.md  # Fallback — v2 emits inline HTML code block (pre-Sprint 5b.5)
│       ├── aimts_orchestrator_v4.md      # Fallback — v4 emits inline HTML + code-block echo
│       ├── aimts_orchestrator_v3.md
│       ├── dashboard_generation_with_subAgent_verification_prompt.md
│       └── dashboard_prompt.md
├── renderers/                        # Sprint 5b.5 — dashboard template + pure-Python renderer
│   ├── __init__.py                   # Package marker
│   ├── template.html                 # Fixed HTML template (878 lines) with 10 /*<<KEY>>*/ placeholders
│   ├── render_html.py                # load_template / validate_data / inject_data / _resolve_output_path / write_outputs / render
│   ├── SCHEMA.md                     # Per-field reference for the 10 required keys
│   └── _build_template.py            # One-shot utility to rebuild template.html from a known-good dashboard
├── docs/
│   ├── aimts_overview_for_non-technical-audience.md  # Business overview for CEO/stakeholders
│   └── visuals/                                       # Workflow diagrams and style guides
│       ├── trader-workflow.jpg
│       ├── trader_workflow.drawio
│       ├── drawio_prompt.txt                          # Reusable prompt for regenerating the diagram
│       └── style_guide.txt                            # Visual style notes for diagrams
├── logs/
│   ├── scheduler.log      # Rotating 5MB×3, English only (from scheduler.py)
│   ├── mcp-server.log     # Rotating 5MB×3, English only (from server.py - backup of stderr capture)
│   └── timesfm.log        # TimesFM service log (from start_with_timesfm.py)
├── migrations/
│   ├── 001_init.sql       # price_history + fetch_log tables
│   ├── 002_scheduler.sql  # scheduler_run table
│   ├── 003_signals.sql    # signals table
│   ├── 004_news.sql       # news_articles table
│   ├── 005_predictions.sql # predictions table (Sprint 5a)
│   ├── 006_foreign_flow.sql # foreign_flow table (Sprint 6a)
│   └── 007_volume_signals.sql # volume_signals table (Sprint 6b)
├── modules/
│   ├── auth.py            # register_vnstock(), get_db_connection(), ping_db(), init_db()
│   ├── fetcher.py         # Vnstock API wrappers (source= mandatory)
│   │                      # fetch_price_history(), fetch_company_info(),
│   │                      # fetch_financial_report(), fetch_price_board(),
│   │                      # fetch_foreign_trade() (with vnstock_data v3.0.1 bug workaround)
│   ├── storage.py         # PostgreSQL upsert + query + fetch_ohlcv()
│   │                      # + get_existing_price_dates() for gap detection
│   ├── watchlist.py       # CRUD for watchlist.json
│   ├── holiday.py         # is_trading_day(), get_trading_days(), get_upcoming_holidays()
│   ├── eod_job.py         # run_eod_job() — SINGLE SOURCE OF TRUTH for EOD logic
│   │                      # Gap-fill: _detect_gaps() + _fill_gaps() (GAP_LOOKBACK_DAYS=7, 90-day cap)
│   │                      # Retry: _fetch_one() with 3 attempts, backoff 5s → 10s → 20s
│   ├── onboarding.py      # Symbol onboarding — shared entry point (post-Sprint 5b.5)
│   │                      # onboard_symbol(symbol, source, force=, include_predictions=)
│   │                      # Fetches ~1100d price + 100d FF + 100d volume + initial RSI/MACD
│   │                      # Used by server._onboard_symbol (add_to_watchlist flow) AND by
│   │                      # scripts/bootstrap.py (fresh-deployment CLI)
│   │                      # Skip-shortcut: rows>=500 in price_history → no refetch unless force=True
│   │                      # include_predictions=True uses is_timesfm_running() PROBE (non-blocking)
│   ├── analyst.py         # RSI(14) + MACD(12,26,9) + 2-layer cache
│   │                      # compute_signals(force=, persist=):
│   │                      #   force=True → skip DB cache, recompute (EOD job)
│   │                      #   persist=False → skip DB upsert (analyze_symbol on-the-fly)
│   ├── news.py            # News crawling via vnstock_news Crawler class + symbol matching
│   │                      # 4-phase approach: metadata → sort by date → skip existing URLs → fetch details
│   │                      # Retention policy: deletes articles > NEWS_RETENTION_DAYS old
│   │                      # Uses dayfirst=True for Vietnamese DD/MM date parsing
│   ├── alerter.py         # Telegram Bot API integration via httpx
│   │                      # send_message() + send_telegram_alert(), 4096-char truncation
│   ├── predictor.py       # TimesFM microservice HTTP client (Sprint 5a)
│   │                      # predict_symbol(), predict_batch(), _store_predictions()
│   ├── timesfm_launcher.py # Shared TimesFM subprocess launcher (post-Sprint 5b.5)
│   │                      # is_timesfm_running(), start_timesfm(),
│   │                      # ensure_timesfm_running() — used by both
│   │                      # start_with_timesfm.py and scheduler.py for pre-flight
│   ├── foreign_flow.py    # Foreign Flow (Khoi Ngoai) module (Sprint 6a)
│   │                      # fetch_and_store(), compute_flow_signals(), get_latest_flow()
│   │                      # fetch_flow_batch() for EOD job, enhanced metrics:
│   │                      #   room_pct, foreign_pct, relative_mag
│   ├── volume_confirm.py  # Volume Confirmation module (Sprint 6b, ~575 lines)
│   │                      # compute_volume_signals(symbol, target_date, force, persist)
│   │                      # get_latest_volume(symbol, days=30), compute_volume_batch()
│   │                      # Reads OHLCV from price_history (no API fetch)
│   │                      # 5-enum signals: STRONG_BULLISH/BULLISH/NEUTRAL/BEARISH/STRONG_BEARISH
│   │                      # Uses storage.fetch_ohlcv + holiday.get_trading_days
│   ├── scoring.py         # Sprint 7 — composite score 0-100 (RSI 25 + MACD 15 + Pred 20 + FF 15 + Vol 10 + Alignment 15)
│   │                      # compute_score(signal_data) -> dict, compute_alignment(),
│   │                      # compute_rr(entry, sl, tp1, direction), position_pct_for(score),
│   │                      # apply_conviction_adjustments(...), passes_short_gate(...)
│   │                      # Pinned numbers: VCB=75.28, MWG=25.36, HPG=26.00, FPT=36.53
│   ├── conflicts.py       # Sprint 7 — 13 per-symbol CHECK 5 rules + cross-agent rule 14
│   │                      # detect_conflicts(signal_data) -> list[dict]
│   │                      # detect_cross_agent_disagreements(merged_outputs)
│   ├── validation.py      # Sprint 7 — per-rule validators (no fixes, returns issue list)
│   │                      # validate_enum, validate_numeric_range, validate_positive,
│   │                      # validate_forecast_length, validate_symbol_data(data)
│   ├── cleaning.py        # Sprint 7 — applies CHECK 2+3 fixes (clamp/null/truncate/recompute)
│   │                      # clean_symbol_data(raw) -> (cleaned, log)
│   │                      # consensus_date(symbol_list) -> (date, outliers) for CHECK 4
│   │                      # summarize_status(log) -> "clean"|"fixed"|"errored"
│   ├── orchestration.py   # Sprint 7 — Section 1.3 batch allocation + CHECK 1 merge
│   │                      # allocate_batches(symbols, n_batches=5)
│   │                      # merge_agent_outputs(batches, master) -> (merged, dups, missing)
│   ├── news_filter.py     # Sprint 7 — v2 Step 5 mechanical filters
│   │                      # filter_by_recency (Pass 1: 48h->72h->7d expansion)
│   │                      # enforce_source_diversity (Pass 2: max 4 per source)
│   │                      # format_published_at, attach_matched_symbol
│   └── si_cache.py        # 24h TTL file cache for Special Interest deep-dive bundles
│                          # read_cache / write_cache / clear_cache
│                          # Path: .cache/special_interest_<SYM>.json
├── scripts/
│   └── bootstrap.py       # One-shot data bootstrap CLI for fresh machines (post-Sprint 5b.5)
│                          # Runs ONCE, BEFORE starting scheduler/server
│                          # Idempotent: symbols with >=threshold rows skipped unless --force
│                          # Flags: --force, --symbols, --skip-predictions, --skip-news,
│                          #        --threshold N, --dry-run
│                          # Logs to logs/bootstrap.log (rotating 5MB x 3)
│                          # See README §9.2 "First-time data bootstrap" for usage
├── timesfm-service/       # TimesFM prediction microservice (Sprint 5a)
│   ├── main.py            # FastAPI app at localhost:8100
│   ├── config.py          # Service configuration (model, device, thresholds)
│   ├── model.py           # TimesFM wrapper (singleton, GPU/CPU) + holiday-aware forecast dates (reads ../holidays.json)
│   └── requirements.txt   # ML dependencies (timesfm, torch, etc.)
└── tests/
    ├── test_sprint1.py        # 30 tests (Sprint 1 tools)
    ├── test_sprint2.py        # 15 tests (scheduler + watchlist + holiday)
    ├── test_sprint2_v2.py     # 15 tests (EOD job integration)
    ├── test_sprint3.py        # 26 tests (RSI/MACD signal computation)
    ├── test_sprint3_cache.py  # 38 tests (cache behaviour)
    ├── test_retry_warmup.py   # 16 tests (retry logic + warmup job)
    ├── test_config.py         # 31 tests (config loading + format validation)
    ├── test_sprint4_news.py   # 42 tests (news Crawler + MCP tools + retention + URL dedup)
    ├── test_signal_fix.py     # 12 tests (force/persist params, stale signal fix)
    ├── test_sprint4_telegram.py # 28 tests (Telegram alerter, config, truncation)
    ├── test_sprint5_prediction.py # 32 tests (TimesFM predictor, MCP tools, config)
    ├── test_timesfm_launcher.py # 23 tests (TimesFM launcher: health check, subprocess start, ensure_running, scheduler wire-up + TestTimesfmKeepalive)
    ├── test_foreign_flow.py   # 61 tests (foreign flow signals, enhanced metrics, MCP tools, EOD)
    ├── test_gap_fill.py       # 24 tests (gap detection, fill, onboarding)
    ├── test_volume_confirm.py # 55 tests (volume signal labels, streak, ratios, cache, batch + EOD, MCP tools, config, helpers)
    ├── test_scoring.py        # 51 tests (Sprint 7: v4 worked examples + R:R + alignment + conviction + SHORT gate; parametrized)
    ├── test_conflicts.py      # 23 tests (Sprint 7: 13 per-symbol + cross-agent + multi-rule; parametrized)
    ├── test_validation_cleaning.py # 44 tests (Sprint 7: enum/numeric validators + clean + consensus + batch alloc + merge)
    ├── test_news_filter.py    # 26 tests (Sprint 7: recency expansion + source cap + format + matched_symbol)
    ├── test_setup_metrics_allow_low.py # 9 tests (Sprint 7: allow_low_score=True for Special Interest deep-dive)
    ├── test_watchlist.py      # 15 tests (special_interest subset invariant + cascade drop on remove)
    ├── test_si_cache.py       # 11 tests (Sprint 5b.5: 24h TTL file cache read/write/clear)
    ├── test_renderer.py       # 37 tests (Sprint 5b.5: template injection + validation + byte-identity + MCP integration)
    └── test_bootstrap.py      # 15 tests (post-Sprint 5b.5: scripts/bootstrap.py CLI — argparse, dry-run, onboarding loop, skip gate)
```

**Key design principle:** `eod_job.py` is the single source of truth for EOD fetch logic. Both `scheduler.py` (automated) and `trigger_eod_fetch` MCP tool (manual) call `run_eod_job()` from here. Never duplicate fetch logic.

---

## 5. MCP TOOLS (36 total)

### Sprint 1 — Core fetch (7 tools)
| Tool | Description |
|---|---|
| `fetch_price_history` | OHLCV history for a symbol |
| `fetch_company_info` | Company overview |
| `fetch_financial_report` | Balance sheet / income / cash flow |
| `fetch_price_board` | Real-time price board for list of symbols |
| `get_latest_fetch` | Check last fetch timestamp for symbol+data_type |
| `get_cache_status` | Cache staleness status |
| `query_db` | Read-only SQL query (max 1000 rows) |

### Sprint 2 — Automation (6 tools, incl. Special Interest)
| Tool | Description |
|---|---|
| `add_to_watchlist` | Add symbol to watchlist.json. Auto-onboards new symbols: fetches ~1100d price history + 100d foreign flow + initial RSI/MACD signals |
| `remove_from_watchlist` | Remove symbol from watchlist.json (cascades: also drops from `special_interest` if flagged) |
| `add_to_special_interest` | Flag an existing watchlist symbol for the deep-dive dashboard section. Symbol must already be in the main watchlist (subset invariant). Soft cap at 5 entries with warning log |
| `remove_from_special_interest` | Unflag a symbol from the deep-dive section. Does NOT remove from the main watchlist |
| `trigger_eod_fetch` | Manually trigger EOD job (force=True bypasses trading day check) |
| `get_scheduler_status` | Status of APScheduler jobs. Response's `watchlist` dict now includes a `special_interest` list (subset of `symbols`) |

### Sprint 3 — Analysis (5 tools confirmed from server.py)
| Tool | Description |
|---|---|
| `get_signals` | Get RSI/MACD signals for a symbol (days=30 default) |
| `analyze_symbol` | Full analysis: fetch OHLCV → compute → return signals. On-the-fly uses `persist=False` (no DB pollution) |
| `clear_analyst_cache` | Clear analyst RAM cache manually |
| `get_ohlcv` | Get OHLCV data with RAM cache (TTL 1 hour) |
| `clear_ohlcv_cache` | Clear OHLCV RAM cache (symbol="" clears all) |

### Sprint 4a — News (3 tools)
| Tool | Description |
|---|---|
| `trigger_news_crawl` | Manually trigger news crawler (crawls cafef, vietstock, vneconomy) |
| `get_news` | Get news articles for a symbol (days=7 default) |
| `search_news` | Search news by keyword in title/summary (limit=10 default) |

### Sprint 4b — Telegram (1 tool)
| Tool | Description |
|---|---|
| `send_telegram` | Send a text message to the configured Telegram group (HTML formatting, auto-truncates to 4096 chars) |

### Sprint 5a — Prediction (2 tools)
| Tool | Description |
|---|---|
| `predict_symbol` | Generate 5-day price forecast via TimesFM AI model (direction + confidence + quantiles) |
| `get_predictions` | Read stored predictions from DB (no microservice call needed) |

### Sprint 6a — Foreign Flow (2 tools)
| Tool | Description |
|---|---|
| `get_foreign_flow` | Get foreign flow data for a symbol (days=30 default), includes signal labels + enhanced metrics |
| `fetch_foreign_flow_history` | Fetch and store historical foreign flow data from vnstock API + compute signals |

### Sprint 6b — Volume Confirmation (2 tools)
| Tool | Description |
|---|---|
| `get_volume_signals` | Get volume confirmation signals for a symbol (days=30 default), shows volume_ratio_20d/10d, signal label, streak |
| `compute_volume_history` | Backfill volume signals for last N trading days (no API fetch needed; reads from price_history) |

### Sprint 7 — Calculation Offload (5 tools)
Move dashboard math out of Claude prompts into local Python. Saves tokens; keeps Claude focused on narrative + judgment. See `prompts/aimts_dashboard_prompt_v2.md` and `prompts/aimts_orchestrator_v4.md` for usage.

| Tool | Description |
|---|---|
| `get_dashboard_bundle` | Per-symbol bundle: raw + derived score 0-100 + score_breakdown + alignment_detail + conflicts (13 rules) + validation_status + short_gate_tech_pass. Calls internal helpers directly (no JSON round-trip via analyze_symbol) |
| `rank_watchlist` | Score full watchlist (calls bundle for each), sort by score desc, return top_k. Also surfaces cross-agent disagreement conflicts (rule 14). Top-level response also includes the current `special_interest` list so the orchestrator can drive v2 Step 9.5 without a second tool call |
| `select_news_for_dashboard` | Apply v2 Step 5 mechanical filters: Pass 1 recency (48h→72h→7d), Pass 2 source diversity (max 4/source), format published_at as DD/MM/YYYY HH:MM, attach matched_symbol via news regex |
| `compute_trade_setup_metrics` | Validate trade setup levels + R:R + conviction adjustments (Pred/FF/Vol ±1) + position bracket (10→5, 8-9→3, 7→2) + SHORT gate. Claude picks levels; tool runs the math. Optional param `allow_low_score=True` (used by Special Interest deep-dive) keeps setups with adjusted_score<7 as valid informational cards (position_pct=0, `low_score_override=true` flag, R:R and SHORT gates still enforced) |
| `compute_score_only` | Score a hypothetical signal dict (no DB lookup). Backward-compat / what-if analysis |

### Sprint 5b.5 — Dashboard Rendering + Special Interest Cache (3 tools)
Data-layer split. Claude assembles only the 10 dashboard data constants (~5KB); the server injects them into `renderers/template.html` and writes both the HTML file and a JSON archive. Eliminates the v2/v4 pattern of emitting ~88KB HTML + a redundant code-block echo — saves ~23K output tokens per run. The 2 `*_special_interest_cache` tools power the 24h deep-dive cache used by prompts v3/v5.

| Tool | Description |
|---|---|
| `render_dashboard` | Render the AIMTS dashboard HTML from a data dict. Required keys: SYMBOLS_DATA, OHLCV_DATA, SCHEDULER_STATUS, NEWS_DATA, NEWS_SENTIMENT, TECHNICAL_SUMMARY, COMBINED_INSIGHTS, TRADE_SETUPS, SPECIAL_INTEREST_DATA, DASHBOARD_DATE. See `renderers/SCHEMA.md`. Server handles ALL escaping via `json.dumps(ensure_ascii=False)` + `</` → `<\\/` — Claude does NOT manually escape. Writes both `.dashboards/aimts_dashboard_YYYYMMDD.html` + companion `.dashboards/json/<stem>.json`. Collision suffix `_v2`…`_v99`. Returns `{status, html_path, json_archive_path, bytes_written, errors, warnings}`. |
| `get_special_interest_cache` | Read 24h-TTL file cache (`.cache/special_interest_<SYM>.json`) for deep-dive bundle. Cache hit → orchestrator skips API + WebSearch for this symbol. Returns `{hit, bundle?}`. |
| `save_special_interest_cache` | Persist assembled deep-dive bundle `{fundamental, related_news}` to the 24h cache after API + WebSearch fallback completes. |

---

## 6. WATCHLIST

Current 32 symbols:

```
Banking: VCB, BID, CTG, MBB, ACB, STB, HDB, VIB, TCB, SHB, SSB, TPB
Bluechip: FPT, HPG, VIC, MWG, VHM, VJC, GAS, PLX, SAB, MSN, PNJ, POW, BCM, BVH, GVR, SSI
Other: TCX, QCG, NVL, PDR
```

watchlist.json path: `C:\Users\Tung Manh Do\Desktop\ATG\Trading Task\Sprint 1\vnstock-mcp\watchlist.json`

**Schema:**
```json
{
  "symbols":          ["VCB", "FPT", ...],
  "special_interest": ["FPT"],         // subset of `symbols`, powers deep-dive section
  "source":           "VCI",
  "updated_at":       "2026-04-20T..."
}
```

**`special_interest` invariant (enforced by `modules/watchlist.py`):**
- Must be a strict subset of `symbols` — `add_special_interest` rejects symbols not in the main watchlist.
- `save_watchlist()` hard-raises `ValueError` on non-subset (programmer-error guard).
- `load_watchlist()` soft-filters offenders from the returned dict with a WARN log and does NOT rewrite the file (self-healing; the user can see and fix a hand-edit typo).
- `remove_symbol()` cascades: dropping a symbol from `symbols` also removes it from `special_interest` if present; the response then includes `cascaded_from_special_interest: true`.
- Soft cap at 5 entries (warning log only, still allowed) to keep dashboard generation fast.

---

## 7. SCHEDULER JOBS (7 jobs in scheduler.py)

All job times derive from `SCHEDULER_EOD_TIME` (default `15:00`, deployment `15:15`). Warmup = EOD-5min, news = EOD+2min, prediction = EOD+5min.

| Job ID | Schedule | Function | misfire_grace_time |
|---|---|---|---|
| `cache_clear` | `SCHEDULER_CACHE_CLEAR_TIME` (09:00) Mon–Fri | Clear analyst RAM cache before trading day | 3600s |
| `warmup` | EOD_TIME - 5min Mon–Fri | Pre-heat DB connection + TimesFM pre-flight (`ensure_timesfm_running()`) before EOD job | 120s |
| `eod_fetch` | `SCHEDULER_EOD_TIME` Mon–Fri | Gap-fill + EOD fetch + signals + foreign flow + volume + predictions | 3600s |
| `news_crawl` | EOD_TIME + 2min Mon–Fri | Post-EOD news crawl from financial sites | 3600s |
| `prediction` | EOD_TIME + 5min Mon–Fri | TimesFM batch predictions for watchlist (if `TIMESFM_ENABLED`) — calls `ensure_timesfm_running()` as backup pre-flight | 3600s |
| `timesfm_keepalive` | Every `TIMESFM_KEEPALIVE_INTERVAL_MINUTES` (default 15 min), all week (if `TIMESFM_ENABLED` + interval > 0) | `ensure_timesfm_running()` — cheap HTTP `/health` probe when up; respawn subprocess when down. Covers weekends and the window between scheduler boot and 15:10 warmup when Mon–Fri jobs aren't active | 60s |
| `db_keepalive` | Every `DB_KEEPALIVE_INTERVAL_MINUTES` (30 min), all week | `SELECT 1` to keep TCP connection alive (if interval > 0) | 60s |

---

## 8. DATABASE SCHEMA

**DB:** `vnstock_mcp` | **User:** `vnstock` | **Host:** localhost

| Table | Migration | Key Fields |
|---|---|---|
| `price_history` | 001_init.sql | symbol, time (timestamptz), open, high, low, close, volume, source, created_at |
| `fetch_log` | 001_init.sql | id, symbol, fetched_at, status, rows_inserted, error_message, source, duration_ms |
| `scheduler_run` | 002_scheduler.sql | id, run_at, triggered_by, symbols_total, symbols_success, symbols_failed, duration_ms, status, error_message |
| `signals` | 003_signals.sql | symbol, signal_date, indicator, value, signal_label (OVERBOUGHT/OVERSOLD/BULLISH_CROSS/BEARISH_CROSS/NEUTRAL), UNIQUE(symbol, signal_date, indicator) |
| `news_articles` | 004_news.sql | symbol (nullable), title, source_site, url (UNIQUE), published_at, fetched_at, summary, content, category, author |
| `predictions` | 005_predictions.sql | symbol, prediction_date, target_date, horizon_day, predicted_close, quantile_10/50/90, direction, confidence, model_version |
| `foreign_flow` | 006_foreign_flow.sql | symbol, flow_date, buy/sell_volume/value, net_volume/value, room_remaining/total/pct, foreign_pct, relative_mag, signal_label, streak_days |
| `volume_signals` | 007_volume_signals.sql | symbol, signal_date, volume, close, price_change_pct, avg_volume_20d/10d, volume_ratio_20d/10d, signal_label (STRONG_BULLISH/BULLISH/NEUTRAL/BEARISH/STRONG_BEARISH), streak_days |

All tables owned by user `vnstock`. Each migration must end with:
```sql
ALTER TABLE <table_name> OWNER TO vnstock;
```

---

## 9. CONFIGURATION (.env fields)

```env
# Vnstock Gold API
VNSTOCK_API_KEY=<required, no default>

# PostgreSQL
POSTGRES_HOST=localhost
POSTGRES_PORT=5432
POSTGRES_DB=vnstock_mcp
POSTGRES_USER=vnstock
POSTGRES_PASSWORD=<required, no default>

# MCP Server (not used in STDIO mode, but declared in config.py)
MCP_HOST=0.0.0.0
MCP_PORT=8000

# App
DEFAULT_SOURCE=VCI
LOG_LEVEL=INFO

# Cache TTL (in minutes — converted to seconds via * 60 in code)
OHLCV_CACHE_TTL_MINUTES=60
PRICE_CACHE_TTL_MINUTES=60

# Scheduler times (HH:MM format, ICT)
SCHEDULER_EOD_TIME=15:00
SCHEDULER_CACHE_CLEAR_TIME=09:00

# DB keepalive interval (minutes, 0 to disable)
DB_KEEPALIVE_INTERVAL_MINUTES=30

# News module (Sprint 4a)
NEWS_FETCH_ENABLED=true
NEWS_CACHE_TTL_MINUTES=120
NEWS_MAX_ARTICLES_PER_SYMBOL=20
NEWS_RETENTION_DAYS=30

# Telegram alerts (Sprint 4b)
TELEGRAM_BOT_TOKEN=<your bot token from @BotFather>
TELEGRAM_CHAT_ID=<group or user chat ID>
TELEGRAM_ENABLED=true

# TimesFM prediction service (Sprint 5a)
TIMESFM_ENABLED=true
TIMESFM_SERVICE_URL=http://localhost:8100
TIMESFM_FORECAST_HORIZON=5
TIMESFM_REQUEST_TIMEOUT=30
TIMESFM_KEEPALIVE_INTERVAL_MINUTES=15   # Interval for scheduler keepalive job (/health probe + respawn); 0 to disable

# Foreign Flow (Sprint 6a)
FOREIGN_FLOW_ENABLED=true

# Volume Confirmation (Sprint 6b)
VOLUME_CONFIRM_ENABLED=true
VOLUME_HIGH_RATIO=1.5
VOLUME_STRONG_RATIO=2.0
```

Config constraints:
- `VNSTOCK_API_KEY` and `POSTGRES_PASSWORD` have **no default values** — must be in `.env`
- `postgres_dsn` is the only `@property` in config.py (computed from host/port/db/user/password)
- TTL conversion fields (`OHLCV_CACHE_TTL_SECONDS`, `PRICE_CACHE_TTL_SECONDS`) are plain inline multiplication, NOT properties
- Gold API tier: `golden`, registered under name: Thuy Vu
- Hardcoded API keys are **prohibited** (CEO security requirement)

---

## 10. CACHE ARCHITECTURE

Two in-process RAM caches (analyst + OHLCV) plus one on-disk 24h file cache for Special Interest deep-dive bundles.
Note: Foreign flow and volume_confirm modules have **no RAM cache** — DB-only storage, data accessed infrequently.

**Special Interest bundle cache (`modules/si_cache.py`, on-disk):**
- Path: `.cache/special_interest_<SYMBOL>.json` (one file per flagged symbol)
- TTL: 24 hours (configurable per read via `max_age_hours`)
- Contents: `{fundamental: {industry, market_cap_bn_vnd, business_summary, recent_quarters[], source_notes[]}, related_news: [...]}`
- Use case: dashboard-prompt Step 9.5 / orchestrator Section 6.8 write the assembled API + WebSearch bundle here after it first builds. Next-day dashboard run gets a cache hit → skips both API and WebSearch for that symbol
- MCP surface: `get_special_interest_cache(symbol, max_age_hours=24)` → `{hit, bundle?}`, `save_special_interest_cache(symbol, bundle_json)`
- Corruption/missing-timestamp handling: log WARN + return None (caller falls through to fresh assembly)
- Manual clear: `modules.si_cache.clear_cache(symbol=None)` deletes one or all files

**Analyst cache (`_price_cache` in `analyst.py`):**
- Activates only during the ~few minutes the EOD job runs at 15:00
- Stores OHLCV data fetched from DB to avoid repeated DB reads during signal computation
- Cleared at 09:00 ICT daily (scheduled) and on-demand via `clear_analyst_cache` tool
- Cache key: symbol string

**OHLCV cache (`_ohlcv_cache` in `server.py`):**
- Serves repeated `get_ohlcv(symbol, days)` calls within a session
- Cache key: `f"{symbol}_{days}"` (e.g., `"VCB_30"`)
- TTL: `OHLCV_CACHE_TTL_SECONDS` (= `OHLCV_CACHE_TTL_MINUTES * 60`)
- Cleared via `clear_ohlcv_cache(symbol="")` (empty string clears all)

**DB stale-check (in `compute_signals`):**
- Checks `signals` table for today's signals before recomputing
- If today's signals exist → return from DB immediately (no recompute)
- `force=True` (used by EOD job) bypasses this check and always recomputes
- `persist=False` (used by `analyze_symbol` on-the-fly) skips DB upsert to avoid polluting the signals table with incomplete data
- This prevents the bug where on-the-fly signals cached before 15:00 would block EOD from writing correct signals

---

## 11. EOD JOB INTERNALS (eod_job.py)

`run_eod_job()` flow:
1. Check `is_trading_day()` from `holiday.py` (skips weekends + Vietnamese holidays)
2. Load watchlist from `watchlist.json`
3. **Gap detection + fill:** `_detect_gaps()` checks last 7 calendar days for missing data, `_fill_gaps()` backfills any gaps (non-critical, wrapped in try/except)
4. Fetch today's data: pipeline (vnstock_pipeline, Gold) with fallback to sequential `_fetch_one()` per symbol
5. Retry: 3 attempts per symbol, backoff 5s → 10s → 20s
6. Compute signals: `compute_signals(force=True)` in `analyst.py` (overwrites stale signals)
7. Fetch foreign flow: `fetch_flow_batch()` from `foreign_flow.py` (if `FOREIGN_FLOW_ENABLED`)
8. Compute volume confirmation: `compute_volume_batch()` from `volume_confirm.py` — reads OHLCV directly from price_history (no API fetch), classifies into 5-label enum (if `VOLUME_CONFIRM_ENABLED`)
9. TimesFM predictions: `predict_batch()` from `predictor.py` (if `TIMESFM_ENABLED`)
10. Log to `fetch_log` + `scheduler_run` tables

`force=True` parameter on `trigger_eod_fetch` MCP tool bypasses trading day check.

**Symbol onboarding** (`modules/onboarding.py::onboard_symbol`, wrapped by `server.py::_onboard_symbol` for the MCP tool path): when `add_to_watchlist()` adds a new symbol (status="added"), the server invokes `onboard_symbol()` which fetches ~1100 days of price history (for TimesFM), 100 days of foreign flow, 100 trading days of volume signals, and computes initial RSI/MACD signals. Accepts `force=False` (skip price-history fetch if `price_history.rows >= 500`) and `include_predictions=False` (opt-in single-symbol TimesFM forecast; probes with `is_timesfm_running()` so a down service skips silently rather than blocking for cold start). The same `onboard_symbol()` is reused by the standalone `scripts/bootstrap.py` CLI for fresh-machine data population — see README §9.2 "First-time data bootstrap" for CLI usage.

**TimesFM pre-flight** (post-Sprint 5b.5): the `warmup` job (`scheduler.py`, `scheduled_warmup`) calls `ensure_timesfm_running()` from `modules/timesfm_launcher.py` after DB warmup — ensures the TimesFM microservice is alive before the EOD prediction window (addresses the "Claude Desktop closed → TimesFM not running → prediction job skips" failure mode). The `prediction` job also calls `ensure_timesfm_running()` as a backup check. Module exports: `is_timesfm_running()` (health probe), `start_timesfm()` (subprocess launch), `ensure_timesfm_running()` (check + start + wait).

---

## 12. VNSTOCK LIBRARY

| Module | Version | Tier | Status |
|---|---|---|---|
| `vnstock` (Community) | v3.5.0 | Free | Active |
| `vnstock_data` | v3.0.0 | Gold (Bronze+) | Active |
| `vnstock_ta` | (verify) | Silver+ | Installed, active |
| `vnstock_pipeline` | v2.0.1 | Gold only | Installed |
| `vnstock_news` | v2.2.0 | Silver+ | Active (Python 3.14) |

**7-layer Unified UI (vnstock_data v3.0.0):**
```
Market / Reference / Fundamental / Analytics / Alternative / Macro / Insights
```

**Default code pattern (Layer 2 — Core Adapter):**
```python
from vnstock_data import Quote, Finance, Trading, Company, Listing
quote = Quote(symbol="VCI", source="VCI")   # source= MANDATORY
df = quote.history(start="2024-01-01", end="2025-03-19", interval="d")
```

**DO NOT USE:**
```python
# BROKEN — TCBS screener
from vnstock import Screener  # ← DO NOT USE

# CORRECT
from vnstock_data import Insights
Insights().screener()
```

---

## 13. SPRINT HISTORY & STATUS

| Sprint | Theme | Status | Git Tag | Key Deliverables |
|---|---|---|---|---|
| S1 | Prove it works | ✅ Done | v0.1.0 | 7 MCP tools, price_history + fetch_log tables, 30 tests |
| S2 | Automate it | ✅ Done | v0.2.0 | scheduler.py, APScheduler, watchlist CRUD, 4 tools, holiday.py, eod_job.py |
| S3 | Make it smart | ✅ Done | v0.3.0 | analyst.py RSI+MACD, 003_signals.sql, 2-layer cache, 4 scheduler jobs |
| S3.1 | Config + reliability | ✅ Done | v0.3.1 | Configurable TTL + scheduler times, retry logic, warmup job, test_config.py, test_retry_warmup.py |
| Dashboard | Artifact Dashboard | ✅ Done | — | dashboard_prompt.md (+ Trade Setups), CLAUDE.md, README.md, watchlist expanded to 32 |
| S4a | Make it aware (News) | ✅ Done | — | modules/news.py, 004_news.sql, 3 MCP tools, news_crawl job, retention policy, force/persist fix, 38+12 tests |
| S4b | Make it aware (Telegram) | ✅ Done | — | modules/alerter.py, send_telegram tool, httpx, 28 tests |
| S5a | Make it predict (TimesFM) | ✅ Done | — | modules/predictor.py, timesfm-service/, 005_predictions.sql, 2 MCP tools, 32 tests |
| S5b | Make it solid | 📋 Planned | — | Docker, test coverage >80% all modules |
| S6a | Track foreign flow | ✅ Done | — | modules/foreign_flow.py, 006_foreign_flow.sql, 2 MCP tools, scoring rebalance (5-component), gap-fill + symbol onboarding, 46+15 tests |
| S6b | Volume confirmation | ✅ Done | — | modules/volume_confirm.py, 007_volume_signals.sql, 2 MCP tools (24→26), scoring rebalance (Pred 30→20, +Volume 10), 4-way alignment, 55 tests |
| S7  | Calculation offload | ✅ Done | — | 6 new modules (scoring/conflicts/validation/cleaning/orchestration/news_filter), 5 new MCP tools (26→31), prompts v2/v4 strip ~290 lines of inline formula, 80+29+50+26 tests |
| S5b.5 | Data-layer split | ✅ Done | — | `renderers/` package (template.html + render_html.py + SCHEMA.md), `render_dashboard` MCP tool (35→36), prompts v3/v5 (v2/v4 kept as fallback), 71 new tests, saves ~23K output tokens per dashboard run |
| S6c | Make it complete | 📋 Planned | — | Intraday data, FX rates, macro indicators, full README |

**Total tests:** 679 `def test_` functions across 24 test files (pytest runnable count may be higher due to `@pytest.mark.parametrize`). Sprint 5b.5 added 4 files: test_renderer (37), test_si_cache (11), test_watchlist (15), test_setup_metrics_allow_low (8). Post-Sprint 5b.5: test_timesfm_launcher grew 20→23 (TestTimesfmKeepalive added), test_gap_fill grew 21→24, test_setup_metrics_allow_low grew 8→9, and new file test_bootstrap.py (15, covers scripts/bootstrap.py CLI).

### Sprint 3 key technical decisions:
- RSI(14) and MACD(12,26,9) implemented in pure pandas (not vnstock_ta directly) for reliability
- Thresholds: RSI > 70 = overbought, RSI < 30 = oversold, MACD crossover detection
- `signals` table has `UNIQUE(symbol, signal_date, indicator)` for upsert

### Sprint 3 bugs fixed:
- RSI returning NaN for perfectly trending series → fixed in pandas calculation
- Monkeypatch targeting wrong module namespace → server.get_latest_signals, not analyst.get_latest_signals
- PostgreSQL table ownership error → must run `ALTER TABLE signals OWNER TO vnstock`
- `PRICE_CACHE_TTL_SECONDS` declared twice in analyst.py → removed duplicate
- EOD job not running on 2026-04-03 (scheduler restarted before 15:00) → fixed with misfire_grace_time=3600s

### Sprint 4a key decisions:
- News retention policy: auto-delete articles older than `NEWS_RETENTION_DAYS` (default 30) before each crawl
- `force=True` / `persist=False` params added to `compute_signals()` to fix stale signal bug
- EOD job passes `force=True` → always overwrites; `analyze_symbol` passes `persist=False` → no DB pollution
- Watchlist expanded from 18 → 32 symbols (added banking, bluechip, other sectors)
- News crawler uses `Crawler` class (not `BatchCrawler`) with 4-phase approach: metadata → date sort → DB URL dedup → fetch details
- `dayfirst=True` on `dateutil.parser.parse()` for Vietnamese DD/MM date format

### Sprint 4a bugs fixed:
- Stale signals: `analyze_symbol` on-the-fly signals cached before 15:00 blocked EOD job from writing correct values → fixed with `force=True` in EOD, `persist=False` in on-the-fly
- News articles accumulating without bound → fixed with retention policy (`NEWS_RETENTION_DAYS`)
- `BatchCrawler` fetched oldest articles from sitemap (XML document order) → replaced with `Crawler` + date-descending sort
- `BatchCrawler` used `temp_articles.csv` that persisted and blocked new URLs → replaced with DB-based URL dedup via `_get_existing_urls()`
- `dateutil.parser.parse("10/04/2026")` interpreted as MM/DD (October 4) → fixed with `dayfirst=True` for Vietnamese DD/MM format

### Sprint 4b key decisions:
- `httpx` chosen over `requests` for async-friendly HTTP client (Telegram Bot API)
- Message auto-truncation to 4096 chars (Telegram limit) with "..." suffix
- `_check_telegram_config()` validates token + chat_id + enabled flag before every send
- `send_telegram` MCP tool delegates to `send_telegram_alert()` in `modules/alerter.py`
- Config fields use empty-string defaults for token/chat_id (graceful skip when not configured)

### Sprint 5a key decisions:
- TimesFM microservice architecture: separate Python process with FastAPI at `localhost:8100`
- `modules/predictor.py` is HTTP client only — no ML dependencies in MCP server
- `predict_batch()` for scheduler bulk predictions, `predict_symbol()` for on-demand
- Predictions stored in DB (`predictions` table) — `get_predictions` reads from DB without microservice call
- Graceful degradation: if TimesFM service is down, tools return error dict instead of crashing
- `analyze_symbol` enriched with prediction data from DB (no microservice call)

### Sprint 6a key decisions:
- `Trading.foreign_trade()` from vnstock_data as data source (VCI/CAFEF, not KBS)
- Separate `foreign_flow` table (not reusing `signals` table) — stores raw + derived + enhanced data
- 5 signal labels: STRONG_INFLOW, INFLOW, NEUTRAL, OUTFLOW, STRONG_OUTFLOW (streak threshold = 3 days)
- 3 enhanced metrics: `room_pct` (foreign ownership room %), `foreign_pct` (foreign vol / total vol %), `relative_mag` (today vs 20d avg)
- Scoring rebalanced to 5 components: RSI(25) + MACD(15) + Prediction(30) + ForeignFlow(15) + Alignment(15) = 100
- Prediction component reduced from 45→30 pts; alignment now considers 3-way agreement (RSI + MACD + FF)
- Integrated into EOD job pipeline (after signals, before predictions) — no separate scheduler job
- DB-only storage (no RAM cache) — foreign flow data accessed infrequently
- Orchestrator verification checks extended: CHECK 2 (enum), CHECK 3 (numerical), CHECK 5 (conflict detection)
- **Gap-fill mechanism**: `_detect_gaps()` + `_fill_gaps()` in eod_job.py — checks last 7 days for missing data, backfills before today's fetch
- **Symbol onboarding**: `_onboard_symbol()` in server.py — fetches ~1100d price + 100d FF + initial signals when a new symbol is added via `add_to_watchlist`
- EOD time pushed from 15:00 → 15:15 (via `.env` override) to ensure API data availability

### Sprint 6a bugs fixed:
- vnstock_data v3.0.1 VCI Trading explorer crashes on empty DataFrame (AttributeError on `.columns.str.replace()`) → defensive catch in `fetcher.py::fetch_foreign_trade()` returns empty DataFrame
- Monkeypatch for local imports: when a function uses `from X import Y` inside its body, patch at source (`X.Y`) not at usage module

### Sprint 6b key technical decisions:
- Volume reads OHLCV directly from `price_history.volume` (BIGINT) — no separate API fetch needed (unlike FF)
- Mirrors Foreign Flow architecture: same 5-enum signal pattern, same DB table layout, same EOD batch wrapper
- 5 signal labels: STRONG_BULLISH (price up + vol >= 2.0x), BULLISH (>= 1.5x), NEUTRAL, BEARISH, STRONG_BEARISH
- 20-day average is the primary baseline (drives signal_label); 10-day average is display-only (for dashboard)
- PRICE_CHANGE_NOISE_PCT = 0.1 — moves smaller than 0.1% are NEUTRAL regardless of volume
- Scoring rebalanced: 6 components (RSI 25 + MACD 15 + Pred 20 + FF 15 + **Volume 10** + Alignment 15 = 100)
- Alignment expanded from 3-way to 4-way (RSI + MACD + FF + Volume): 4=15, 3=12, 2=8, 1=4, 0=0
- Integrated into EOD pipeline after FF, before predictions — no separate scheduler job
- DB-only storage (no RAM cache) — same as FF
- Symbol onboarding fetches ~100d backfill via `compute_volume_history` MCP tool
- Orchestrator verification CHECK 5 extended with Vol/Forecast, Vol/MACD, Vol/FF disagreements + "khoi luong chua xac nhan" warning

### Dashboard prompt v2 key decisions:
- 2-pass news selection in STEP 5: recency filter first (48h → 72h → 7d expansion), then importance ranking
- STEP 10 mandatory rules: JS string escaping (`\"`, `\u201c`/`\u201d`) + HTML UTF-8 preservation (never `\uXXXX` in HTML)
- Prevents Claude Desktop from converting Vietnamese HTML text to Unicode escapes (which render as literal `\u1EA5t`)

### Sprint 7 key technical decisions:
- Move all deterministic dashboard math (composite scoring, R:R, conviction ±1, position bracket, SHORT gate, 14 conflict rules, CHECK 2/3 clamps + recompute, CHECK 4 consensus, news 2-pass mechanical filters, batch allocation) into 6 pure-Python modules
- Five new MCP tools wrap the modules: `get_dashboard_bundle` (per-symbol, fat), `rank_watchlist` (orchestrator-level), `select_news_for_dashboard`, `compute_trade_setup_metrics` (Claude picks levels, tool runs math), `compute_score_only` (what-if)
- `get_dashboard_bundle` calls module-level helpers directly (NOT `analyze_symbol`) to skip the JSON round-trip — Plan-agent F2/F3
- Treat `pred_direction ∈ {None, "", "N/A", "NEUTRAL"}` as equivalent — `analyze_symbol` returns "N/A" not None when no prediction row
- `clean_symbol_data` truncates `pred_forecast_5d` first to 5 elements, THEN computes `pred_target_5d = forecast[-1]` — Plan-agent edge case 1
- Conviction adjustments clamp to [1, 10]: base=9 + 3×(+1) → 10, base=2 + 2×(-1) → 1
- `position_pct_for(score < 7)` returns None → caller discards the setup ("7/10 or higher" — raised from 5/10 on 2026-04-23 to reduce noise in Trade Setups Suggestions)
- `passes_short_gate` requires news_negative_count from caller because sentiment is classified by Claude (not in DB) — Plan-agent F6
- News recency uses `published_at` (not `fetched_at`) to avoid Friday-evening miss when EOD job runs at 09:00 next day
- News source diversity does NOT pad to limit if fewer survive (returns what it has) — Plan-agent edge case 6
- Date consensus tie-breaker: later (chronological) date wins — Plan-agent edge case 7
- 14 conflict rules: 13 per-symbol in `modules/conflicts.py::PER_SYMBOL_RULES` + 1 cross-agent in `detect_cross_agent_disagreements`
- Worked examples (VCB=75.28, MWG=25.36, HPG=26.00, FPT=36.53) pinned in `tests/test_scoring.py::test_v4_worked_example_*` — single source of truth, prompts strip them
- v2 dashboard prompt Steps 3, 5, 9 stripped: ~225 lines of formula/example replaced with ~40 lines of tool-call instructions
- v4 orchestrator prompt Sections 3, 4 (CHECK 2/3/5), 5, 6.1, 6.3, 6.7 stripped: ~290 lines of inline math removed
- `compute_trade_setup_metrics` enforces ENTRY/SL sign per direction (LONG: sl<entry<tp1, SHORT: tp1<entry<sl), R:R ≥ 1.2, SHORT gate, position bracket — returns `valid: false` with `error_msg` on any violation
- Tests: 80 (scoring) + 29 (conflicts) + 50 (validation+cleaning+orchestration) + 26 (news filter) = 185 new → 586 total at Sprint 7 close. Counts above reflect the state at that time; after Sprint 5b.5 consolidation + parametrize refactor, current `def test_` functions are scoring 51 / conflicts 23 / validation_cleaning 44 / news_filter 26. See §4 for current per-file numbers.

### Sprint 5b.5 key technical decisions:
- Split the dashboard into `renderers/template.html` (878 lines, fixed — all CSS + render functions + enum lookup dicts + Chart.js configs) and 10 dynamic data constants Claude emits as a dict. Saves ~23K output tokens per dashboard run (~82% reduction).
- Placeholder convention `/*<<KEY>>*/` — a JS block comment containing angle brackets. Inert in script blocks after substitution, doesn't occur in realistic user data, distinct from v2's `/* fill in */` marker.
- Zero new dependencies — used plain `str.replace()` + `json.dumps(ensure_ascii=False)` instead of Jinja2. Works with Python stdlib only.
- New MCP tool `render_dashboard(data, output_path)` in `server.py`. Thin wrapper over `renderers.render_html.render()` (imported as `_render_dashboard_impl`). The pure-function module is testable in isolation without an MCP transport.
- Template was extracted from known-good `.dashboards/aimts_dashboard_20260420.html` via `renderers/_build_template.py` — the utility stays in the package so a future maintainer can rebuild cleanly if the template drifts. Guard test `test_template_built_from_known_good` enforces byte-match.
- User-data containing literal `/*<<` trips a post-injection sanity `AssertionError` — protective behavior (Claude prose wouldn't organically produce `/*<<` sequences, so this catches accidental placeholder leakage).
- `</` in prose is belt-and-suspenders escaped to `<\\/` inside the JSON string after `json.dumps` — prevents `</script>` from user prose accidentally closing the embedding `<script>` block.
- `inject_data()` uses `str.replace(..., count=1)` so each placeholder is replaced exactly once — defends against the edge case where prior keys' user data happens to contain a lookalike of a later key's placeholder.
- Filename collision policy lifted verbatim from v4 Section 7.3: `_v2`, `_v3`, ..., `_v99`. Beyond that a `ValueError` is raised (clean `.dashboards/` manually).
- Companion JSON archive at `.dashboards/json/<same-stem>.json` is written alongside every HTML — lets us rebuild a past dashboard's HTML at any time without re-running Claude (cheap migration path when we change the template later).
- Prompts v3/v5 are new files; v2/v4 are preserved on disk as fallback. Rollback = one-line reference swap in the orchestrator.
- Tests: 37 `def test_` in `tests/test_renderer.py` (2 load_template + 14 validate_data incl. 10 parametrized missing-key + 7 inject_data + 4 resolve_output_path + 4 render end-to-end + 6 MCP tool integration + 4 byte-identity UI preservation) + 11 in `test_si_cache.py` + 15 in `test_watchlist.py` + 8 in `test_setup_metrics_allow_low.py` = 71 new. Total was 637 `def test_` across 22 files at Sprint 5b.5 close; immediately after, `test_timesfm_launcher.py` (20 tests) landed → 657 across 23 files. Further post-Sprint 5b.5 additions (TimesfmKeepalive +3, gap_fill +3, setup_metrics_allow_low +1, new `test_bootstrap.py` +15) brought the running total to **679 across 24 files** — see §4 and §13 opening for the current per-file breakdown. All pass.

### Dashboard milestone completed:
- `prompts/dashboard_prompt.md` — system prompt for HTML dashboard + Trade Setups section (Senior Trader persona, entry/SL/TP/R:R)
- `prompts/aimts_dashboard_prompt_v2.md` — enhanced prompt v2 with strict output rules
- `CLAUDE.md` — comprehensive project instructions added
- `README.md` — full setup guide for new developers (English)
- Watchlist expanded from 18 → 32 symbols

---

## 14. GIT STATE

```
main branch:    bb7069e (dashboard artifact rotate — content is Sprint 5 era, not synced with Sprint 5b.5/6/7)
develop branch: d196f58 (14 commits ahead of main) — README Mac Mini M4 guide + project-local venv pattern
```

**Pending:**
- [x] Update `holidays.json` with 2027 data (done 2026-04-28 — also fixed 2026 errors: Hung Kings was wrongly listed as 2026-03-27 → corrected to 2026-04-27 comp Mon (lunar 10/3 = Sun 26/04); Quoc Khanh was 2/9+3/9 → corrected to 31/8+1/9+2/9 per HOSE official trading calendar. 2027 entries marked tentative pending Bo Noi vu nghi dinh (~Q4 2026); compensatory days for weekend overlaps now baked in.)
- [x] Upgrade Python to 3.14 (done — vnstock_news + scipy now available)
- [x] Run migration 004_news.sql on production DB (done)
- [x] Run migration 005_predictions.sql on production DB (done)
- [x] Run migration 006_foreign_flow.sql on production DB (done)
- [x] Run migration 007_volume_signals.sql on production DB (done)
- [x] Add lxml to requirements.txt (done)
- [x] First formal architecture doc landed: [docs/architecture-aimts-2026-04-28.md](docs/architecture-aimts-2026-04-28.md) (BMAD Phase 3 retrospective; v0.8.5-dev; 36 MCP tools / 21 modules / 7 migrations / 10 NFRs with code citations; condensed ~6.2K words / ~13 pages)
- [ ] Merge develop → main (14 commits: Sprint 5b.5 renderers + orchestrator v5 + prompts v3 + si_cache + 5 Sprint 7 MCP tools + TimesFM launcher + foreign-flow realtime fix + bootstrap CLI + Mac M4 guide)
- [ ] Tag releases on main after merge — v0.4.0 (Sprint 4 news+Telegram), v0.5.0 (Sprint 5a TimesFM), v0.6.0 (Sprint 6a foreign flow), v0.7.0 (Sprint 6b volume confirmation), v0.8.0 (Sprint 7 calculation offload), v0.8.5 (Sprint 5b.5 data-layer split). Only v0.3.0 and v0.3.1 exist currently.

**Branch strategy:**
- `main` = live, working code. Never edit directly.
- `develop` = staging. All new code goes here first.
- `feature/<name>` = one task. Create → use → merge → delete.
- `hotfix/<name>` = emergency fix only. Branch from main, merge back to both main and develop.

**Commit message format:**
```
add:    add: news module with vnstock_news integration
fix:    fix: null crash in price_board
update: update: scheduler warmup time to 14:55
remove: remove: hardcoded API key from config.py
```

**Version tags:**
```
v0.1.0 → Sprint 1 MVP
v0.2.0 → Sprint 2 (automation)
v0.3.0 → Sprint 3 (RSI/MACD)
v0.3.1 → Sprint 3 config improvements
v0.4.0 → Sprint 4 (news + Telegram) ← ready to tag
v0.5.0 → Sprint 5 (prediction + Docker) ← S5a done, ready to tag
v0.7.0 → Sprint 6 (foreign flow + volume confirmation)
v0.8.0 → Sprint 7 (calculation offload — dashboard math moves to Python)
v1.0.0 → Sprint 6 (complete)
```

---

## 15. SPRINT 4 PLAN — News + Telegram

### Prerequisites
- [x] Tag v0.3.1 and merge develop → main ✅
- [x] Upgrade Python to 3.14 ✅

### Sprint 4a deliverables (DONE)
- [x] `modules/news.py` — vnstock_news integration + retention policy
- [x] `migrations/004_news.sql` — news_articles table
- [x] MCP tools: `get_news`, `search_news`, `trigger_news_crawl`
- [x] Scheduler: news_crawl job at 15:02 ICT
- [x] `force=`/`persist=` params on `compute_signals()` — stale signal bug fix
- [x] `test_sprint4_news.py` (38 tests) + `test_signal_fix.py` (12 tests)

### Sprint 4b deliverables (DONE)
- [x] `modules/alerter.py` — Telegram bot integration via httpx
- [x] MCP tool: `send_telegram(message)` — HTML formatting, 4096-char truncation
- [x] `test_sprint4_telegram.py` (28 tests)

### Telegram bot setup
- Bot token goes in `.env` as `TELEGRAM_BOT_TOKEN`
- Chat/group ID goes in `.env` as `TELEGRAM_CHAT_ID`
- Never hardcode tokens

### End-state workflow
Times derive from `SCHEDULER_EOD_TIME` (default 15:00, deployment 15:15):
```
EOD_TIME   → scheduler: gap-fill + fetch EOD + compute signals + fetch foreign flow
EOD+2 min  → scheduler: crawl news for watchlist symbols
EOD+5 min  → scheduler: TimesFM batch predictions (if enabled)
After all  → user opens Claude Desktop
           → Claude synthesizes: price data + signals + foreign flow + news + predictions from DB
           → user reviews → approves → send_telegram tool fires
```

---

## 16. WORKFLOW RULES FOR CLAUDE CODE

### 16.1 — Never assume function names
Read the actual source file before writing any code that imports from existing modules. Ask Tùng to paste the relevant file or its function signatures. Use exact names.

### 16.2 — Check library versions before writing code
```powershell
& "C:\Users\Tung Manh Do\.venv\Scripts\python.exe" -m pip show apscheduler
```
APScheduler 3.x vs 4.x have incompatible APIs (`next_run_time` was removed in 4.x).

### 16.3 — Code delivery format
- Create APPLY guide: step-by-step instructions for integration
- Clearly separate new files from patches to existing files
- Include verification steps after each major integration step
- Full PowerShell commands with absolute paths

### 16.4 — Testing discipline
- Write tests alongside new code, not as afterthought
- Correct monkeypatch paths (Section 3.7)
- Run full test suite after changes: `pytest tests/ -v`
- Target: maintain > 80% coverage

### 16.5 — Design before code
For any new module or feature: present architecture with key design questions, get confirmation, then generate code.

### 16.6 — Migration discipline
Every new DB table needs:
1. `migrations/00X_<name>.sql` file
2. `ALTER TABLE <name> OWNER TO vnstock;` at the end
3. `init_db()` in `auth.py` auto-runs all migrations on startup — verify this handles the new file

---

## 17. PRE-DELIVERY CHECKLIST

Before delivering any code, verify:

- [ ] All imports use exact function names from real codebase (not assumed)
- [ ] No `print()` anywhere that could hit stdout during MCP operation
- [ ] All log messages are in English only
- [ ] File paths use Windows backslash format in user-facing commands
- [ ] PowerShell commands use `& "full\path\to\python.exe"` syntax
- [ ] `vnstock_news` and `scipy` imports work correctly (Python 3.14 verified)
- [ ] `source=` parameter included in all vnstock API calls
- [ ] Tests use correct monkeypatch paths (module where name is USED, not defined)
- [ ] New SQL tables have corresponding migration file AND `ALTER TABLE ... OWNER TO vnstock`
- [ ] `auth.py`'s `init_db()` auto-runs new migration on startup
- [ ] DB name is `vnstock_mcp` (not `vnstock`) in all SQL and connection strings
- [ ] Config computed fields use multiplication, not @property
- [ ] `modules/alerter.py` uses `httpx` (not `requests`) for Telegram calls
- [ ] Telegram bot token and chat ID loaded from `.env` only (never hardcoded)
- [ ] Volume signals validated end-to-end: compute_volume_signals returns 5-enum label, volume_signals table populated, dashboard shows 18 columns
- [ ] Sprint 7 prompts (`aimts_dashboard_prompt_v2.md`, `aimts_orchestrator_v4.md`) call new MCP tools (`get_dashboard_bundle`, `rank_watchlist`, `select_news_for_dashboard`, `compute_trade_setup_metrics`) — they MUST NOT contain inline scoring formulas, conviction adjustment tables, conflict matrices, or news 2-pass logic. Single source of truth: `modules/scoring.py`, `conflicts.py`, `cleaning.py`, `news_filter.py`
- [ ] `special_interest` subset invariant preserved everywhere: any new code that reads watchlist via `get_symbols()` does NOT need explicit awareness; code that calls `add_special_interest` must require the symbol is already in `symbols`; `load_watchlist` never rewrites the file on soft-filter; `save_watchlist` rejects non-subset writes
- [ ] Sprint 5b.5 renderer preserved: `render_dashboard` output is byte-identical to `.dashboards/aimts_dashboard_20260420.html` for the static portions when fed the equivalent data dict. Guard test `test_template_built_from_known_good` in `tests/test_renderer.py` MUST pass; if it fails, `renderers/template.html` or the known-good source has drifted — rebuild via `python renderers/_build_template.py .dashboards/aimts_dashboard_20260420.html`.
- [ ] Sprint 5b.5 prompts (`aimts_dashboard_prompt_v3.md` Step 10, `aimts_orchestrator_v5.md` Section 7) call `render_dashboard(data, output_path)` — they MUST NOT include an inline `<!DOCTYPE html>...</html>` template, MUST NOT instruct Claude to manually escape `\"`/`\\`/`\u201c`/backticks, and MUST NOT emit a `` ```html ``` `` code block. Single source of truth: `renderers/template.html` and `renderers/render_html.py`.

---

## 18. COMMUNICATION PREFERENCES

- **Language:** Vietnamese by default. Switch to English if Tùng writes in English for that message.
- **Be direct:** Diagnosis/solution first, then explain why. No padding.
- **PowerShell:** Complete, copy-pasteable commands with full paths.
- **Errors:** When Tùng pastes error logs, identify root cause immediately.
- **File delivery:** Deliver complete files, not patches with `# ... rest of code`. Tùng prefers receiving the full final file.
- **Reports to CEO:** Written in formal Vietnamese, structured format covering: what was done, technical details, test counts, next steps.
- **Sprint completion:** Summary table of achievements, then explicit readiness statement for next sprint.

---

## 19. KNOWN PITFALLS REFERENCE

| Pitfall | Root Cause | Fix |
|---|---|---|
| JSON parse error in Claude Desktop | `print()` or stdout output in server.py | Redirect stdout to stderr, use logger |
| UnicodeEncodeError in logs | Vietnamese characters + CP1252 | English-only log messages |
| `ModuleNotFoundError` in pytest | Missing conftest.py | Ensure conftest.py at root with sys.path.insert |
| `NotSupportedError` from vnstock | Missing `source=` parameter | Always pass `source=` |
| BOM in claude_desktop_config.json | PowerShell Out-File | Use Notepad (UTF-8) or WriteAllText |
| `TypeError: run() got unexpected args` | Old FastMCP, passing host/port | Use `mcp.run()` with no arguments |
| Wrong monkeypatch target | Patching definition module, not usage module | Patch `server.function_name` not `modules.module.function_name` |
| `next_run_time` attribute error | APScheduler 4.x removed it | Use scheduler.get_jobs() instead |
| Tables not writable by app | Postgres created as superuser | `ALTER TABLE x OWNER TO vnstock` in migration |
| `pip install` hits wrong Python | Using bare pip | Always use full venv path |
| vnstock_news import fails | scipy < 1.16.0, Python 3.10 | **Resolved** — Python upgraded to 3.14 |
| Stale signals from on-the-fly compute | `analyze_symbol` caches signals before EOD → EOD skips recompute | `force=True` in EOD job, `persist=False` in on-the-fly |
| BatchCrawler fetches oldest articles | Sitemap returns URLs in XML doc order, `head(N)` takes first N | **Resolved** — replaced with `Crawler` + date-descending sort |
| `temp_articles.csv` blocks new URLs | BatchCrawler persists file and skips all existing URLs | **Resolved** — replaced with DB-based URL dedup via `_get_existing_urls()` |
| Date format DD/MM swapped to MM/DD | `dateutil.parser.parse("10/04/2026")` defaults to US format | Fixed with `dayfirst=True` parameter |
| Dashboard `\uXXXX` in HTML | Claude Desktop converts Vietnamese to Unicode escapes | Added mandatory rule: HTML must be plain UTF-8, `\uXXXX` only inside `<script>` |
| vnstock_data v3.0.1 empty-data crash | VCI Trading explorer calls `.columns.str.replace()` on empty DataFrame with integer RangeIndex → `AttributeError` (wrapped in `RetryError`) | Defensive catch in `fetcher.py::fetch_foreign_trade()` returns empty DataFrame |
| Local import monkeypatch fails | `from X import Y` inside function body resolves at call time → `@patch("usage_module.Y")` fails | Patch at source: `@patch("X.Y")` not `@patch("usage_module.Y")` |
| MCP server logs frozen after startup | `sys.stderr.reconfigure(encoding='utf-8')` without `write_through=True` switches stderr to buffered TextIOWrapper; 8KB buffer never refills from sparse `logger.info()` calls during MCP tool execution | Pass `line_buffering=True, write_through=True` to both `reconfigure()` calls in server.py + scheduler.py; add `RotatingFileHandler` -> `logs/mcp-server.log` as backup capture (mirror scheduler.py pattern) |
| `special_interest` contains symbol not in main watchlist | Hand-edit to `watchlist.json` left a stale entry, or previous main-watchlist removal didn't cascade (legacy file written before Sprint 7+) | `load_watchlist()` soft-filters + WARNs; `save_watchlist()` hard-raises ValueError on next write. Fix via MCP: call `remove_from_special_interest(symbol)` once to sync. Call `add_to_special_interest` only AFTER `add_to_watchlist` |
| Low-score trade setup rejected by `compute_trade_setup_metrics` when generating Special Interest section | Default `allow_low_score=False` preserves the main Trade Setups behavior (score<7 → valid=False) | Orchestrator Section 6.8 / dashboard Step 9.5 must pass `allow_low_score=True`. R:R and SHORT gates still enforced — genuine bad setups still fail |
| Stale Special Interest data surfaced when API/web updates | 24h TTL cache at `.cache/special_interest_<SYM>.json` holds the bundle — caller doesn't re-hit API or WebSearch until expiry | Manual refresh: delete the file or call `modules.si_cache.clear_cache("<SYM>")`. For emergency refresh of all symbols: `si_cache.clear_cache()`. Next dashboard run rebuilds from API + WebSearch |
| Dashboard signals table looks cluttered with "Trung tính" chips | renderTable emits `<span class="sig-muted">—</span>` for NEUTRAL / null labels (RSI, MACD, FF, Vol, Pred). Distinct from `N/A` chip (which still shows italic "N/A" for pred service offline). Row dimmed via `.row-all-neutral` class when every signal is neutral | Legend block below the table documents the `—` convention. If you extend the signals schema with new columns, either emit via `chipOrMuted()` helper or add an explicit fallback to the em dash |
