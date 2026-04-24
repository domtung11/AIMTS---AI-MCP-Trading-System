# AI MCP Trading System (AIMTS)

> Automated stock data pipeline for the Vietnamese market — built on MCP (Model Context Protocol), integrated with Vnstock Gold API, PostgreSQL, and Claude Desktop.

**Project:** AI MCP Trading System | **Owner:** ATG
**Developer:** Tùng (Do Manh Tung) | **CEO / Stakeholder:** Vũ Quang Thụy (ATG)
**Repository:** https://github.com/domtung11/vnstock-mcp (Private)
**Current version:** v0.8.5-dev (Sprint 5b.5 — Data-Layer Split) | **Status:** Active development

---

## Table of Contents

1. [Project Overview](#1-project-overview)
2. [System Architecture](#2-system-architecture)
3. [Sprint Roadmap](#3-sprint-roadmap)
4. [Tech Stack](#4-tech-stack)
5. [Project Structure](#5-project-structure)
6. [MCP Tools Reference](#6-mcp-tools-reference)
7. [Database Schema](#7-database-schema)
8. [Prerequisites](#8-prerequisites)
9. [Installation & Setup](#9-installation--setup)
   - [9.1 Deploying to Mac Mini M4](#91-deploying-to-mac-mini-m4)
   - [9.2 First-time data bootstrap](#92-first-time-data-bootstrap)
10. [Configuration Reference](#10-configuration-reference)
11. [Running the System](#11-running-the-system)
12. [Daily Workflow](#12-daily-workflow)
13. [Testing](#13-testing)
14. [Security Notes](#14-security-notes)
15. [Known Constraints](#15-known-constraints)
16. [Branch Strategy & Git Workflow](#16-branch-strategy--git-workflow)

---

## 1. Project Overview

AIMTS automates the full daily research cycle for Vietnamese stock market analysis:

1. **At `SCHEDULER_EOD_TIME` (default 15:00, deployment 15:15) every trading day** — `scheduler.py` automatically detects and backfills any missing data from the last 7 days (gap-fill), then fetches today's EOD price data for all 32 watchlist symbols, computes RSI and MACD signals (with `force=True`), fetches foreign flow data, computes volume confirmation signals, and stores everything in PostgreSQL. Holidays and weekends are skipped automatically.
2. **EOD + 2 min** — the scheduler crawls financial news from cafef, vietstock, and vneconomy, matching articles to watchlist symbols.
3. **EOD + 5 min** — the scheduler runs TimesFM AI predictions for all watchlist symbols (5-day forecast with confidence intervals).
4. **After all jobs complete** — the analyst opens Claude Desktop, runs a prompt, and Claude synthesizes price data, signals, foreign flow, volume, news, and predictions from the database into a structured report.
5. **One command** — the analyst reviews and instructs Claude to push the report to a Telegram group via `send_telegram` MCP tool.

**Result:** ~10 minutes of human intervention per day. Everything else is automated.

---

## 2. System Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                    AUTOMATED (scheduler.py)                     │
│                                                                 │
│   Job 1: 09:00 ICT Mon–Fri  → clear analyst RAM cache          │
│   Job 2: 14:55 ICT Mon–Fri  → warm-up DB connection            │
│   Job 3: 15:00 ICT Mon–Fri  → EOD fetch + compute signals      │
│   Job 4: 15:02 ICT Mon–Fri  → news crawl (Sprint 4a)           │
│   Job 5: 15:05 ICT Mon–Fri  → TimesFM predictions (Sprint 5a) │
│   Job 6: every 30 min       → DB keepalive ping (SELECT 1)     │
│   Job 7: every 15 min       → TimesFM keepalive (probe+spawn)  │
│                                                                 │
│   ┌──────────────┐   ┌──────────────┐   ┌──────────────────┐   │
│   │  Vnstock API │   │ analyst.py   │   │  news crawler    │   │
│   │  EOD prices  │──▶│ RSI + MACD   │   │  vnstock_news    │   │
│   │  (Sprint 1)  │   │  (Sprint 3)  │   │  (Sprint 4a)     │   │
│   └──────────────┘   └──────────────┘   └──────────────────┘   │
│          │                   │                    │             │
│          └───────────────────┴────────────────────┘             │
│                              │                                  │
│   ┌──────────────────┐      │                                  │
│   │ TimesFM service  │      │                                  │
│   │ localhost:8100   │──────┤                                  │
│   │ (Sprint 5a)      │      │                                  │
│   └──────────────────┘      │                                  │
│                              ▼                                  │
│                    ┌──────────────────┐                         │
│                    │   PostgreSQL     │                         │
│                    │ price · signals  │                         │
│                    │ news · predict   │                         │
│                    │ foreign_flow     │                         │
│                    │ volume_signals   │                         │
│                    │ logs             │                         │
│                    └──────────────────┘                         │
└─────────────────────────────────────────────────────────────────┘
                              │
              ┌───────────────┘  (after 15:05)
              ▼
┌─────────────────────────────────────────────────────────────────┐
│                 USER + CLAUDE DESKTOP                           │
│                                                                 │
│   Analyst ──▶ Claude Desktop ──▶ Reads from PostgreSQL          │
│                    │                                            │
│                    ▼                                            │
│             Synthesized report (prices + signals + news)        │
│                    │                                            │
│             Analyst reviews ──▶ send_telegram tool              │
│                                        │                        │
│                                        ▼                        │
│                                  Telegram group                 │
└─────────────────────────────────────────────────────────────────┘
```

**Transport:** Claude Desktop connects to `server.py` via **MCP STDIO transport** — no network port required.

**Three independent processes:**
- `server.py` — launched automatically by Claude Desktop on startup
- `scheduler.py` — must be started separately in a dedicated terminal; shares only PostgreSQL and `watchlist.json` with `server.py`, never shares RAM
- `timesfm-service/` — optional TimesFM prediction microservice at `localhost:8100`; started via `start_with_timesfm.py` or independently

---

## 3. Sprint Roadmap

| Sprint | Theme | Goal | Status |
|--------|-------|------|--------|
| S1 | Prove it works | MCP server + 7 tools + PostgreSQL storage | ✅ Complete — v0.1.0 |
| S2 | Automate it | APScheduler EOD job at 15:00 ICT + watchlist CRUD + holiday awareness | ✅ Complete — v0.2.0 |
| S3 | Make it smart | RSI + MACD signals, OHLCV cache layer, configurable TTL/schedule | ✅ Complete — v0.3.1 |
| — | Dashboard | Artifact Dashboard system prompt + CLAUDE.md + expanded watchlist | ✅ Complete |
| S4a | Make it aware (News) | News crawling (vnstock_news) + storage + 3 MCP tools + scheduler job | ✅ Complete |
| S4b | Make it aware (Telegram) | Telegram bot integration + send_telegram tool | ✅ Complete |
| S5a | Make it predict | TimesFM AI price prediction — 5-day forecast + direction/confidence | ✅ Complete |
| S5b | Make it solid | Docker deployment, CI-enforced test coverage >80% | 📋 Planned |
| S6a | Track foreign flow | Foreign flow module + gap-fill + symbol onboarding + 2 MCP tools | ✅ Complete |
| S6b | Volume confirmation | Volume confirmation module + 2 MCP tools + scoring rebalance + 4-way alignment | ✅ Complete |
| S7 | Calculation offload | Move dashboard math (scoring, conflicts, news 2-pass, R:R, conviction, validation) into Python modules + 5 new MCP tools | ✅ Complete |
| S5b.5 | Data-layer split | `renderers/` package + `render_dashboard` + `si_cache` + prompts v3/v5 (saves ~23K output tokens per dashboard run) | ✅ Complete |
| S6c | Make it complete | Intraday data, FX rates, macro indicators | 📋 Planned |

---

## 4. Tech Stack

| Component | Technology | Version / Notes |
|-----------|-----------|-----------------|
| AI orchestration | Claude Desktop (MCP client) | Latest |
| MCP framework | FastMCP | Latest |
| Stock data (free) | vnstock | v3.5.0 |
| Stock data (Gold) | vnstock_data | v3.0.0 — Bronze+ tier, mandatory `source=` param |
| Pipeline (Gold) | vnstock_pipeline | v2.0.1 — Gold tier only |
| News (Gold) | vnstock_news | v2.2.0 — Silver+ tier |
| Database | PostgreSQL | v18 |
| Scheduler | APScheduler | 3.x |
| Language | Python | 3.14.4 (upgraded from 3.10.6) |
| Config management | pydantic-settings | Latest |
| Testing | pytest + pytest-cov | Latest |

---

## 5. Project Structure

```
vnstock-mcp/
│
├── server.py                  # FastMCP server — 36 MCP tools, STDIO transport
│                              # Hosts OHLCV RAM cache (TTL: OHLCV_CACHE_TTL_MINUTES)
│
├── scheduler.py               # Standalone APScheduler process — 7 scheduled jobs:
│                              #   cache_clear (09:00 ICT), warmup (14:55),
│                              #   eod_fetch (15:00), news_crawl (15:02),
│                              #   prediction (15:05), db_keepalive (every 30 min),
│                              #   timesfm_keepalive (every TIMESFM_KEEPALIVE_INTERVAL_MINUTES, all week)
│                              # Warmup + prediction + keepalive jobs call ensure_timesfm_running()
│                              # from modules/timesfm_launcher.py as TimesFM pre-flight.
│
├── config.py                  # pydantic-settings — all config loaded from .env
│                              # Only property: postgres_dsn (computed connection string)
│
├── conftest.py                # pytest path fix for Windows (sys.path insert)
│
├── watchlist.json             # 32 tracked symbols (see Section 11 for full list)
│
├── holidays.json              # Vietnam public holiday calendar (2025–2026)
│                              # ⚠️ Lunar holidays require manual annual update
│
├── requirements.txt           # All public package dependencies
├── cloudflared.yml            # Cloudflare tunnel config
├── start_with_timesfm.py      # Launcher script: starts TimesFM service + MCP server together
├── .env.template              # Environment variable template — copy to .env and fill in
├── .env                       # ⚠️ NOT committed — contains real secrets
│
├── prompts/
│   ├── aimts_dashboard_prompt_v3.md  # ACTIVE — Sprint 5b.5, calls render_dashboard MCP tool (no inline HTML)
│   ├── aimts_orchestrator_v5.md      # ACTIVE — Sprint 5b.5, section 7 calls render_dashboard, no HTML echo
│   ├── aimts_dashboard_prompt_v2.md  # Fallback — v2 emits inline HTML code block (pre-Sprint 5b.5)
│   ├── aimts_orchestrator_v4.md      # Fallback — v4 emits inline HTML + code-block echo
│   ├── manual_prompts.md             # Manual prompt templates for daily analysis
│   └── archive/                      # Older prompt versions for reference
│       ├── dashboard_prompt.md
│       ├── dashboard_generation_with_subAgent_verification_prompt.md
│       └── aimts_orchestrator_v3.md
│
├── renderers/                        # Sprint 5b.5 — dashboard template + pure-Python renderer
│   ├── __init__.py
│   ├── template.html                 # Fixed HTML template (878 lines) with 10 /*<<KEY>>*/ placeholders
│   ├── render_html.py                # load_template / validate_data / inject_data / render
│   ├── SCHEMA.md                     # Per-field reference for the 10 required data keys
│   └── _build_template.py            # Utility to rebuild template.html from a known-good dashboard
│
├── docs/
│   ├── aimts_overview_for_non-technical-audience.md  # Business overview for CEO/stakeholders
│   └── visuals/                                       # Workflow diagrams and style guides
│
├── timesfm-service/           # TimesFM prediction microservice (Sprint 5a)
│   ├── main.py                # FastAPI app at localhost:8100
│   ├── config.py              # Service config (model, device, thresholds)
│   ├── model.py               # TimesFM wrapper (singleton, GPU/CPU)
│   │                          #   + holiday-aware forecast dates (reads ../holidays.json)
│   └── requirements.txt       # ML dependencies (timesfm, torch, etc.)
│
├── migrations/
│   ├── 001_init.sql           # price_history + fetch_log tables
│   ├── 002_scheduler.sql      # scheduler_run table
│   ├── 003_signals.sql        # signals table (RSI + MACD)
│   ├── 004_news.sql           # news_articles table (Sprint 4a)
│   ├── 005_predictions.sql    # predictions table (Sprint 5a — TimesFM forecasts)
│   ├── 006_foreign_flow.sql   # foreign_flow table (Sprint 6a)
│   └── 007_volume_signals.sql # volume_signals table (Sprint 6b)
│
├── modules/
│   ├── auth.py                # register_vnstock() + get_db_connection() + init_db()
│   │                          # + ping_db() (SELECT 1 keepalive)
│   │                          # + TCP keepalive params in psycopg2.connect()
│   │                          #   (keepalives=1, idle=60s, interval=10s, count=5)
│   │
│   ├── fetcher.py             # Vnstock API wrappers (price, company, financials, board)
│   │
│   ├── storage.py             # PostgreSQL upsert + read queries
│   │                          # + fetch_ohlcv(symbol, days) — used by get_ohlcv tool
│   │                          # + get_existing_price_dates() for gap detection
│   │
│   ├── watchlist.py           # CRUD operations for watchlist.json
│   ├── holiday.py             # is_trading_day(), get_trading_days(), get_upcoming_holidays()
│   │
│   ├── eod_job.py             # run_eod_job() — single source of truth for EOD logic
│   │                          # Gap-fill: _detect_gaps() + _fill_gaps() (GAP_LOOKBACK_DAYS=7, 90-day cap)
│   │                          # Retry logic: up to 3 attempts per symbol,
│   │                          # backoff: 5s → 10s → 20s
│   │
│   ├── onboarding.py          # Symbol onboarding shared entry point (post-Sprint 5b.5)
│   │                          # onboard_symbol(symbol, source, force, include_predictions)
│   │                          # Fetches 1100d price + 100d FF + 100d volume + RSI/MACD
│   │                          # Used by server._onboard_symbol (add_to_watchlist flow)
│   │                          # AND by scripts/bootstrap.py (fresh-deployment CLI)
│   │                          # Skips price fetch if rows>=500 unless force=True
│   │
│   ├── analyst.py             # RSI + MACD computation and DB storage
│   │                          # compute_signals(force=, persist=) params:
│   │                          #   force=True → skip DB cache, always recompute (used by EOD job)
│   │                          #   persist=False → skip DB upsert (used by analyze_symbol on-the-fly)
│   │                          # 2-layer RAM cache for price data (TTL: PRICE_CACHE_TTL_MINUTES)
│   │
│   ├── news.py                # News crawling via vnstock_news Crawler class (Sprint 4a)
│   │                          # Crawls cafef, vietstock, vneconomy
│   │                          # Symbol matching via SYMBOL_ALIASES + regex
│   │                          # Retention policy: deletes articles > NEWS_RETENTION_DAYS old
│   │
│   ├── alerter.py             # Telegram Bot API integration (Sprint 4b)
│   │                          # send_message() + send_telegram_alert()
│   │                          # Auto-truncates to 4096 chars, HTML parse mode
│   │
│   ├── predictor.py           # TimesFM microservice HTTP client (Sprint 5a)
│   │                          # predict_symbol(), predict_batch(), _store_predictions()
│   │                          # Graceful degradation if service is down
│   │
│   ├── timesfm_launcher.py    # Shared TimesFM subprocess launcher (post-Sprint 5b.5)
│   │                          # is_timesfm_running(), start_timesfm(),
│   │                          # ensure_timesfm_running() — used by both
│   │                          # start_with_timesfm.py and scheduler.py for pre-flight
│   │
│   ├── foreign_flow.py        # Foreign Flow (Khoi Ngoai) module (Sprint 6a)
│   │                          # fetch_and_store(), compute_flow_signals(), get_latest_flow()
│   │                          # fetch_flow_batch() for EOD job, enhanced metrics:
│   │                          #   room_pct, foreign_pct, relative_mag
│   │
│   ├── volume_confirm.py      # Volume Confirmation module (Sprint 6b, ~575 lines)
│   │                          # compute_volume_signals(symbol, target_date, force, persist)
│   │                          # get_latest_volume(), compute_volume_batch() for EOD job
│   │                          # Reads OHLCV directly from price_history (no API fetch)
│   │                          # 5-enum: STRONG_BULLISH/BULLISH/NEUTRAL/BEARISH/STRONG_BEARISH
│   │
│   ├── scoring.py             # Sprint 7 — composite score 0-100 (RSI 25 + MACD 15 + Pred 20 + FF 15 + Vol 10 + Alignment 15)
│   │                          # compute_score(), compute_alignment(), compute_rr(),
│   │                          # apply_conviction_adjustments(), passes_short_gate(), position_pct_for()
│   │
│   ├── conflicts.py           # Sprint 7 — 13 per-symbol CHECK 5 rules + cross-agent rule 14
│   │                          # detect_conflicts(), detect_cross_agent_disagreements()
│   │
│   ├── validation.py          # Sprint 7 — per-rule validators (no fixes, returns issue list)
│   │
│   ├── cleaning.py            # Sprint 7 — applies CHECK 2+3 fixes (clamp/null/truncate/recompute)
│   │                          # clean_symbol_data(), consensus_date(), summarize_status()
│   │
│   ├── orchestration.py       # Sprint 7 — Section 1.3 batch allocation + CHECK 1 merge
│   │                          # allocate_batches(), merge_agent_outputs()
│   │
│   ├── news_filter.py         # Sprint 7 — v2 Step 5 mechanical filters (recency 48h→72h→7d, source diversity ≤4)
│   │
│   └── si_cache.py            # Sprint 5b.5 — 24h TTL file cache for Special Interest deep-dive bundles
│                              # read_cache(), write_cache(), clear_cache()
│                              # Path: .cache/special_interest_<SYMBOL>.json
│
├── scripts/
│   └── bootstrap.py           # One-shot data bootstrap CLI for fresh machines (post-Sprint 5b.5)
│                              # Idempotent; flags: --force / --symbols / --skip-predictions
│                              # / --skip-news / --threshold / --dry-run
│                              # See Section 9.2 for full usage
│
└── tests/
    ├── test_sprint1.py        # Core MCP tools (Sprint 1)
    ├── test_sprint2.py        # Scheduler + watchlist + holiday logic
    ├── test_sprint2_v2.py     # EOD job integration
    ├── test_sprint3.py        # RSI/MACD signals computation
    ├── test_sprint3_cache.py  # OHLCV + analyst cache behaviour
    ├── test_retry_warmup.py   # Retry backoff + warmup job logic
    ├── test_config.py         # Config loading and format validation
    ├── test_sprint4_news.py   # News Crawler + MCP tools + retention + URL dedup (Sprint 4a, 42 tests)
    ├── test_signal_fix.py     # force/persist params in compute_signals() (bug fix coverage)
    ├── test_sprint4_telegram.py # Telegram alerter, config validation, message truncation (28 tests)
    ├── test_sprint5_prediction.py # TimesFM predictor, MCP tools, config, DB storage (32 tests)
    ├── test_timesfm_launcher.py # Shared TimesFM launcher: health check, subprocess, ensure_running, scheduler wire-up + TestTimesfmKeepalive (23 tests)
    ├── test_foreign_flow.py   # Foreign flow signals, enhanced metrics, MCP tools, EOD (61 tests)
    ├── test_gap_fill.py       # Gap detection, fill, symbol onboarding (24 tests)
    ├── test_volume_confirm.py # Volume signal labels, streak, ratios, cache, batch + EOD, MCP tools, config (55 tests)
    ├── test_scoring.py        # Sprint 7 — composite score, R:R, alignment, conviction, SHORT gate, v4 worked examples (51 tests, parametrized)
    ├── test_conflicts.py      # Sprint 7 — 13 per-symbol + cross-agent + multi-rule fixtures (23 tests, parametrized)
    ├── test_validation_cleaning.py # Sprint 7 — enum/numeric validators + clean + consensus + batch alloc + merge (44 tests)
    ├── test_news_filter.py    # Sprint 7 — recency expansion + source cap + format + matched_symbol (26 tests)
    ├── test_setup_metrics_allow_low.py # Sprint 7 — allow_low_score=True for Special Interest deep-dive (8 tests)
    ├── test_watchlist.py      # special_interest subset invariant + cascade drop on remove (15 tests)
    ├── test_si_cache.py       # Sprint 5b.5 — 24h TTL file cache read/write/clear (11 tests)
    ├── test_renderer.py       # Sprint 5b.5 — template injection + validation + byte-identity + MCP integration (37 tests)
    └── test_bootstrap.py      # post-Sprint 5b.5 — scripts/bootstrap.py CLI: argparse, dry-run, onboarding loop, skip gate (15 tests)
```

**Key design principle:** `eod_job.py` is the single source of truth for EOD fetch logic. Both `scheduler.py` (automated 15:00 job) and the `trigger_eod_fetch` MCP tool (manual trigger) call `run_eod_job()` — no duplicated logic. Similarly, `news.py`'s `run_news_crawl()` is the single source of truth for news crawling.

**RAM cache architecture (3 layers):**
- `server.py` — OHLCV cache keyed by `{SYMBOL}_{days}`, TTL = `OHLCV_CACHE_TTL_MINUTES`
- `analyst.py` — price history cache per symbol, TTL = `PRICE_CACHE_TTL_MINUTES`
- PostgreSQL `signals` table — persistent DB-level stale check

`clear_ohlcv_cache` and `clear_analyst_cache` tools clear RAM only — PostgreSQL is never affected.

---

## 6. MCP Tools Reference

All 36 tools are accessible from Claude Desktop after server setup.

### Sprint 1 — Core Data Tools (7 tools)

| Tool | Description |
|------|-------------|
| `fetch_price_history(symbol, start, end, source)` | Fetch OHLCV price history for a symbol and save to PostgreSQL |
| `fetch_company_info(symbol, source)` | Company overview — name, exchange, sector, industry |
| `fetch_financial_report(symbol, report, period, source)` | Financial reports: `income` \| `balance` \| `cashflow`; period: `year` \| `quarter` |
| `fetch_price_board(symbols, source)` | Real-time price board for a list of symbols |
| `get_latest_fetch(symbol)` | Check when a symbol was last fetched (from `fetch_log`) |
| `get_cache_status(symbol)` | Check existing price_history data freshness for a symbol |
| `query_db(sql)` | Read-only SELECT query against PostgreSQL (SELECT only, max 1000 rows) |

### Sprint 2 — Automation Tools (6 tools)

| Tool | Description |
|------|-------------|
| `add_to_watchlist(symbol)` | Add a symbol to `watchlist.json`. Auto-onboards new symbols: fetches ~1100d price + 100d foreign flow + ~100d volume signals + initial signals |
| `remove_from_watchlist(symbol)` | Remove a symbol from `watchlist.json`. Cascades: also drops from `special_interest` if flagged (response includes `cascaded_from_special_interest: true`) |
| `add_to_special_interest(symbol)` | Flag an existing watchlist symbol for the deep-dive dashboard section. Symbol must already be in main `symbols` (subset invariant). Soft cap at 5 entries with warning log |
| `remove_from_special_interest(symbol)` | Unflag a symbol from the deep-dive section. Does NOT remove from main watchlist |
| `trigger_eod_fetch(force)` | Manually trigger EOD fetch + signal computation for all watchlist symbols. `force=True` overrides trading calendar check |
| `get_scheduler_status(limit)` | Returns watchlist (including `special_interest` subset), last N scheduler runs, and upcoming public holidays (next 30 days) |

### Sprint 3 — Analysis & Cache Tools (5 tools)

| Tool | Description |
|------|-------------|
| `get_ohlcv(symbol, days)` | OHLCV price data for last N days, served from RAM cache (TTL 1h) or DB |
| `get_signals(symbol, days)` | RSI + MACD signals from the `signals` table for last N days |
| `analyze_symbol(symbol)` | Full snapshot: latest price + RSI + MACD + predictions + foreign flow + volume. Computes on-the-fly with `persist=False` if no signals in DB (no DB pollution) |
| `clear_ohlcv_cache(symbol)` | Clear OHLCV RAM cache — optionally per-symbol, or all entries if symbol is empty |
| `clear_analyst_cache()` | Clear analyst price RAM cache — forces fresh DB read on next `analyze_symbol` call |

### Sprint 4a — News Tools (3 tools)

| Tool | Description |
|------|-------------|
| `trigger_news_crawl()` | Manually trigger news crawler (crawls cafef, vietstock, vneconomy) |
| `get_news(symbol, days)` | Get news articles for a symbol from last N days (default: 7 days) |
| `search_news(keywords, limit)` | Search news by keyword in title/summary (default: limit=10) |

### Sprint 4b — Telegram Alerts (1 tool)

| Tool | Description |
|------|-------------|
| `send_telegram(message)` | Send a text message to the configured Telegram group. Supports HTML formatting (`<b>`, `<i>`, `<code>`). Auto-truncates to 4096 characters. Requires `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `.env`. |

### Sprint 5a — Prediction Tools (2 tools)

| Tool | Description |
|------|-------------|
| `predict_symbol(symbol, horizon)` | Generate 5-day price forecast using TimesFM AI model. Returns predicted closes, P10/P50/P90 quantiles, direction (BULLISH/BEARISH/NEUTRAL), and confidence score. Requires TimesFM microservice running. |
| `get_predictions(symbol, days)` | Read stored predictions from the `predictions` table (no microservice call). Shows forecast trajectories, confidence intervals, and direction for recent days. |

### Sprint 6a — Foreign Flow Tools (2 tools)

| Tool | Description |
|------|-------------|
| `get_foreign_flow(symbol, days)` | Get foreign flow data (buy/sell volumes, net flow, signal labels, streak days, enhanced metrics) for last N days (default: 30). |
| `fetch_foreign_flow_history(symbol, start, end, source)` | Fetch and store historical foreign flow data from vnstock API + compute signals. Use for initial backfill or manual data refresh. |

### Sprint 6b — Volume Confirmation Tools (2 tools)

| Tool | Description |
|------|-------------|
| `get_volume_signals(symbol, days)` | Get volume confirmation signals for last N days (default: 30). Returns volume, close, price_change_pct, avg_volume_20d/10d, volume_ratio_20d/10d, 5-enum signal label, and streak_days. |
| `compute_volume_history(symbol, days)` | Backfill volume signals for last N trading days (default: 100). No API fetch — reads OHLCV directly from `price_history`. Used by symbol onboarding. |

### Sprint 7 — Calculation Offload Tools (5 tools)

Move dashboard math out of Claude prompts into local Python. Saves tokens; keeps Claude focused on narrative + judgment. See `prompts/aimts_dashboard_prompt_v2.md` and `prompts/aimts_orchestrator_v4.md` for usage.

| Tool | Description |
|------|-------------|
| `get_dashboard_bundle(symbol)` | Per-symbol bundle: raw + derived score 0-100 + score_breakdown + alignment_detail + conflicts (13 rules) + validation_status + short_gate_tech_pass. Calls internal helpers directly (no JSON round-trip via `analyze_symbol`). |
| `rank_watchlist(symbols, top_k)` | Score full watchlist (calls bundle for each), sort by score desc, return top_k. Surfaces cross-agent disagreement conflicts (rule 14). |
| `select_news_for_dashboard(limit)` | Apply v2 Step 5 mechanical filters: Pass 1 recency (48h→72h→7d), Pass 2 source diversity (max 4/source), format `published_at` as DD/MM/YYYY HH:MM, attach `matched_symbol`. |
| `compute_trade_setup_metrics(symbol, direction, entry, sl, tp1, tp2, base_conviction, allow_low_score=False, ...)` | Validate trade setup levels + R:R + conviction adjustments (Pred/FF/Vol ±1) + position bracket (10→5%, 8-9→3%, 7→2%) + SHORT gate. Claude picks levels; tool runs the math. `allow_low_score=True` (Special Interest deep-dive) keeps setups with adjusted_score<7 as valid informational cards (position_pct=0, R:R + SHORT gates still enforced). |
| `compute_score_only(signal_data)` | Score a hypothetical signal dict (no DB lookup). Backward-compat / what-if analysis. |

### Sprint 5b.5 — Dashboard Rendering + Special Interest Cache (3 tools)

Data-layer split. Claude assembles only the 10 dashboard data constants (~5KB); the server injects them into `renderers/template.html` and writes both the HTML file and a companion JSON archive. Saves ~23K output tokens per dashboard run vs v2/v4 (which emitted ~88KB inline HTML). The 2 `*_special_interest_cache` tools power the 24h deep-dive cache used by prompts v3/v5.

| Tool | Description |
|------|-------------|
| `render_dashboard(data, output_path="")` | Render the AIMTS dashboard HTML from a data dict. Required keys: `SYMBOLS_DATA`, `OHLCV_DATA`, `SCHEDULER_STATUS`, `NEWS_DATA`, `NEWS_SENTIMENT`, `TECHNICAL_SUMMARY`, `COMBINED_INSIGHTS`, `TRADE_SETUPS`, `SPECIAL_INTEREST_DATA`, `DASHBOARD_DATE`. Server handles ALL escaping (`json.dumps(ensure_ascii=False)` + `</` → `<\/`). Writes HTML + companion JSON archive at `.dashboards/json/<stem>.json`. Collision suffix `_v2`…`_v99`. Returns `{status, html_path, json_archive_path, bytes_written, errors, warnings}`. |
| `get_special_interest_cache(symbol, max_age_hours=24)` | Read 24h-TTL file cache (`.cache/special_interest_<SYM>.json`) for deep-dive bundle. Cache hit → orchestrator skips API + WebSearch for this symbol. Returns `{hit, bundle?}`. |
| `save_special_interest_cache(symbol, bundle_json)` | Persist assembled deep-dive bundle `{fundamental, related_news}` to the 24h cache after API + WebSearch fallback completes. |

---

## 7. Database Schema

### `price_history`
Stores daily OHLCV data for all tracked symbols.

| Column | Type | Notes |
|--------|------|-------|
| `symbol` | TEXT | Stock ticker |
| `time` | TIMESTAMPTZ | Trading date (part of composite PK) |
| `open` / `high` / `low` / `close` | DOUBLE PRECISION | Price in VND |
| `volume` | BIGINT | |
| `source` | TEXT | Data provider: `VCI`, `KBS`, `VND`… |
| `created_at` | TIMESTAMPTZ | Row insertion timestamp |

Primary key: `(symbol, time)`

### `signals` *(Sprint 3)*
Stores computed RSI and MACD values with signal labels.

| Column | Type | Notes |
|--------|------|-------|
| `symbol` | VARCHAR(10) | |
| `signal_date` | DATE | |
| `indicator` | VARCHAR(20) | `RSI` or `MACD` |
| `value` | NUMERIC(20,6) | Computed indicator value |
| `signal_label` | VARCHAR(20) | `OVERBOUGHT`, `OVERSOLD`, `NEUTRAL`, `BULLISH_CROSS`, `BEARISH_CROSS` |
| `computed_at` | TIMESTAMPTZ | |

Unique constraint: `(symbol, signal_date, indicator)`

### `news_articles` *(Sprint 4a)*
Stores crawled news articles matched to watchlist symbols.

| Column | Type | Notes |
|--------|------|-------|
| `symbol` | VARCHAR(10) | Matched stock ticker (nullable — general market news) |
| `title` | TEXT | Article headline |
| `source_site` | VARCHAR(50) | `cafef`, `vietstock`, `vneconomy` |
| `url` | TEXT | Article URL (unique constraint) |
| `published_at` | TIMESTAMPTZ | Original publication time |
| `fetched_at` | TIMESTAMPTZ | When the crawler retrieved it |
| `summary` | TEXT | Article summary/excerpt |
| `content` | TEXT | Full article body |
| `category` | VARCHAR(100) | Article category |
| `author` | VARCHAR(200) | Article author |

Unique constraint: `(url)`

### `predictions` *(Sprint 5a)*
Stores TimesFM AI price forecasts.

| Column | Type | Notes |
|--------|------|-------|
| `symbol` | VARCHAR(10) | Stock ticker |
| `prediction_date` | DATE | Date the prediction was made |
| `target_date` | DATE | Forecasted date |
| `horizon_day` | INTEGER | Day offset (1–5) |
| `predicted_close` | NUMERIC | Predicted closing price |
| `quantile_10` / `quantile_50` / `quantile_90` | NUMERIC | Confidence interval bounds |
| `direction` | VARCHAR(20) | `BULLISH`, `BEARISH`, `NEUTRAL` |
| `confidence` | NUMERIC | Confidence score (0–100) |
| `model_version` | VARCHAR(50) | TimesFM model version |
| `computed_at` | TIMESTAMPTZ | When the prediction was generated |

### `foreign_flow` *(Sprint 6a)*
Stores foreign investor (khoi ngoai) buy/sell data with derived signals.

| Column | Type | Notes |
|--------|------|-------|
| `symbol` | VARCHAR(10) | Stock ticker |
| `flow_date` | DATE | Trading date |
| `buy_volume` / `sell_volume` | BIGINT | Foreign buy/sell volumes |
| `buy_value` / `sell_value` | NUMERIC | Foreign buy/sell values (VND) |
| `net_volume` / `net_value` | BIGINT / NUMERIC | Net = buy - sell |
| `room_remaining` / `room_total` | BIGINT | Foreign ownership room |
| `room_pct` | NUMERIC | Room remaining / total (%) |
| `foreign_pct` | NUMERIC | Foreign volume / total volume (%) |
| `relative_mag` | NUMERIC | Today's net vs 20-day average |
| `signal_label` | VARCHAR(20) | `STRONG_INFLOW`, `INFLOW`, `NEUTRAL`, `OUTFLOW`, `STRONG_OUTFLOW` |
| `streak_days` | INTEGER | Consecutive days of same direction |
| `computed_at` | TIMESTAMPTZ | |

Unique constraint: `(symbol, flow_date)`

### `volume_signals` *(Sprint 6b)*
Stores daily volume confirmation signals derived from `price_history`. No separate API fetch required.

| Column | Type | Notes |
|--------|------|-------|
| `symbol` | VARCHAR(10) | Stock ticker |
| `signal_date` | DATE | Trading date |
| `volume` | BIGINT | Today's volume (copied from price_history) |
| `close` | NUMERIC | Today's closing price |
| `price_change_pct` | NUMERIC | Day-over-day close % change |
| `avg_volume_20d` / `avg_volume_10d` | NUMERIC | Rolling averages from price_history |
| `volume_ratio_20d` / `volume_ratio_10d` | NUMERIC | volume / avg (20d drives signal, 10d display-only) |
| `signal_label` | VARCHAR(20) | `STRONG_BULLISH`, `BULLISH`, `NEUTRAL`, `BEARISH`, `STRONG_BEARISH` |
| `streak_days` | INTEGER | Consecutive days of same label |
| `computed_at` | TIMESTAMPTZ | |

Unique constraint: `(symbol, signal_date)`

### `fetch_log`
Every fetch attempt logged here — symbol, data type, status (`success`/`error`), row count, error message, duration_ms.

### `scheduler_run`
Every scheduler execution recorded — timestamp (ICT), triggered_by (`scheduler`/`manual`), symbols total/success/failed, duration_ms, status (`success`/`partial`/`failed`/`skipped`).

---

## 8. Prerequisites

Before setup, ensure you have:

- **Python 3.14** (or 3.11+) installed and on PATH
- **PostgreSQL v18** installed and running locally
- **Claude Desktop** installed — [download here](https://claude.ai/download)
- **Vnstock Gold API key** — provided by project stakeholder (Vũ Quang Thụy)
- **Git** installed

> ⚠️ **Windows only:** All commands in this guide use PowerShell with full absolute paths. Do not use bash, Command Prompt, or bare `python`/`pip` — these may resolve to the wrong Python installation.

---

## 9. Installation & Setup

### Step 1 — Clone the repository

```powershell
git clone https://github.com/domtung11/vnstock-mcp.git
cd vnstock-mcp
```

> 🍎 **Deploying to a Mac Mini M4?** Follow [Section 9.1](#91-deploying-to-mac-mini-m4) below for Apple Silicon–specific steps. The general structure matches, but paths and commands differ (`bash` instead of `powershell`, Homebrew for system deps, `caffeinate` for the scheduler, etc.).

### Step 2 — Create Python virtual environment (project-local)

Create the venv **inside the project folder** at `.venv/`:

```powershell
# Windows PowerShell (run from project root)
python -m venv .venv
```

> ✅ `.venv/` is already listed in `.gitignore` — it will not be committed.
> 💡 Placing the venv inside the project (rather than at user root) keeps each AIMTS clone self-contained and makes moving between machines easier. Existing deployments with venv at user root can keep working as-is; this guide describes the canonical pattern for new deployments.

Bootstrap pip (some bundled Python installers omit pip by default):

```powershell
.\.venv\Scripts\python.exe -m ensurepip --upgrade
```

### Step 3 — Install public dependencies

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### Step 4 — Install Vnstock Gold packages

The Gold packages are not on public PyPI. Install via the `vnstock_installer` GUI:

```powershell
.\.venv\Scripts\python.exe -m pip install --extra-index-url https://vnstocks.com/api/simple vnstock_installer
.\.venv\Scripts\python.exe -m vnstock_installer
```

Follow the GUI prompts. When complete, verify the Gold packages are installed:

```powershell
.\.venv\Scripts\python.exe -m pip show vnstock_data
```

### Step 5 — Configure environment variables

```powershell
Copy-Item .env.template .env
notepad .env
```

Fill in all values in `.env` — see [Section 10](#10-configuration-reference) for the full reference.

> ⚠️ Save `.env` as **UTF-8 without BOM** in Notepad. Never commit this file. It is listed in `.gitignore`.

### Step 6 — Set up PostgreSQL

Connect as a PostgreSQL superuser and create the database and application user:

```sql
CREATE DATABASE vnstock_mcp;
CREATE USER vnstock WITH PASSWORD 'your_db_password_here';
GRANT ALL PRIVILEGES ON DATABASE vnstock_mcp TO vnstock;
```

Run all migrations in order:

```powershell
psql -U postgres -d vnstock_mcp -f migrations/001_init.sql
psql -U postgres -d vnstock_mcp -f migrations/002_scheduler.sql
psql -U postgres -d vnstock_mcp -f migrations/003_signals.sql
psql -U postgres -d vnstock_mcp -f migrations/004_news.sql
psql -U postgres -d vnstock_mcp -f migrations/005_predictions.sql
psql -U postgres -d vnstock_mcp -f migrations/006_foreign_flow.sql
psql -U postgres -d vnstock_mcp -f migrations/007_volume_signals.sql
```

Grant table ownership to the `vnstock` user:

```sql
ALTER TABLE price_history OWNER TO vnstock;
ALTER TABLE fetch_log OWNER TO vnstock;
ALTER TABLE scheduler_run OWNER TO vnstock;
ALTER TABLE signals OWNER TO vnstock;
ALTER TABLE news_articles OWNER TO vnstock;
ALTER TABLE predictions OWNER TO vnstock;
ALTER TABLE foreign_flow OWNER TO vnstock;
ALTER TABLE volume_signals OWNER TO vnstock;
```

> ⚠️ Each migration file must include `ALTER TABLE ... OWNER TO vnstock`. If adding future migrations, follow this pattern.

### Step 7 — Configure Claude Desktop

Open the Claude Desktop config file in Notepad:

```powershell
notepad "$env:APPDATA\Claude\claude_desktop_config.json"
```

Set the content to (adjust username and path — note the venv is now inside the project folder):

```json
{
  "mcpServers": {
    "vnstock": {
      "command": "C:\\Users\\<YourUsername>\\path\\to\\vnstock-mcp\\.venv\\Scripts\\python.exe",
      "args": ["C:\\Users\\<YourUsername>\\path\\to\\vnstock-mcp\\server.py"]
    }
  }
}
```

> ⚠️ Save as **UTF-8 without BOM** — use Notepad, never PowerShell `Out-File` (which adds a BOM character that breaks JSON parsing).

> **With TimesFM predictions:** Replace `server.py` with `start_with_timesfm.py` in the `args` array. This wrapper starts the TimesFM microservice as a background process before launching the MCP server. If TimesFM is already running or its venv is missing, it silently skips and proceeds with the MCP server only.

Restart Claude Desktop completely. The vnstock MCP tools should now appear.

> 🛠️ **Fresh machine?** If this is the first install and `price_history` is empty, run the bootstrap script before starting the scheduler — see [Section 9.2: First-time data bootstrap](#92-first-time-data-bootstrap).

### Step 8 — Verify the connection

In Claude Desktop, type:

```
Get cache status for VCB
```

If it returns a response (even "no data yet") without errors, the MCP connection is working correctly.

---

## 9.1 Deploying to Mac Mini M4

This section is a complete, from-scratch deployment guide for Apple Silicon Macs (tested on **Mac Mini M4, macOS 15 Sequoia**). It covers all 13 steps — system deps, DB, venv, Vnstock Gold, TimesFM, Claude Desktop + Claude Code MCP registration, scheduler with `caffeinate`, and a first-day smoke test.

### Prerequisites (Mac)

- **Mac Mini M4** with keyboard + monitor attached (or Screen Sharing/VNC). The Vnstock Gold installer is a Tkinter GUI — it requires a display to complete Step 5. After Gold packages are installed, everything else works headlessly via SSH.
- [**Homebrew**](https://brew.sh) — `/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"`
- **Xcode Command Line Tools** — `xcode-select --install` (provides `git` and compiler toolchain)
- **Vnstock Gold API key** from the project stakeholder
- **[Claude Code](https://claude.com/claude-code)** installed (required for `/generate-dashboard` workflow)
- **Claude Desktop** ([download](https://claude.ai/download)) — optional, only needed if you want the fallback manual-paste workflow

### Step M1 — Install system dependencies via Homebrew

```bash
brew install python@3.14 postgresql@18 git
brew services start postgresql@18
```

Verify versions:

```bash
python3.14 --version       # Expected: Python 3.14.x
psql --version             # Expected: psql (PostgreSQL) 18.x
git --version
```

### Step M2 — Clone the repository

```bash
mkdir -p ~/projects
cd ~/projects
git clone https://github.com/domtung11/vnstock-mcp.git
cd vnstock-mcp
```

> 📌 The rest of this guide assumes you are in `~/projects/vnstock-mcp`. Adjust paths if you chose a different location.

### Step M3 — Create project-local virtual environment

```bash
python3.14 -m venv .venv
./.venv/bin/python -m ensurepip --upgrade
./.venv/bin/python -m pip install --upgrade pip
```

The `.venv/` folder is inside the project and already listed in `.gitignore`.

### Step M4 — Install public dependencies

```bash
./.venv/bin/python -m pip install -r requirements.txt
```

### Step M5 — Install Vnstock Gold packages (GUI step)

```bash
./.venv/bin/python -m pip install --extra-index-url https://vnstocks.com/api/simple vnstock_installer
./.venv/bin/python -m vnstock_installer
```

A Tkinter window opens. Log in with the Gold API credentials provided by the stakeholder and follow the prompts. Verify:

```bash
./.venv/bin/python -m pip show vnstock_data
```

### Step M6 — Install TimesFM (CPU-only on Apple Silicon)

```bash
cd timesfm-service
../.venv/bin/python -m pip install -r requirements.txt
cd ..
```

On Mac M4, TimesFM runs on **CPU** (~60 seconds per batch of 32 symbols — well within the EOD+5min prediction window). CUDA is unavailable on Apple Silicon; MPS (Metal) backend is experimental and not recommended for initial deployment.

Verify PyTorch is installed:

```bash
./.venv/bin/python -c "import torch; print('torch', torch.__version__)"
# Expected: torch 2.x.x
```

> 💡 To **disable TimesFM entirely** (skip predictions), set `TIMESFM_ENABLED=false` in `.env` (Step M8). The dashboard will still generate but without the Pred component (20 pts of the composite score). This is acceptable for backup/secondary deployments.

### Step M7 — Set up PostgreSQL (start fresh)

Create the database and application user:

```bash
psql postgres <<'EOF'
CREATE DATABASE vnstock_mcp;
CREATE USER vnstock WITH PASSWORD 'your_db_password_here';
GRANT ALL PRIVILEGES ON DATABASE vnstock_mcp TO vnstock;
EOF
```

Run all migrations in order:

```bash
for f in migrations/*.sql; do
  echo "Applying $f..."
  psql -U postgres -d vnstock_mcp -f "$f"
done
```

Grant table ownership to the `vnstock` user:

```bash
psql -U postgres -d vnstock_mcp <<'EOF'
ALTER TABLE price_history OWNER TO vnstock;
ALTER TABLE fetch_log OWNER TO vnstock;
ALTER TABLE scheduler_run OWNER TO vnstock;
ALTER TABLE signals OWNER TO vnstock;
ALTER TABLE news_articles OWNER TO vnstock;
ALTER TABLE predictions OWNER TO vnstock;
ALTER TABLE foreign_flow OWNER TO vnstock;
ALTER TABLE volume_signals OWNER TO vnstock;
EOF
```

Verify all 8 tables exist and are owned by `vnstock`:

```bash
psql -U vnstock -d vnstock_mcp -c "\dt"
```

> 🔄 **No data migration from Windows needed.** AIMTS starts with an empty DB. Run `scripts/bootstrap.py` once before first scheduler start (see [Section 9.2](#92-first-time-data-bootstrap)) to load ~1100 days of price + 100 days of foreign flow + volume signals + TimesFM predictions + initial news for every watchlist symbol. After that, the scheduler's gap-fill (last-row aware, 90-day cap) handles daily incrementals and recovers from outages automatically.

### Step M8 — Configure `.env`

```bash
cp .env.template .env
nano .env
```

Fill in, at minimum:

- `VNSTOCK_API_KEY` — from stakeholder
- `POSTGRES_PASSWORD` — the password you set in Step M7
- `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` — if using Telegram alerts (or leave blank)
- `TIMESFM_ENABLED=true` (CPU predictions) or `false` (skip predictions)
- `SCHEDULER_EOD_TIME=15:15` — matches current deployment schedule

Save with `Ctrl+O, Enter, Ctrl+X`. `nano` saves as UTF-8 without BOM by default — do **not** use a word processor.

### Step M9 — Configure Claude Desktop (fallback workflow only)

> ⏭️ **Skip this step** if you only plan to use Claude Code + `/generate-dashboard`. Claude Desktop is only needed for the legacy manual-paste workflow.

Claude Desktop config path on macOS:

```bash
mkdir -p "$HOME/Library/Application Support/Claude"
nano "$HOME/Library/Application Support/Claude/claude_desktop_config.json"
```

Paste (replace `<yourname>` with your macOS username):

```json
{
  "mcpServers": {
    "vnstock": {
      "command": "/Users/<yourname>/projects/vnstock-mcp/.venv/bin/python",
      "args": ["/Users/<yourname>/projects/vnstock-mcp/server.py"]
    }
  }
}
```

Save and fully quit Claude Desktop (`Cmd+Q`), then reopen. The vnstock MCP tools should appear.

> **With TimesFM auto-launch:** replace `server.py` with `start_with_timesfm.py` in the `args` array.

### Step M10 — Register the vnstock MCP server with Claude Code

Claude Code keeps its own MCP server list (separate from Claude Desktop). Register the vnstock server so `/generate-dashboard` can actually call MCP tools like `render_dashboard`, `rank_watchlist`, etc.

Run from the project root:

```bash
claude mcp add vnstock \
  --scope user \
  "/Users/<yourname>/projects/vnstock-mcp/.venv/bin/python" \
  "/Users/<yourname>/projects/vnstock-mcp/server.py"
```

Replace `<yourname>` with your macOS username. Use `--scope project` instead of `--scope user` if you want the config scoped to this directory only (stored in `.mcp.json` at project root).

Verify the server is registered:

```bash
claude mcp list
# Expected: vnstock  ✓ Connected
```

> 💡 Alternative: if you prefer the TimesFM auto-launch wrapper, point the second argument at `start_with_timesfm.py` instead of `server.py`.

### Step M11 — Verify Claude Code `/generate-dashboard` is available

Open a terminal in the project root and launch Claude Code:

```bash
cd ~/projects/vnstock-mcp
claude
```

Inside Claude Code, type `/` — autocomplete should include **`generate-dashboard`** with its description ("Run AIMTS orchestrator v5 with Sonnet sub-agents to build today's dashboard"). The command file is committed to git at `.claude/commands/generate-dashboard.md`, so it arrives automatically after `git clone`.

Run `/generate-dashboard` once as a smoke test (only if the scheduler has already populated today's data — see Step M13). It should complete in 5–8 minutes and write the HTML to `.dashboards/`.

### Step M12 — Start the scheduler (keep Mac awake)

> 🛠️ **First-time only:** run `./.venv/bin/python scripts/bootstrap.py` before starting the scheduler — see [Section 9.2](#92-first-time-data-bootstrap). Skipping this means day 1 has no history for dashboards/predictions.

Open a dedicated Terminal window at the project root:

```bash
cd ~/projects/vnstock-mcp
caffeinate -i ./.venv/bin/python scheduler.py
```

`caffeinate -i` prevents macOS from idle-sleeping while the scheduler is running. Use `caffeinate -di` to also keep the display awake.

Expected first lines of output:

```
[INFO] scheduler started — 7 jobs registered
[INFO] next EOD run: YYYY-MM-DD 15:15 ICT
[INFO] TimesFM pre-flight: ensuring timesfm-service is running...
```

**Leave this Terminal window open.** If you logout or reboot the Mac, you must re-run this command manually.

> ⚠️ **Mac sleep is the #1 failure mode for AIMTS scheduler.** `caffeinate` only keeps the Mac awake *while its process is running*. Also set **System Settings → Energy → "Prevent automatic sleeping when the display is off"** so the Mac stays up 24/7 for the EOD+15:15 job.

**Optional — one-time full backfill for TimesFM:** if you want the full ~1100-day price history immediately instead of waiting for gap-fill to accumulate it over daily runs, trigger a batch fetch for each watchlist symbol via a Python one-liner (replace VCB/FPT with each symbol):

```bash
./.venv/bin/python -c "
from modules.fetcher import fetch_price_history
from modules.storage import upsert_price_history
for sym in ['VCB','BID','CTG','MBB','ACB','STB','HDB','VIB','TCB','SHB','SSB','TPB','FPT','HPG','VIC','MWG','VHM','VJC','GAS','PLX','SAB','MSN','PNJ','POW','BCM','BVH','GVR','SSI','TCX','QCG','NVL','PDR']:
    df = fetch_price_history(sym, start='2022-01-01', source='VCI')
    upsert_price_history(df)
    print(f'{sym}: {len(df)} rows')
"
```

Runs ~3–5 minutes total.

### Step M13 — Smoke test after first trading day

After 15:15 ICT on the next trading day (Mon–Fri, skipping Vietnamese holidays), the scheduler should have run the EOD job. Verify:

```bash
psql -U vnstock -d vnstock_mcp -c "SELECT COUNT(*) FROM price_history WHERE time::date = CURRENT_DATE;"
# Expected: 32 (one row per watchlist symbol)

psql -U vnstock -d vnstock_mcp -c "SELECT COUNT(*) FROM signals WHERE signal_date = CURRENT_DATE;"
# Expected: 64 (32 symbols × 2 indicators RSI + MACD)

psql -U vnstock -d vnstock_mcp -c "SELECT * FROM scheduler_run ORDER BY run_at DESC LIMIT 3;"
# Expected: latest row with status='success'
```

Then generate the daily dashboard via Claude Code — see [Section 12](#12-daily-workflow) for the 3-step daily workflow.

### Operational notes (Mac M4)

| Topic | Guidance |
|---|---|
| **Keep Mac awake 24/7** | Scheduler must be running at 15:15 ICT on trading days. Close lid → sleep → missed job. Use `caffeinate` + System Settings. For true daemon autostart on boot, configure `launchd` (plist at `~/Library/LaunchAgents/com.atg.vnstock.scheduler.plist`) — not covered in this guide. |
| **Reboot recovery** | After any reboot, re-run the Step M11 `caffeinate` command in Terminal. |
| **TimesFM CPU performance** | ~60s per batch of 32 symbols is acceptable. If it ever exceeds the EOD+5min window, predictions skip that day only — next day runs normally. |
| **Log files** | `logs/scheduler.log` and `logs/mcp-server.log` (both rotating 5MB × 3). `tail -f logs/scheduler.log` to follow live. |
| **Headless / SSH access** | After Step M5 is complete (needs GUI once), everything else works via SSH. Claude Code itself supports SSH sessions. |
| **Stopping the scheduler** | `Ctrl+C` in the Terminal running `caffeinate ... scheduler.py`. |

---

## 9.2 First-time data bootstrap

After completing the Installation steps above (or M1–M10 on Mac), but **before** starting the scheduler for the first time, run the bootstrap script to populate the database with historical data for every watchlist symbol.

> **Why it's needed.** `init_db()` only creates empty tables. The EOD job's gap-fill only covers the 90 most recent calendar days (7-day floor, 90-day cap). On a fresh machine every symbol has zero price rows — TimesFM predictions need ~1100 days of history, and the dashboard needs several months of RSI/MACD/foreign-flow/volume history to produce useful signals. Bootstrap loads all of that in one shot.

### What the bootstrap does

For each symbol in `watchlist.json`:

1. **1100 days** (~3 years) of OHLCV price history — needed by TimesFM.
2. **100 days** of foreign-flow data — needed for streak and signal computation.
3. **100 trading days** of volume confirmation signals — computed from the loaded OHLCV.
4. Initial **RSI(14)** and **MACD(12,26,9)** signals.

Then, once all symbols are loaded:

5. **`predict_batch`** via the TimesFM microservice (auto-starts the service).
6. **One news crawl** for the whole watchlist (populates `news_articles`).

The script is **idempotent** — safe to re-run. Symbols with ≥ 500 existing price rows are skipped automatically unless you pass `--force`.

### Run command (Windows)

```powershell
& "C:\Users\Tung Manh Do\.venv\Scripts\python.exe" scripts\bootstrap.py
```

### Run command (Mac)

```bash
./.venv/bin/python scripts/bootstrap.py
```

### Common flags

| Flag                    | Purpose                                                              |
|-------------------------|----------------------------------------------------------------------|
| `--force`               | Re-onboard symbols that already have ≥ 500 rows                      |
| `--symbols VCB,FPT`     | Bootstrap a comma-separated subset (symbols need not be in watchlist)|
| `--skip-predictions`    | Skip the TimesFM prediction step                                     |
| `--skip-news`           | Skip the news crawl                                                  |
| `--threshold 500`       | Override the "already bootstrapped" row-count threshold              |
| `--dry-run`             | Plan only — no DB writes, no API calls                               |

### Expected duration

32 symbols on a typical dev machine: **5–12 minutes** total.
- Price history fetch dominates (~6–10 s per symbol × 32).
- TimesFM first run includes a 60–90 s model-load startup.
- News crawl is one-shot (~20–40 s).

### Logs

Written to `logs/bootstrap.log` (rotating 5 MB × 3) and stderr. English-only messages.

### Outage recovery (no bootstrap needed)

If the scheduler was offline for a while (long weekend, holiday, machine reboot, etc.), you do **not** need to re-run bootstrap. On the next scheduled EOD run (or a manual `trigger_eod_fetch`), `_detect_gaps` queries each symbol's last stored date and fills everything between then and yesterday — up to a **90-day cap** per symbol. If the gap exceeds 90 days, an ERROR is logged with a hint to run `scripts/bootstrap.py --force --symbols <list>` manually for those symbols.

---

## 10. Configuration Reference

All configuration is loaded from `.env` via `config.py` (pydantic-settings). There are no hardcoded values. The only `@property` is `postgres_dsn` (computed connection string) — do not add more properties.

```env
# ── Vnstock Gold API ──────────────────────────────────────────────────────────
VNSTOCK_API_KEY=your_gold_api_key_here

# ── PostgreSQL ────────────────────────────────────────────────────────────────
POSTGRES_HOST=localhost
POSTGRES_PORT=5432
POSTGRES_DB=vnstock_mcp
POSTGRES_USER=vnstock
POSTGRES_PASSWORD=your_db_password_here

# ── MCP Server (not used in STDIO mode, but declared in config.py) ───────────
MCP_HOST=0.0.0.0
MCP_PORT=8000

# ── App ───────────────────────────────────────────────────────────────────────
DEFAULT_SOURCE=VCI
LOG_LEVEL=INFO

# ── Cache TTL (in minutes) ────────────────────────────────────────────────────
# OHLCV RAM cache in server.py (get_ohlcv tool)
OHLCV_CACHE_TTL_MINUTES=60

# Price history RAM cache in analyst.py (analyze_symbol)
PRICE_CACHE_TTL_MINUTES=60

# ── Scheduler job times (HH:MM format, ICT timezone) ─────────────────────────
SCHEDULER_EOD_TIME=15:00
SCHEDULER_CACHE_CLEAR_TIME=09:00

# ── DB keepalive job (set to 0 to disable) ───────────────────────────────────
DB_KEEPALIVE_INTERVAL_MINUTES=30

# ── News module (Sprint 4a) ──────────────────────────────────────────────────
NEWS_FETCH_ENABLED=true
NEWS_CACHE_TTL_MINUTES=120
NEWS_MAX_ARTICLES_PER_SYMBOL=20
NEWS_RETENTION_DAYS=30

# ── Telegram alerts (Sprint 4b) ──────────────────────────────────────────────
TELEGRAM_BOT_TOKEN=                    # Bot token from @BotFather
TELEGRAM_CHAT_ID=                      # Target chat/group ID
TELEGRAM_ENABLED=true                  # Set to false to disable sending

# ── TimesFM prediction service (Sprint 5a) ───────────────────────────────
TIMESFM_ENABLED=true                   # Set to false to skip predictions
TIMESFM_SERVICE_URL=http://localhost:8100
TIMESFM_FORECAST_HORIZON=5            # Days ahead to predict
TIMESFM_REQUEST_TIMEOUT=30            # Seconds per request
TIMESFM_KEEPALIVE_INTERVAL_MINUTES=15 # Scheduler keepalive job interval; 0 to disable

# ── Foreign Flow (Sprint 6a) ────────────────────────────────────────────
FOREIGN_FLOW_ENABLED=true                # Set to false to skip foreign flow in EOD job

# ── Volume Confirmation (Sprint 6b) ─────────────────────────────────────
VOLUME_CONFIRM_ENABLED=true              # Set to false to skip volume computation in EOD job
VOLUME_HIGH_RATIO=1.5                    # Volume/20d threshold for BULLISH/BEARISH
VOLUME_STRONG_RATIO=2.0                  # Volume/20d threshold for STRONG_BULLISH/BEARISH
```

**How values are read in code:**

```python
# TTL conversion — done inline, not via property
OHLCV_CACHE_TTL_SECONDS = get_settings().ohlcv_cache_ttl_minutes * 60
PRICE_CACHE_TTL_SECONDS = get_settings().price_cache_ttl_minutes * 60

# Scheduler time parsing — done inline
hour, minute = int(settings.scheduler_eod_time.split(":")[0]), int(settings.scheduler_eod_time.split(":")[1])

# DB connection string — the only @property in config.py
dsn = get_settings().postgres_dsn
```

---

## 11. Running the System

### MCP Server (`server.py`)

Launched **automatically** by Claude Desktop on startup. No manual action needed. Logs are written to:

```
%APPDATA%\Claude\logs\mcp-server-vnstock.log
```

### Scheduler (`scheduler.py`) — must be started manually

Open a dedicated PowerShell terminal at the project root and keep it running:

```powershell
.\.venv\Scripts\python.exe scheduler.py
```

On macOS (Mac Mini M4), use `caffeinate` to prevent the Mac from sleeping while the scheduler is running — see [Section 9.1 Step 11](#91-deploying-to-mac-mini-m4) for the full command.

The scheduler runs **7 jobs**:

| Job | Schedule | Action |
|-----|----------|--------|
| `cache_clear` | 09:00 ICT, Mon–Fri | Clears analyst RSI/MACD RAM cache (stale from prior day) |
| `warmup` | EOD_TIME - 5min, Mon–Fri | Pre-warms DB connection + TimesFM pre-flight (`ensure_timesfm_running()`) 5 minutes before EOD fetch |
| `eod_fetch` | `SCHEDULER_EOD_TIME`, Mon–Fri | Gap-fill → OHLCV fetch → RSI/MACD signals → foreign flow → volume confirmation → logs to `scheduler_run` |
| `news_crawl` | EOD_TIME + 2min, Mon–Fri | Crawls financial news from cafef, vietstock, vneconomy → matches to watchlist symbols → upserts to `news_articles` |
| `prediction` | EOD_TIME + 5min, Mon–Fri | TimesFM batch predictions for all watchlist symbols (if `TIMESFM_ENABLED=true`) |
| `timesfm_keepalive` | Every `TIMESFM_KEEPALIVE_INTERVAL_MINUTES` (default 15 min), daily | `/health` probe + respawn if down — covers weekends and the pre-warmup window (if `TIMESFM_ENABLED` + interval > 0) |
| `db_keepalive` | Every 30 min, daily | Runs `SELECT 1` via `ping_db()` to keep TCP connection alive |

The scheduler skips Vietnamese public holidays automatically (from `holidays.json`). It also retries failed symbol fetches up to **3 times** with exponential backoff (5s → 10s → 20s).

To check last run results in Claude Desktop:

```
Get scheduler status
```

### Watchlist Management

Current watchlist (32 symbols):

**Banking:** `VCB, BID, CTG, MBB, ACB, STB, HDB, VIB, TCB, SHB, SSB, TPB`
**Bluechip:** `FPT, HPG, VIC, MWG, VHM, VJC, GAS, PLX, SAB, MSN, PNJ, POW, BCM, BVH, GVR, SSI`
**Other:** `TCX, QCG, NVL, PDR`

Manage via Claude Desktop:

```
Add VHM to my watchlist
Remove MSB from my watchlist
```

---

## 12. Daily Workflow

### Generating the Final Dashboard — 3 steps (Claude Code, recommended)

After the scheduler has finished (after EOD+5 min, typically 15:20 ICT):

1. **Open Claude Code** and start a **new session** in the `vnstock-mcp` project directory.
2. Type **`/generate-dashboard`** and press Enter.
3. When it completes, the final dashboard is at:
   - `.dashboards/aimts_dashboard_YYYYMMDD.html` (the HTML report — open in any browser)
   - `.dashboards/json/aimts_dashboard_YYYYMMDD.json` (companion JSON archive, used to re-render later without re-running Claude)

That's it. Internally, `/generate-dashboard` executes `prompts/aimts_orchestrator_v5.md`, spawns 5 Sonnet sub-agents in parallel to analyze the 32 watchlist symbols, reconciles the outputs, and calls the `render_dashboard` MCP tool with the 10 dashboard data constants. Total runtime: ~5–8 minutes.

### Fallback: Claude Desktop manual workflow

If `/generate-dashboard` is unavailable (e.g., Claude Code not installed, or the slash command file missing), use the legacy manual-paste workflow in Claude Desktop:

1. Open Claude Desktop (MCP tools must already be configured — see Section 9 Step 7 or Section 9.1 Step M9).
2. Paste this prompt:
   ```
   Execute the prompt inside ./prompts/aimts_orchestrator_v5.md. For the sub-agents, use Sonnet sub-agents.
   ```
3. Same output location: `.dashboards/`.

### Full pipeline timeline

```
09:00 ICT  → scheduler clears analyst cache (stale from yesterday)

EOD - 5min → scheduler warms up DB connection

EOD_TIME   → scheduler fires EOD fetch (default 15:00, deployment 15:15)
               → gap-fill: checks last 7 days, backfills missing data
               → fetches OHLCV for 32 symbols
               → computes RSI + MACD for each symbol
               → fetches foreign flow (khoi ngoai) data
               → computes volume confirmation signals (reads price_history, no API fetch)
               → upserts to price_history + signals + foreign_flow + volume_signals tables
               → logs run to scheduler_run

EOD + 2min → scheduler fires news crawl
               → crawls cafef, vietstock, vneconomy
               → matches articles to watchlist symbols
               → upserts to news_articles table

EOD + 5min → scheduler fires TimesFM predictions (if enabled)
               → batch predict for 32 symbols
               → stores forecasts in predictions table

After all  → Generate the dashboard via Claude Code `/generate-dashboard`
              (see 3-step guide at the top of this section — ~5-8 min)
              → .dashboards/aimts_dashboard_YYYYMMDD.html ready for review
              → (optional) review + push to Telegram via `send_telegram` tool
```

### Example Claude Desktop prompts

```
Analyze VCB and give me a technical summary
Get the last 30 days of signals for FPT
Show me the OHLCV data for HPG for the last 14 days
Show me the price board for all my watchlist symbols
Query the signals table for any overbought stocks today
Trigger EOD fetch manually
Get scheduler status
Clear all OHLCV cache
Get the latest news for VCB
Search news for "lãi suất"
Trigger news crawl
Send this report to Telegram
Predict VCB for the next 5 days
Get predictions for FPT
```

---

## 13. Testing

Run the full test suite (from project root):

```powershell
# Windows
.\.venv\Scripts\python.exe -m pytest tests/ -v
```

```bash
# macOS / Linux
./.venv/bin/python -m pytest tests/ -v
```

Run with coverage report:

```powershell
# Windows
.\.venv\Scripts\python.exe -m pytest tests/ --cov=. --cov-report=term-missing
```

```bash
# macOS / Linux
./.venv/bin/python -m pytest tests/ --cov=. --cov-report=term-missing
```

**Current test status:** 679 tests (`def test_` count) across 24 test files | Coverage: >80%
*(pytest runnable count may be higher due to `@pytest.mark.parametrize` expansions.)*

| Test file | Coverage area |
|-----------|---------------|
| `test_sprint1.py` | Core MCP tools, fetcher, storage (30 tests) |
| `test_sprint2.py` | Scheduler, watchlist, holiday logic (15 tests) |
| `test_sprint2_v2.py` | EOD job integration (15 tests) |
| `test_sprint3.py` | RSI/MACD computation, signals DB (26 tests) |
| `test_sprint3_cache.py` | OHLCV cache and analyst cache behaviour (38 tests) |
| `test_retry_warmup.py` | Retry backoff (3x) and warmup job logic (16 tests) |
| `test_config.py` | Config loading, HH:MM format, TTL conversion (31 tests) |
| `test_sprint4_news.py` | News Crawler, symbol matching, MCP tools, retention, URL dedup (42 tests) |
| `test_signal_fix.py` | force/persist params, stale signal overwrite, EOD integration (12 tests) |
| `test_sprint4_telegram.py` | Telegram alerter: send_telegram tool, config checks, truncation, error handling (28 tests) |
| `test_sprint5_prediction.py` | TimesFM predictor: predict_symbol, get_predictions, config, DB storage, graceful degradation (32 tests) |
| `test_foreign_flow.py` | Foreign flow signals, enhanced metrics, MCP tools, EOD integration (61 tests) |
| `test_gap_fill.py` | Gap detection, fill, symbol onboarding (24 tests) |
| `test_volume_confirm.py` | Volume signal labels, streak, ratio computation, cache, batch + EOD, MCP tools, config, helpers (55 tests) |
| `test_scoring.py` | Composite score, R:R, 4-way alignment, conviction adjustments, SHORT gate, v4 Section 3 worked examples pinned (51 tests, parametrized) |
| `test_conflicts.py` | 13 per-symbol CHECK 5 rule fixtures + cross-agent rule 14 + multi-rule (23 tests, parametrized) |
| `test_validation_cleaning.py` | Enum + numeric validators, clamp/null/truncate, recompute pred_target, date consensus tie-breaker, batch alloc, merge dedup (44 tests) |
| `test_news_filter.py` | Recency 48h→72h→7d expansion (frozen NOW), source cap 4, ISO→DD/MM/YYYY HH:MM, matched_symbol attach (26 tests) |
| `test_setup_metrics_allow_low.py` | Sprint 7 — `allow_low_score=True` path for Special Interest deep-dive (8 tests) |
| `test_watchlist.py` | `special_interest` subset invariant + cascade drop on `remove_from_watchlist` (15 tests) |
| `test_si_cache.py` | Sprint 5b.5 — 24h TTL file cache read/write/clear + corruption handling (11 tests) |
| `test_renderer.py` | Sprint 5b.5 — template injection + validation + byte-identity UI preservation + MCP tool integration (37 tests) |
| `test_bootstrap.py` | post-Sprint 5b.5 — `scripts/bootstrap.py` CLI: argparse, onboarding loop, skip gate, dry-run (15 tests) |

**Monkeypatching rule:** Always patch at the module where the name is **used**, not where it is defined. This is the most common source of test failures on this project.

---

## 14. Security Notes

| Item | Approach |
|------|----------|
| API keys | Stored in `.env` only — never committed to Git |
| `.env` | Listed in `.gitignore` — cannot be accidentally pushed |
| `.env.template` | Committed — placeholder values only, no real secrets |
| DB password | Stored in `.env` — never hardcoded in any Python file |
| Repository | Private GitHub repo — access by invitation only |
| `config.py` | `vnstock_api_key` and `postgres_password` have no default values — will raise an error on startup if not set in `.env` |

**If you suspect an API key was accidentally committed:** rotate the key immediately at vnstocks.com, then contact the project owner.

---

## 15. Known Constraints

| Constraint | Detail |
|-----------|--------|
| **stdout is sacred** | Any `print()` to stdout corrupts the MCP JSON stream. All logging must use Python `logging` module (writes to stderr only). Third-party libraries that print to stdout (e.g. `register_user()`) must have stdout temporarily redirected to stderr before the call. |
| **English-only logs** | Windows CP1252 encoding crashes on Vietnamese characters in log output when running via STDIO transport. All `logger.*()` calls must use English text only. |
| **`source=` is mandatory** | All `vnstock_data` calls must include the `source=` parameter — enforced since `vnstock_data v2.1.0`. Code without it raises `NotSupportedError`. |
| **TCBS screener is broken** | Do not use the TCBS screener. Use `Insights().screener()` (VCI source) instead. |
| **Config file encoding** | `claude_desktop_config.json` must be UTF-8 **without BOM**. PowerShell `Out-File` adds a BOM → JSON parse error. Always use Notepad or `[System.IO.File]::WriteAllText()` with explicit UTF-8. |
| **Only one `@property` in `config.py`** | `postgres_dsn` is the only computed property. All other values are read directly (e.g. `get_settings().ohlcv_cache_ttl_minutes * 60`). Do not add more properties. |
| **`holidays.json` requires annual update** | Gregorian public holidays are pre-filled. Lunar calendar holidays (e.g. Tet) must be added manually each year. The current file covers 2025–2026. Add 2027 data before the year starts. |
| **`scheduler.py` and `server.py` are fully independent processes** | They share only PostgreSQL and `watchlist.json`. They do not share RAM, cache state, or any in-process objects. Claude Desktop cannot trigger or control `scheduler.py`. |

---

## 16. Branch Strategy & Git Workflow

### Branches

| Branch | Purpose |
|--------|---------|
| `main` | Stable, production-ready code. What the stakeholder reviews. Tagged at each sprint completion. |
| `develop` | Active development. All new code goes here first via Pull Request. |
| `feature/<name>` | One branch per task. Create → develop → open PR to `develop` → merge → delete. |
| `hotfix/<name>` | Emergency fixes only. Branch from `main`, merge back to both `main` and `develop`. |

### Day-to-day workflow

```powershell
# Start a new feature
git checkout develop
git pull
git checkout -b feature/sprint4-news-crawler

# After coding — commit and push
git add .
git commit -m "add: news crawler module (Sprint 4)"
git push origin feature/sprint4-news-crawler

# Open Pull Request on GitHub: base=develop, compare=feature/sprint4-news-crawler
```

### Bug fix workflow

```powershell
# 1. Branch from develop
git checkout develop && git pull
git checkout -b hotfix/fetcher-timeout

# 2. Apply fix, then commit
git commit -am "fix: retry backoff on vnstock API timeout"
git push origin hotfix/fetcher-timeout

# 3. Open PR → develop; after testing, merge to main as well
```

### Commit message format

```
add:    add: news crawler module (Sprint 4)
fix:    fix: retry backoff on API timeout
update: update: extend watchlist to 16 symbols
remove: remove: deprecated TCBS screener call
```

### Version tags

| Tag | Milestone | Status |
|-----|-----------|--------|
| `v0.1.0` | Sprint 1 — MCP working end-to-end | ✅ Tagged |
| `v0.2.0` | Sprint 2 — Scheduler + automation | ✅ Tagged |
| `v0.3.0` | Sprint 3 — RSI + MACD signals | ✅ Tagged |
| `v0.3.1` | Sprint 3 — Unified config + DB keepalive + test_config.py | ✅ Tagged on `main` |
| `v0.4.0` | Sprint 4 — News + Telegram | ✅ Complete (ready to tag) |
| `v0.5.0` | Sprint 5 — TimesFM prediction | ✅ Complete (ready to tag) |
| `v0.6.0` | Sprint 6a — Foreign flow + gap-fill + onboarding | ✅ Complete (ready to tag) |
| `v0.7.0` | Sprint 6b — Volume confirmation + scoring rebalance | ✅ Complete (ready to tag) |
| `v0.8.0` | Sprint 7 — Calculation offload (5 new tools, 6 new modules, 185 new tests) | ✅ Complete (ready to tag) |
| `v0.8.5` | Sprint 5b.5 — Data-layer split (`renderers/` package + `render_dashboard` + `si_cache` + prompts v3/v5, saves ~23K output tokens/dashboard, 3 new MCP tools) | ✅ Complete (ready to tag) |
| `v1.0.0` | Sprint 6c — Full product | 📋 Planned |

---

*Last updated: 2026-04-23 | v0.8.5-dev — Sprint 5b.5 done, 679 tests, 36 MCP tools | Mac Mini M4 deployment guide + `/generate-dashboard` slash command + project-local venv convention + scripts/bootstrap.py CLI + modules/onboarding.py extraction*
