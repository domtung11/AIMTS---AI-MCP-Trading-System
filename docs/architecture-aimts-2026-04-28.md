# System Architecture: AIMTS — AI MCP Trading System

**Date:** 2026-04-28
**Architect:** Đỗ Mạnh Tùng (Developer)
**Project Owner / CEO:** Vũ Quang Thụy (ATG)
**Version:** 1.0 (Draft)
**Project Type:** Internal trading-decision support tool
**Project Level:** Level 3 — single-implementer, 7 sprints completed
**Status:** Draft — first formal architecture document; produced as a retrospective snapshot of v0.8.5-dev (Sprint 5b.5)

---

## Document Overview

This document defines the system architecture of **AIMTS** as it exists at v0.8.5-dev (2026-04-28). It is *retrospective* — the system is already implemented across 7 sprints (S1–S7 + S5b.5). The goal is a single authoritative reference for:

- Onboarding a future second developer
- Communicating system shape to the CEO without leaking implementation noise
- Providing a stable as-built baseline against which Sprint 5b (Docker + CI) and Sprint 6c (intraday + FX + macro) can be planned

**Related Documents:**
- Project rules and coding constraints: [CLAUDE.md](../CLAUDE.md)
- Non-technical overview (Vietnamese, CEO-facing): [docs/aimts_overview_for_non-technical-audience.md](aimts_overview_for_non-technical-audience.md)
- BMAD planning artefacts: none yet — this is the first BMAD-method document for the project

**Source-of-truth convention:** every numeric value, every claimed module name, every tool count is followed by a `[file](path:line)` link back to source. If the link target ever drifts, this document is wrong, not the code.

---

## Executive Summary (CEO-friendly, tiếng Việt)

**AIMTS — Tóm tắt cho lãnh đạo (tính đến v0.8.5-dev, 2026-04-28)**

AIMTS là hệ thống trợ lý phân tích cổ phiếu Việt Nam, chạy nội bộ trên một máy Windows 11. Hệ thống đã được triển khai đầy đủ qua 7 sprint, hiện vận hành ổn định mỗi ngày giao dịch.

**Đã làm xong:**
- **Tự động thu thập dữ liệu cuối ngày** (15:15 ICT, thứ 2-thứ 6): giá OHLCV cho 32 mã trong watchlist, dòng tiền khối ngoại, tin tức tài chính từ 3 site lớn (cafef, vietstock, vneconomy).
- **Tự động tính chỉ báo kỹ thuật**: RSI, MACD, dòng tiền nước ngoài, xác nhận khối lượng, dự báo 5 ngày bằng AI (TimesFM).
- **Bảng điểm tổng hợp 0–100** cho mỗi mã, kèm lý do cụ thể.
- **Sinh dashboard HTML** mỗi ngày: Claude tổng hợp, xếp hạng top mã, đề xuất setup giao dịch (entry, stop loss, take profit, R:R).
- **Có cổng kiểm duyệt thủ công**: Tùng xem dashboard, chỉnh nếu cần, sau đó mới bấm gửi Telegram. Hệ thống *không* tự đẩy báo cáo.

**Quy mô kỹ thuật**: 36 công cụ MCP, 7 job tự động trên scheduler, 8 bảng PostgreSQL, 21 module Python, 679 test tự động trong 24 file.

**Điểm yếu / rủi ro chính**:
1. **Một người làm**: chỉ có Tùng vận hành — nếu thiếu Tùng thì không ai sửa được. Cần đào tạo người thứ hai.
2. **Một máy duy nhất**: chạy trên một máy Windows; máy hỏng → mất dịch vụ ngay. Sprint 5b (Docker + CI) sẽ giảm rủi ro này.
3. **Chưa có sao lưu định kỳ** dữ liệu PostgreSQL ngoài máy.
4. **Chưa có cảnh báo vận hành tự động** (ví dụ: nếu job 15:00 không chạy, không có ai biết cho đến khi mở dashboard).

**Phần còn lại (sprint sắp tới)**:
- **Sprint 5b**: đóng gói thành Docker + CI tự động → rút ngắn thời gian phục hồi nếu máy hỏng và bảo đảm chất lượng code.
- **Sprint 6c**: thêm dữ liệu intraday, tỷ giá USD/VND, chỉ báo vĩ mô.

**Kết luận**: AIMTS đã đạt mục tiêu đặt ra trong Direction 1 (con người trong vòng lặp, AI hỗ trợ phân tích, không tự đẩy lệnh). Sản phẩm sẵn sàng dùng hằng ngày; bước tiếp theo là củng cố vận hành và mở rộng nguồn dữ liệu.

---

## 1. Architectural Drivers

Architectural drivers are the non-functional requirements and constraints that most heavily shape design decisions. AIMTS predates a formal PRD, so the drivers below were extracted from the live code, [CLAUDE.md](../CLAUDE.md), and observed pain points during Sprints 1–7.

| ID | Driver | Source / Evidence | Architectural Consequence |
|---|---|---|---|
| AD-01 | **MCP STDIO transport — stdout is sacred** | [server.py:67-71](../server.py); [CLAUDE.md §3.1](../CLAUDE.md) | All logging on stderr; `print()` forbidden anywhere in the server's call graph; 3rd-party libs needing stdout (vnstock auth) wrapped in suppressor |
| AD-02 | **Single-machine Windows 11 deployment** | [CLAUDE.md §2](../CLAUDE.md); no Dockerfile yet; venv-based | No clustering, no load balancer, no horizontal scale; DB connection pooling unnecessary |
| AD-03 | **Vietnamese trading-day calendar drives all schedules** | [holidays.json](../holidays.json); [modules/holiday.py](../modules/holiday.py) | EOD job gates on `is_trading_day()` ([eod_job.py:55-73](../modules/eod_job.py)); gap-fill uses `get_trading_days()`; the 5 daily scheduler jobs use cron `day_of_week='mon-fri'` (excludes weekends but not VN holidays — which is fine: a holiday EOD self-skips, and downstream news/prediction jobs are no-ops without fresh data) |
| AD-04 | **Vnstock API rate-limit & flakiness tolerance** | [modules/eod_job.py:671-713](../modules/eod_job.py); 3-retry with `[5, 10, 20]` s backoff | Retry centralized in EOD job; defensive empty-DataFrame catches in `fetcher.py` |
| AD-05 | **TimesFM is a separately-managed subprocess** | [modules/timesfm_launcher.py](../modules/timesfm_launcher.py); `timesfm_keepalive` job at [scheduler.py:418-427](../scheduler.py) | Forecast service can crash and respawn independently of the MCP server; non-blocking probe; 15-min keepalive |
| AD-06 | **Human-in-the-loop, no auto-push** | [CLAUDE.md §1](../CLAUDE.md); no Telegram in EOD job; manual `send_telegram` MCP tool | Analysis pipeline decoupled from delivery; user reviews dashboard before sending |
| AD-07 | **Token economy on dashboard generation** | Sprint 5b.5 ([CLAUDE.md §13](../CLAUDE.md)); [renderers/template.html](../renderers/template.html) + 10 data constants saves ~23K tokens per dashboard run | Server-side rendering preferred; data-only contract between Claude and renderer |
| AD-08 | **Persistent state in PostgreSQL, not JSON** | 7 migrations in [migrations/](../migrations/); psycopg2 connection per query; secrets in `.env` | `watchlist.json` is the only JSON state file (config-like); all market data in DB |
| AD-09 | **Secrets must never be hardcoded (CEO requirement)** | [CLAUDE.md §9](../CLAUDE.md); pydantic-settings; no defaults for `vnstock_api_key` ([config.py:15](../config.py)) or `postgres_password` ([config.py:22](../config.py)) | Every secret env-loaded; Telegram token validated at call time, not boot |
| AD-10 | **Encoding correctness on Windows (CP1252)** | [CLAUDE.md §3.2/§3.4/§3.12](../CLAUDE.md); [server.py:67-71](../server.py); [scheduler.py:33-35](../scheduler.py) | All log strings English-only; configs UTF-8 without BOM; reconfigure stdio with `write_through=True` to escape Windows buffering |

---

## 2. System Overview

### 2.1 High-Level Architecture

AIMTS is a **dual-process Python application** on a single Windows 11 host plus a **sidecar ML microservice**. The two main processes share state exclusively through PostgreSQL and `watchlist.json`. They never communicate over IPC.

- **`server.py`** — MCP server using FastMCP over STDIO. Claude Desktop spawns this process and talks to it through stdin/stdout. Hosts 36 MCP tools.
- **`scheduler.py`** — Standalone APScheduler `BlockingScheduler` ([scheduler.py:92, 318](../scheduler.py)). Runs 7 cron + interval jobs. Boots independently of Claude Desktop.
- **`timesfm-service/`** — A FastAPI HTTP microservice (Python subprocess on `localhost:8100`) that hosts the TimesFM forecasting model. Both `server.py` and `scheduler.py` are HTTP clients to it; neither imports TimesFM directly.

### 2.2 Architecture Diagram

```
                   ┌──────────────────────────┐
                   │  Vietnamese Markets       │
                   │  (vnstock_data v3.0,      │
                   │   vnstock_news v2.2)      │
                   └─────────────┬─────────────┘
                                 │ HTTPS
                                 ▼
                   ┌──────────────────────────┐         ┌──────────────────────┐
                   │  modules/fetcher.py      │         │  modules/news.py     │
                   │  (Quote, Trading,        │         │  (Crawler, sitemap)  │
                   │   Insights, foreign)     │         └─────────┬────────────┘
                   └─────────────┬────────────┘                   │
                                 │ pandas DataFrames              │
                                 ▼                                ▼
┌────────────────────┐  ┌──────────────────────────────────────────────────┐
│  scheduler.py      │  │              PostgreSQL 18 (vnstock_mcp)         │
│  (BlockingScheduler│◄►│                                                  │
│   7 jobs, ICT tz)  │  │  price_history │ signals      │ predictions     │
│                    │  │  fetch_log     │ news_articles│ foreign_flow    │
│  cache_clear 09:00 │  │  scheduler_run │ volume_signals                  │
│  warmup    14:55   │  │                                                  │
│  eod_fetch 15:00   │  └────────────────────────┬─────────────────────────┘
│  news_crawl 15:02  │                           │
│  prediction 15:05  │                           │ psycopg2 (RealDictCursor,
│  db_keepalive 30m  │                           │ TCP keepalives ~110 s)
│  timesfm_keep 15m  │                           │
└────────┬───────────┘                           │
         │                                       │
         │ HTTP                                  ▼
         ▼                              ┌────────────────────────┐
┌─────────────────────┐                 │      server.py         │
│  timesfm-service/   │◄────────────────│  (FastMCP, STDIO,      │
│   (FastAPI/Uvicorn, │   /health 5 s   │   36 MCP tools)        │
│    localhost:8100,  │   /predict 30 s │                        │
│    Python subproc)  │                 │  ┌──────────────────┐  │
└─────────────────────┘                 │  │ renderers/       │  │
                                        │  │  template.html   │  │
                                        │  │  + render_html   │  │
                                        │  └──────────────────┘  │
                                        └───────────┬────────────┘
                                                    │ STDIO
                                                    ▼
                                        ┌────────────────────────┐
                                        │   Claude Desktop       │
                                        │   (user's IDE)         │
                                        └───────────┬────────────┘
                                                    │
                                                    │ User reviews dashboard,
                                                    │ approves, calls
                                                    │ send_telegram(message)
                                                    ▼
                                        ┌────────────────────────┐
                                        │   Telegram Bot API     │
                                        │   (httpx POST, 30 s)   │
                                        └────────────────────────┘
```

### 2.3 Architectural Pattern

**Pattern:** Dual-process modular monolith with a sidecar ML microservice.

**Rationale:**

- **Modular monolith** (not microservices). A single developer + small scope makes service decomposition overkill. Modules talk through Python imports inside each process; no service mesh required.
- **Dual process** (not single). `server.py` is bound to Claude Desktop's lifecycle (spawned when Claude opens, killed when Claude closes). `scheduler.py` must run independently — EOD fetch happens at 15:00 regardless of whether the user has Claude open. Splitting them is the only way to satisfy both lifecycles.
- **TimesFM as a sidecar, not a library.** TimesFM brings heavy ML dependencies (torch, transformers, JAX). Importing those into `server.py` would bloat startup time and risk dependency conflicts with vnstock. Putting TimesFM in its own subprocess gives crash isolation and dependency freedom — at the cost of an HTTP boundary, which both `server.py` and `scheduler.py` accept via httpx with graceful degradation.

---

## 3. Technology Stack

| Layer | Choice | Rationale |
|---|---|---|
| Language | **Python 3.14.4** ([CLAUDE.md §2](../CLAUDE.md)) | Required by `vnstock_news` v2.2.0 + `scipy` ≥ 1.16; upgraded from 3.10.6 in Sprint 4 |
| MCP framework | **FastMCP** with `mcp.server.fastmcp` fallback at [server.py:124-127](../server.py) | Official Anthropic MCP server library; STDIO transport; auto-derives JSON Schema from Python type hints |
| Scheduler | **APScheduler 4.x BlockingScheduler** at [scheduler.py:92, 318](../scheduler.py) | Battle-tested cron + interval triggers; pytz-aware (`Asia/Ho_Chi_Minh`); handles DST |
| Database | **PostgreSQL 18** (local) | Concurrent read/write across two processes (server + scheduler); rich types; `RealDictCursor` returns dicts |
| DB driver | **psycopg2** at [modules/auth.py:41-52](../modules/auth.py) | Mature, synchronous; avoids async-conversion overhead in the MCP request path |
| Settings | **pydantic-settings** at [config.py:8-12](../config.py) | Typed env loading with `.env`; no default for required secrets |
| HTTP client | **httpx** at [modules/predictor.py:12](../modules/predictor.py) and [modules/alerter.py:5](../modules/alerter.py) | Modern, sync + async; clean exception types (`ConnectError`, `TimeoutException`) |
| Data | **pandas + numpy** | Canonical for OHLCV manipulation; native vnstock_data return type |
| Vnstock | `vnstock` v3.5.0 + `vnstock_data` v3.0.0 + `vnstock_news` v2.2.0 + `vnstock_pipeline` v2.0.1 (Gold tier) ([CLAUDE.md §12](../CLAUDE.md)) | Gold required for Trading + Insights + pipeline; community fallback for `register_user` |
| ML | **TimesFM** in `timesfm-service/` (FastAPI + Uvicorn) | Foundation time-series model; isolated subprocess to insulate torch/JAX deps |
| Telegram | Direct REST via httpx (no SDK) at [modules/alerter.py](../modules/alerter.py) | Keeps dep tree small; only `sendMessage` is used |
| Tests | **pytest** with `conftest.py` path injection | 679 tests across 24 files; runs entirely on Python stdlib + project deps |
| Logging | `logging` stdlib + `RotatingFileHandler` (5 MB × 3, 15 MB cap per file) at [server.py:112-117](../server.py); [scheduler.py:58-63](../scheduler.py) | English-only; UTF-8; `write_through=True` to bypass Windows buffering |
| Tunnel | [cloudflared.yml](../cloudflared.yml) template (not active in production) | Reserved for future remote-access scenarios |

---

## 4. System Components

The 21 modules in `modules/` plus 4 process entry points group into 6 layers. Each module is named exactly once below.

### Layer A — Entry / Transport (4 entry points)

| Entry point | Purpose |
|---|---|
| [server.py](../server.py) | MCP server (FastMCP, STDIO); hosts 36 tools; root logger setup; per-request OHLCV RAM cache |
| [scheduler.py](../scheduler.py) | Standalone scheduler process; runs 7 jobs; runs migration 002 on start; ensures TimesFM at boot |
| [start_with_timesfm.py](../start_with_timesfm.py) | Combined launcher; starts the TimesFM subprocess and the MCP server together |
| [scripts/bootstrap.py](../scripts/bootstrap.py) | One-shot data bootstrap CLI; idempotent; populates 1100 d price + 100 d FF + initial signals for fresh machines |

### Layer B — Domain Logic (6 modules)

These modules encode the trading-decision logic. They take rows from the database, apply formulas, and return structured signals.

| Module | Domain |
|---|---|
| [modules/analyst.py](../modules/analyst.py) | RSI(14) + MACD(12,26,9) computation; 2-layer cache; `compute_signals(force=, persist=)` |
| [modules/foreign_flow.py](../modules/foreign_flow.py) | Khối ngoại signals; 5-enum labels; `room_pct`, `foreign_pct`, `relative_mag` enhanced metrics |
| [modules/volume_confirm.py](../modules/volume_confirm.py) | Volume-vs-20d-avg classification; 5-enum labels; reads OHLCV from `price_history` (no API fetch) |
| [modules/predictor.py](../modules/predictor.py) | TimesFM HTTP client; auto-backfill on insufficient history; graceful degradation on service down |
| [modules/scoring.py](../modules/scoring.py) | Composite score 0-100 (RSI 25 + MACD 15 + Pred 20 + FF 15 + Vol 10 + Alignment 15); R:R; conviction adjustments; SHORT gate |
| [modules/conflicts.py](../modules/conflicts.py) | 13 per-symbol conflict rules + 1 cross-agent disagreement rule |

### Layer C — Pipeline & Orchestration (4 modules)

| Module | Role |
|---|---|
| [modules/eod_job.py](../modules/eod_job.py) | **Single source of truth for EOD logic.** Gap-fill (7 d floor / 90 d cap); pipeline-then-sequential fetch; retry loop; signal compute; FF; volume; predictions |
| [modules/onboarding.py](../modules/onboarding.py) | `onboard_symbol(symbol, source, force=, include_predictions=)`; shared by `add_to_watchlist` MCP tool and `bootstrap.py` CLI |
| [modules/orchestration.py](../modules/orchestration.py) | Sprint 7 batch allocation + CHECK 1 merge for the dashboard agent |
| [modules/news.py](../modules/news.py) | News crawl from cafef/vietstock/vneconomy; 4-phase approach; URL dedup via DB; retention policy |

### Layer D — External Adapters (3 modules)

| Module | External system |
|---|---|
| [modules/fetcher.py](../modules/fetcher.py) | vnstock_data wrappers (Quote, Trading, Insights, foreign_trade); defensive empty-DataFrame handling for vnstock_data v3.0.1 quirks |
| [modules/alerter.py](../modules/alerter.py) | Telegram Bot API via httpx; 4096-char auto-truncate |
| [modules/timesfm_launcher.py](../modules/timesfm_launcher.py) | TimesFM subprocess management: `is_timesfm_running()` health probe, `start_timesfm()` spawn, `ensure_timesfm_running()` check-and-spawn |

### Layer E — Persistence (4 modules)

| Module | Role |
|---|---|
| [modules/auth.py](../modules/auth.py) | Vnstock register; PostgreSQL connection factory with TCP keepalives; `init_db()` runs all migrations |
| [modules/storage.py](../modules/storage.py) | `upsert_price_history`, `fetch_ohlcv`, `query_db` (SELECT-only with verb blacklist), `get_existing_price_dates` |
| [modules/watchlist.py](../modules/watchlist.py) | CRUD over `watchlist.json`; `special_interest` subset invariant + soft cap of 5 |
| [modules/si_cache.py](../modules/si_cache.py) | 24 h TTL file cache for Special Interest deep-dive bundles (`.cache/special_interest_<SYM>.json`) |

### Layer F — Validation / Cleaning / Filters / Calendar (4 modules)

| Module | Role |
|---|---|
| [modules/validation.py](../modules/validation.py) | Sprint 7 per-rule validators (enum, numeric range, positive, forecast length); returns issue list |
| [modules/cleaning.py](../modules/cleaning.py) | Sprint 7 CHECK 2/3 fixes (clamp/null/truncate/recompute); CHECK 4 date consensus |
| [modules/news_filter.py](../modules/news_filter.py) | Sprint 7 v2 Step 5: Pass 1 recency expansion (48 h → 72 h → 7 d), Pass 2 source diversity (max 4/source) |
| [modules/holiday.py](../modules/holiday.py) | `is_trading_day()`, `get_trading_days()`, `get_upcoming_holidays()` reading [holidays.json](../holidays.json) |

### Renderer package (Sprint 5b.5, separate from `modules/`)

| File | Role |
|---|---|
| [renderers/template.html](../renderers/template.html) | Fixed 878-line HTML template with `/*<<KEY>>*/` placeholders |
| [renderers/render_html.py](../renderers/render_html.py) | `load_template / validate_data / inject_data / write_outputs / render` pure functions |
| [renderers/SCHEMA.md](../renderers/SCHEMA.md) | Per-field reference for the 10 required data keys |
| [renderers/_build_template.py](../renderers/_build_template.py) | One-shot utility to rebuild `template.html` from a known-good rendered dashboard |

**Module-roster invariant:** all 21 files under `modules/*.py` are accounted for in Layers B–F above (6+4+3+4+4 = 21). No orphans.

---

## 5. Data Architecture

### 5.1 Data Model — 8 PostgreSQL tables

DB `vnstock_mcp`, owner `vnstock`. All tables include `OWNER TO vnstock` in their migration ([CLAUDE.md §3.8](../CLAUDE.md)).

| Table | Migration | Primary cols | Purpose |
|---|---|---|---|
| `price_history` | [001_init.sql](../migrations/001_init.sql) | `(symbol, time)`, OHLCV, source, created_at | Daily OHLCV for every watchlist symbol; ~3 yrs of history per symbol |
| `fetch_log` | [001_init.sql](../migrations/001_init.sql) | id, symbol, fetched_at, status, rows_inserted, error_message, source, duration_ms | Audit trail of every vnstock fetch attempt |
| `scheduler_run` | [002_scheduler.sql](../migrations/002_scheduler.sql) | id, run_at, triggered_by, symbols_total/success/failed, duration_ms, status | One row per `run_eod_job()` invocation |
| `signals` | [003_signals.sql](../migrations/003_signals.sql) | UNIQUE(symbol, signal_date, indicator), value, signal_label | RSI/MACD outputs; one row per (symbol, date, indicator) |
| `news_articles` | [004_news.sql](../migrations/004_news.sql) | UNIQUE(url), symbol, title, source_site, published_at, summary, content | Crawler output with URL dedup |
| `predictions` | [005_predictions.sql](../migrations/005_predictions.sql) | symbol, prediction_date, target_date, horizon_day, predicted_close, q10/q50/q90, direction, confidence | TimesFM forecasts; one row per horizon day |
| `foreign_flow` | [006_foreign_flow.sql](../migrations/006_foreign_flow.sql) | symbol, flow_date, buy/sell/net volume+value, room_pct, foreign_pct, relative_mag, signal_label, streak_days | Khối ngoại daily series + enhanced metrics |
| `volume_signals` | [007_volume_signals.sql](../migrations/007_volume_signals.sql) | symbol, signal_date, volume, close, price_change_pct, avg_volume_20d/10d, volume_ratio_20d/10d, signal_label, streak_days | Volume confirmation 5-enum series |

### 5.2 The "two state files outside Postgres" rule

Only two pieces of state live outside PostgreSQL:

- **[watchlist.json](../watchlist.json)** — config-shaped: `{ symbols: [...], special_interest: [subset], source: "VCI", updated_at }`. Hand-editable, version-controllable, easy to back up. Soft cap of 5 on `special_interest` ([CLAUDE.md §6](../CLAUDE.md)).
- **`.cache/special_interest_<SYM>.json`** — 24 h TTL file cache for Special Interest deep-dive bundles (fundamental + related news). On-disk because Claude is the producer (via WebSearch + API), and the cache must survive MCP server restarts.

Everything else — including all market data — is in Postgres.

### 5.3 Data Flow

```
   ┌──────────────────────────────────────────────────────────────────┐
   │                       DAILY (15:00 ICT, Mon-Fri)                 │
   ├──────────────────────────────────────────────────────────────────┤
   │  scheduler.py                                                    │
   │    ├─ scheduled_warmup       (14:55) → DB ping, TimesFM probe   │
   │    ├─ scheduled_eod          (15:00) ──┐                        │
   │    │                                    ├─ run_eod_job()        │
   │    │                                    │   ├─ gap-fill 7-90 d  │
   │    │                                    │   ├─ pipeline fetch   │
   │    │                                    │   ├─ sequential retry │
   │    │                                    │   ├─ compute signals  │
   │    │                                    │   ├─ foreign flow     │
   │    │                                    │   ├─ volume signals   │
   │    │                                    │   └─ TimesFM predict  │
   │    ├─ scheduled_news_crawl   (15:02) → news_articles            │
   │    └─ scheduled_prediction   (15:05) → predictions (backup)     │
   │                                                                  │
   │             vnstock APIs ──► fetcher ──► storage ──► PostgreSQL │
   └──────────────────────────────────────────────────────────────────┘

   ┌──────────────────────────────────────────────────────────────────┐
   │                      ON-DEMAND (Claude session)                  │
   ├──────────────────────────────────────────────────────────────────┤
   │  Claude Desktop                                                  │
   │    │                                                             │
   │    ▼  STDIO                                                      │
   │  server.py  ──── PostgreSQL  (read-only via storage / analyst)   │
   │    │                                                             │
   │    ├─ get_dashboard_bundle / rank_watchlist                      │
   │    ├─ select_news_for_dashboard                                  │
   │    ├─ compute_trade_setup_metrics                                │
   │    └─ render_dashboard(data, output_path)                        │
   │                       │                                          │
   │                       ▼                                          │
   │           renderers/render_html.py                               │
   │                       │                                          │
   │                       ▼                                          │
   │           .dashboards/aimts_dashboard_YYYYMMDD.html              │
   │           + .dashboards/json/<stem>.json                         │
   │                       │                                          │
   │                       ▼                                          │
   │           user reviews → calls send_telegram(message)            │
   │                       │                                          │
   │                       ▼                                          │
   │                Telegram Bot API                                  │
   └──────────────────────────────────────────────────────────────────┘
```

---

## 6. MCP Tool Surface

This section replaces "API Design" because AIMTS has no REST API. The MCP tool surface — 36 tools registered via `@mcp.tool()` in [server.py](../server.py) — is the only programmatic boundary into the system. FastMCP auto-derives JSON Schema from Python type hints.

**Transport:** STDIO (stdin/stdout JSON-RPC). No HTTP, no auth — single-user, single-machine.

**Tool catalogue** (matches [CLAUDE.md §5](../CLAUDE.md)):

| Sprint group | Count | Tools |
|---|---|---|
| S1 — Core fetch | 7 | `fetch_price_history`, `fetch_company_info`, `fetch_financial_report`, `fetch_price_board`, `get_latest_fetch`, `get_cache_status`, `query_db` |
| S2 — Watchlist + automation | 6 | `add_to_watchlist`, `remove_from_watchlist`, `add_to_special_interest`, `remove_from_special_interest`, `trigger_eod_fetch`, `get_scheduler_status` |
| S3 — Analysis | 5 | `get_signals`, `analyze_symbol`, `clear_analyst_cache`, `get_ohlcv`, `clear_ohlcv_cache` |
| S4a — News | 3 | `trigger_news_crawl`, `get_news`, `search_news` |
| S4b — Telegram | 1 | `send_telegram` |
| S5a — Predictions | 2 | `predict_symbol`, `get_predictions` |
| S6a — Foreign flow | 2 | `get_foreign_flow`, `fetch_foreign_flow_history` |
| S6b — Volume | 2 | `get_volume_signals`, `compute_volume_history` |
| S7 — Calc offload | 5 | `get_dashboard_bundle`, `rank_watchlist`, `select_news_for_dashboard`, `compute_trade_setup_metrics`, `compute_score_only` |
| S5b.5 — Render + SI cache | 3 | `render_dashboard`, `get_special_interest_cache`, `save_special_interest_cache` |
| **Total** | **36** | (verified: count of `^@mcp\.tool` in `server.py` = 36) |

**Auth & authorization:** None at the MCP boundary. The MCP server inherits the trust boundary of the OS user that launched Claude Desktop. There is no multi-user concept and no API key on the MCP boundary itself. Vnstock and Telegram have their own tokens loaded from `.env`.

---

## 7. Non-Functional Requirements Coverage

This is the most useful section of the document. Every NFR below is extracted from the live code with a precise file:line citation.

### NFR-001 — Cache TTLs balance freshness against API load

| Cache | Default | Source |
|---|---|---|
| OHLCV RAM cache (`server.py` per-session) | 60 min | [config.py:33](../config.py) `ohlcv_cache_ttl_minutes: int = 60` |
| Analyst price RAM cache (analyst module) | 60 min | [config.py:34](../config.py) `price_cache_ttl_minutes: int = 60` |
| News article cache | 120 min | [config.py:45](../config.py) `news_cache_ttl_minutes: int = 120` |
| Special Interest deep-dive bundle | 24 h (configurable per call) | [modules/si_cache.py:30](../modules/si_cache.py) `DEFAULT_TTL_HOURS = 24.0` |

**Validation:** A tool call after the TTL re-fetches; before the TTL it returns the cached value. Verified by `tests/test_sprint3_cache.py` (38 tests) and `tests/test_si_cache.py` (11 tests).

### NFR-002 — Vnstock fetch retry envelope

**Requirement:** Recover from transient API flakiness without manual intervention.

**Solution:** `_fetch_one()` at [modules/eod_job.py:671-713](../modules/eod_job.py) attempts each symbol up to **3 times** with backoff `[5, 10, 20]` seconds. Combined with the pipeline-then-sequential strategy at [modules/eod_job.py:124-143](../modules/eod_job.py): a parallel pipeline call is tried first; failed symbols fall back to the sequential retry loop.

**Validation:** `tests/test_retry_warmup.py` (16 tests) exercise the retry path.

### NFR-003 — Trading-day gap-fill envelope

**Requirement:** Tolerate scheduler outages of up to 90 days.

**Solution:** `_detect_gaps()` + `_fill_gaps()` at [modules/eod_job.py:322-472](../modules/eod_job.py). Constants at [modules/eod_job.py:29-31](../modules/eod_job.py): `GAP_LOOKBACK_DAYS = 7` (foreign-flow lookback for publish-delay handling), `GAP_MIN_LOOKBACK_DAYS = 7` (price floor), `GAP_MAX_BACKFILL_DAYS = 90` (price cap). Gap-fill runs at the start of every EOD job.

**Validation:** `tests/test_gap_fill.py` (24 tests).

### NFR-004 — HTTP timeouts on external services

| Service | Timeout | Source |
|---|---|---|
| TimesFM `/health` probe | 5 s | [modules/predictor.py:38](../modules/predictor.py) hard-coded `timeout=5` |
| TimesFM `/predict` | 30 s | [config.py:58](../config.py) `timesfm_request_timeout: int = 30`; consumed at [modules/predictor.py:108](../modules/predictor.py) |
| Telegram `sendMessage` | 30 s | [modules/alerter.py:14](../modules/alerter.py) `HTTPX_TIMEOUT = 30` |
| Vnstock | (library-default; vnstock_data manages internally) | n/a |

### NFR-005 — Scheduler misfire grace times

If APScheduler fires late (system was asleep, DST change, etc.), how long after the scheduled fire time will it still execute?

| Job | misfire_grace_time | Source |
|---|---|---|
| `cache_clear` | 3600 s (1 h) | [scheduler.py:331](../scheduler.py) |
| `warmup` | 120 s | [scheduler.py:352](../scheduler.py) |
| `eod_fetch` | 3600 s | [scheduler.py:367](../scheduler.py) |
| `news_crawl` | 3600 s | [scheduler.py:382](../scheduler.py) |
| `prediction` | 3600 s | [scheduler.py:398](../scheduler.py) |
| `db_keepalive` | 60 s | [scheduler.py:410](../scheduler.py) |
| `timesfm_keepalive` | 60 s | [scheduler.py:425](../scheduler.py) |

**Rationale** ([CLAUDE.md §13 Sprint 3 history](../CLAUDE.md)): the EOD job's grace was raised to 3600 s after a missed run on 2026-04-03 caused by a scheduler restart at 14:58. Warmup is short (120 s) because it's only useful in the 5-minute window before EOD; cleanup-style jobs are short (60 s) because skipping them is cheaper than running them late.

### NFR-006 — Connection-keepalive intervals

| Channel | Interval | Source |
|---|---|---|
| DB keepalive (`SELECT 1`) | 30 min | [config.py:41](../config.py) `db_keepalive_interval_minutes: int = 30` |
| DB TCP keepalive (kernel-level) | idle 60 s, retry 10 s, drop after 5 fails (~110 s) | [modules/auth.py:48-51](../modules/auth.py) |
| TimesFM keepalive (`/health` + respawn) | 15 min, all week | [config.py:62](../config.py) `timesfm_keepalive_interval_minutes: int = 15` |

### NFR-007 — Data retention

| Data | Policy | Source |
|---|---|---|
| News articles | Auto-prune > N days | [config.py:47](../config.py) `news_retention_days: int = 30` |
| Special Interest deep-dive cache | 24 h TTL | [modules/si_cache.py:30](../modules/si_cache.py) |
| `price_history` / `signals` / `predictions` / `foreign_flow` / `volume_signals` | Unbounded — no pruning policy | (no code) |
| `fetch_log` / `scheduler_run` | Unbounded — no pruning policy | (no code) |

The unbounded tables are flagged in §13 (Open Issues). At current watchlist size (32 symbols × ~250 trading days/year × 5 indicators) growth is small (tens of MB/year), but the policy gap should be closed before any watchlist expansion.

### NFR-008 — Logging

| Property | Value | Source |
|---|---|---|
| Format | `%(asctime)s [%(levelname)s] %(name)s: %(message)s` | [server.py:102](../server.py); [scheduler.py:45](../scheduler.py) |
| File handler | RotatingFileHandler, 5 MB × 3 backups (15 MB cap per logger) | [server.py:112-117](../server.py); [scheduler.py:58-63](../scheduler.py) |
| stderr handler | Yes (Claude Desktop captures it) | [server.py:108-110](../server.py); [scheduler.py:53-55](../scheduler.py) |
| Encoding | UTF-8, `write_through=True`, `line_buffering=True` | [server.py:67-71](../server.py); [scheduler.py:33-35](../scheduler.py) |
| Log files | `logs/mcp-server.log`, `logs/scheduler.log`, `logs/bootstrap.log`, `logs/timesfm.log` | n/a |

### NFR-009 — Concurrency model

**Single-threaded inside each process.**

- `server.py` — FastMCP serves one MCP request at a time over STDIO. No async event loop in MCP tools (httpx is used synchronously). PostgreSQL connection per call (no pool — see §12.5 trade-off).
- `scheduler.py` — `BlockingScheduler` runs jobs one at a time. APScheduler's executor is a single-thread pool by default; we never opted into the threadpool executor.
- `timesfm-service` — Uvicorn single worker; one inference at a time.

The only "parallelism" in the system is `vnstock_pipeline.history()` inside the EOD job, which fans out fetches across the network on Gold tier ([modules/eod_job.py:622-642](../modules/eod_job.py)). Per-symbol retries after that are sequential.

### NFR-010 — Python version + encoding constraint

**Requirement:** Python ≥ 3.14 (driven by `vnstock_news` v2.2 + scipy ≥ 1.16). Windows CP1252 must not break Vietnamese-character flow.

**Solution:** Use the project venv at `C:\Users\Tung Manh Do\.venv` (Python 3.14.4). Reconfigure stdio to UTF-8 with `write_through=True` to escape Windows buffering ([server.py:67-71](../server.py); [scheduler.py:33-35](../scheduler.py)). Keep all log strings English-only ([CLAUDE.md §3.2](../CLAUDE.md)) — this is a discipline rule, not enforceable at runtime.

---

## 8. Reliability & Availability

### 8.1 Failure modes and responses

| Failure | Behaviour | Recovery |
|---|---|---|
| Vnstock API transient error | `_fetch_one` retries 3× with 5/10/20 s backoff | Auto |
| Vnstock API persistent error (e.g. ticker delisted) | Symbol marked failed in `fetch_log`; EOD continues with rest of watchlist | Manual: review logs, drop symbol if delisted |
| Scheduler missed fire (system asleep at 15:00) | `misfire_grace_time=3600` s catches up if run within 1 h | Auto (within window) |
| TimesFM service down | `httpx.ConnectError` → `predict_*` returns `{"status": "unreachable"}`; EOD job logs warning and continues ([modules/predictor.py:122-124](../modules/predictor.py)) | Auto: `timesfm_keepalive` job respawns subprocess every 15 min |
| TimesFM service crash | Subprocess dies; next `/health` probe fails; launcher respawns | Auto |
| DB connection drop | `psycopg2.connect()` per call; new TCP connection established | Auto (per-call) |
| Long DB outage | All MCP tools that touch DB return errors; scheduler jobs log + continue | Manual: restart Postgres |
| `watchlist.json` missing or malformed | `load_watchlist()` raises → `get_symbols()` propagates → caller handles | Manual: restore from git |
| `holidays.json` missing 2027 entries | Will be marked tentative until update | Manual: refresh after Bộ Nội vụ publishes 2027 nghị định ([CLAUDE.md §14](../CLAUDE.md)) |

### 8.2 What is NOT protected against

- **Hardware failure on the single Windows box** — no replication, no DR, no off-host backups. Documented in §13.
- **Postgres data corruption** — no automated backup; only the OS filesystem and any developer-initiated `pg_dump`.
- **Network outage at 15:00** — gap-fill on the next successful day catches us up, but there is no retry-during-the-day mechanism.

### 8.3 No SLA

AIMTS is an internal tool with a single user. There is no SLA, no on-call, no alert tier. The user discovers failures by opening Claude Desktop and noticing missing data. This is acceptable for the current threat model; flagged for the cloud move.

---

## 9. Integration Architecture

Four external boundaries:

### 9.1 Vnstock (vnstock_data v3.0.0 + vnstock_news v2.2.0)

**Purpose:** Source of all market data — OHLCV, financial reports, foreign trade, news.

**Implementation:**
- [modules/fetcher.py](../modules/fetcher.py) wraps `Quote`, `Trading`, `Insights`, and `foreign_trade` from `vnstock_data`. `source=` is mandatory on every call ([CLAUDE.md §3.6](../CLAUDE.md)).
- [modules/news.py](../modules/news.py) uses the `Crawler` class from `vnstock_news` (4-phase: metadata → date sort → URL dedup → fetch details).
- Vnstock's `register_user()` prints to stdout, which would corrupt MCP STDIO. [modules/auth.py:17-28](../modules/auth.py) wraps it in a `sys.stdout = sys.stderr` redirect with a `finally` restore.

**Authentication:** API key (`vnstock_api_key`) loaded from `.env`. Tier: Gold (`vnstock_pipeline` v2.0.1 requires Gold). No default in [config.py:15](../config.py) — boot fails fast if missing.

### 9.2 TimesFM microservice

**Purpose:** 5-day price forecast (with q10/q50/q90 quantiles, direction, confidence).

**Implementation:** [modules/predictor.py](../modules/predictor.py) is an httpx client to `localhost:8100`. Endpoints:

- `GET /health` — 5 s timeout, used by keepalive job and pre-prediction probe
- `POST /predict` — 30 s timeout (configurable), returns forecasts + quantiles

**Lifecycle:** [modules/timesfm_launcher.py](../modules/timesfm_launcher.py) handles subprocess management. The MCP server *does not* import TimesFM — heavy ML deps stay isolated. Both `scheduler.py` (warmup, prediction, keepalive jobs) and `start_with_timesfm.py` (combined launcher) use `ensure_timesfm_running()` for idempotent start.

**Failure mode:** Service down → `predict_*` returns `{"status": "unreachable"}`. EOD job logs warning and continues. Keepalive job respawns the subprocess every 15 min.

### 9.3 Telegram Bot API

**Purpose:** Manual outbound delivery channel for daily reports.

**Implementation:** [modules/alerter.py](../modules/alerter.py) — direct httpx POST to `https://api.telegram.org/bot{token}/sendMessage`. No SDK. Auto-truncates to 4096 characters (Telegram's hard limit) at [modules/alerter.py:35-39](../modules/alerter.py).

**Critical rule:** Telegram is **never** called from the EOD job or any scheduled job. The user reviews the dashboard in Claude Desktop and explicitly invokes `send_telegram(message)` (AD-06 — human in the loop).

**Authentication:** Bot token + chat ID from `.env`. `_check_telegram_config()` ([modules/alerter.py:21-32](../modules/alerter.py)) validates at every call — no boot-time hard failure if Telegram is disabled.

### 9.4 Cloudflared tunnel (template only)

**Status:** [cloudflared.yml](../cloudflared.yml) exists in the repo as a template. **Not active in production** — the MCP server uses STDIO, not HTTP, so a tunnel is unnecessary. Reserved for future remote-access scenarios (e.g. exposing TimesFM to a team).

---

## 10. Security (condensed)

The threat model is narrow: a single user, a single trusted machine, no end-user web surface.

### 10.1 What is covered

| Concern | Implementation |
|---|---|
| Secrets at rest | `.env` file (developer's machine only); pydantic-settings loader at [config.py:8-12](../config.py). No defaults for `vnstock_api_key` or `postgres_password` — boot fails if missing. |
| Hardcoded keys | Forbidden by CEO requirement ([CLAUDE.md §9](../CLAUDE.md)); verified by code review |
| SQL injection on `query_db` MCP tool | SELECT-only check + verb blacklist (`INSERT/UPDATE/DELETE/DROP/TRUNCATE/ALTER/CREATE`) at [modules/storage.py:224-241](../modules/storage.py). `cur.execute(sql)` runs Claude-supplied SQL only after the guard passes |
| Network surface | None — MCP uses STDIO; no listening ports except Postgres (localhost) and TimesFM (localhost) |
| Telegram token validation | Per-call check in `_check_telegram_config()` at [modules/alerter.py:21-32](../modules/alerter.py); not boot-time |
| Encrypted in transit (vnstock, Telegram) | HTTPS by default via httpx; TimesFM is loopback HTTP (no TLS, acceptable on a single host) |

### 10.2 What is NOT covered

- **No multi-user auth** — anyone with file access on the host can read `.env` and impersonate the bot.
- **No DB-at-rest encryption** — `vnstock_mcp` Postgres uses default (unencrypted) cluster.
- **No audit log of MCP tool calls** — only `fetch_log` and `scheduler_run`. In a single-user model this is moot, but it would matter if access broadens.
- **No `query_db` parameterization** — the SELECT-only verb-blacklist guard protects against destructive SQL but a deeply-malicious SELECT (e.g. `SELECT pg_sleep(99)`) would still execute. Acceptable because the only caller is Claude, supervised by the user.

### 10.3 Cloud move

If AIMTS ever moves off the single Windows box (e.g. into Docker on a shared server), this section needs to grow: TLS on the TimesFM channel, MFA on the host, encrypted-at-rest Postgres, real audit logs.

---

## 11. Deployment & Development (condensed)

### 11.1 Current deployment

- **Single Windows 11 host** (developer's office machine).
- **Python venv** at `C:\Users\Tung Manh Do\.venv` (Python 3.14.4) — system Python 3.10/3.13 ignored.
- **PostgreSQL 18** local installation, DB `vnstock_mcp`, user `vnstock`.
- **Claude Desktop** auto-starts `server.py` on session open. `claude_desktop_config.json` at `%APPDATA%\Claude\` ([CLAUDE.md §2](../CLAUDE.md)).
- **`scheduler.py`** is a separately-launched terminal process, expected to run continuously.
- **TimesFM service** can be launched standalone (`python timesfm-service/main.py`) or auto-started via [start_with_timesfm.py](../start_with_timesfm.py).
- **Bootstrap:** [scripts/bootstrap.py](../scripts/bootstrap.py) runs once on a fresh machine to populate `price_history` (~1100 d), `foreign_flow` (~100 d), and initial signals.

### 11.2 Development workflow

- **Branch strategy** ([CLAUDE.md §14](../CLAUDE.md)): `main` is live; `develop` is staging; `feature/*` for tasks; `hotfix/*` for emergencies.
- **Tests:** `pytest tests/ -v` — 679 tests across 24 files. No coverage tool wired (Sprint 5b plans to add one).
- **Pre-delivery checklist** in [CLAUDE.md §17](../CLAUDE.md) — 18 items including stdout-sacred check, English-log check, monkeypatch-target check.
- **CI/CD:** none yet. Sprint 5b deliverables include GitHub Actions for the test suite.

### 11.3 Deployment limitations

- No Dockerfile. A future maintainer must replicate Python 3.14.4 + Postgres 18 + venv setup manually.
- No infrastructure-as-code; no Terraform; no Ansible.
- No staging environment — `develop` runs on the same host as `main`.

These are all addressed in Sprint 5b (Docker + CI). Until then, the README's "fresh machine setup" guide is the source of truth.

---

## 12. Trade-offs & Decision Log

The 6 most consequential decisions in the codebase:

### 12.1 Dual process (server + scheduler) vs single monolithic process

- ✓ **Gain:** crash isolation; scheduler keeps running when Claude closes; can restart server without losing scheduled state
- ✗ **Lose:** must coordinate state via DB and `watchlist.json` (no in-memory shared state); two log files to monitor
- **Why:** Claude Desktop owns the MCP server's lifecycle. Without splitting, closing Claude would skip the 15:00 EOD fetch.

### 12.2 MCP STDIO vs MCP HTTP

- ✓ **Gain:** zero auth surface; works out-of-the-box with Claude Desktop config; no firewall/tunnel needed
- ✗ **Lose:** stdout corruption is a process-killer (AD-01); single-client only; can't expose tools remotely
- **Why:** Claude Desktop's STDIO transport was the path of least resistance, and remote access wasn't a Sprint-1 goal.

### 12.3 Server-side render vs Claude-emitted HTML (Sprint 5b.5)

- ✓ **Gain:** ~23 K output tokens saved per dashboard run; UI fixes don't require prompt edits; deterministic output
- ✗ **Lose:** template drift risk (mitigated by `tests/test_renderer.py::test_template_built_from_known_good`); rebuild requires running `renderers/_build_template.py` against a reference HTML
- **Why:** prompt v2/v4 were emitting ~88 KB of inline HTML *plus* a redundant code-block echo. The split reclaimed the tokens for higher-value reasoning.

### 12.4 Sequential per-symbol retry vs parallel ThreadPool

- ✓ **Gain (sequential):** simpler; respects vnstock rate limits; logs are linear
- ✗ **Lose (sequential):** EOD job duration scales linearly with watchlist size — 32 symbols × ~5 s/call ≈ 2-3 minutes worst case
- **Why:** the pipeline call ([modules/eod_job.py:622-642](../modules/eod_job.py)) already provides parallelism for the happy path. Falling back sequentially keeps the retry slow-and-careful — vnstock Gold's per-IP rate limits are not published, and "be a good citizen" wins.

### 12.5 PostgreSQL vs SQLite

- ✓ **Gain (Postgres):** safe concurrent access from `server.py` + `scheduler.py` without explicit locking; rich types; `RealDictCursor` ergonomic
- ✗ **Lose (Postgres):** heavier install footprint; Postgres 18 service must run on the host
- **Why:** SQLite's file-locking model gets fragile when two long-running Python processes are both writing. Postgres is the standard tool; the cost is a one-time install.

### 12.6 File cache for Special Interest vs Redis

- ✓ **Gain (file):** zero extra infrastructure; survives MCP server restarts; trivially debuggable (cat the JSON)
- ✗ **Lose (file):** no inter-machine sharing; manual TTL management; no atomicity beyond OS rename
- **Why:** the cache is per-symbol per-day and accessed at most once per dashboard run. A Redis deployment for what is effectively a daily dictionary lookup would be absurd.

---

## 13. Open Issues & Risks

| # | Issue | Severity | Mitigation Path |
|---|---|---|---|
| 1 | **Single-implementer (Tùng)** | High | Hire/train a second developer; this document is part of that prep |
| 2 | **Single-machine deployment, no DR** | Medium | Sprint 5b Docker + CI; later, off-host backups |
| 3 | **Unbounded retention** on `price_history` / `signals` / `predictions` / `foreign_flow` / `volume_signals` / `fetch_log` / `scheduler_run` | Low (today) → Medium (after watchlist expansion) | Add a retention job, e.g. delete signals/predictions older than 2 yrs |
| 4 | **No metrics / alerting** | Medium | Add a heartbeat row + an external watchdog (e.g. cron on a second machine pinging the host) |
| 5 | **No Dockerfile / CI** | Medium | Sprint 5b primary deliverable |
| 6 | **Cloudflared tunnel template never validated** | Low | Validate when remote access becomes a real requirement |
| 7 | **`holidays.json` 2027 entries are tentative** | Low | Refresh after Bộ Nội vụ publishes 2027 nghị định (~Q4 2026) ([CLAUDE.md §14](../CLAUDE.md)) |
| 8 | **`query_db` lets Claude run arbitrary SELECT** | Low (single-user) | Acceptable today; add per-tool auth if multi-user emerges |

---

## 14. Future Considerations

These are tracked in [CLAUDE.md §13](../CLAUDE.md) and will each get their own `tech-spec` document when scoped:

- **Sprint 5b — Docker + CI.** Containerize the three processes (server, scheduler, timesfm-service); add `docker-compose` for local dev; add GitHub Actions running the pytest suite on every push to `develop`. Goal: rebuild a working AIMTS on a clean machine in under 30 minutes.
- **Sprint 6c — Make it complete.** Intraday OHLCV (1m/5m/15m bars), USD/VND FX rates, macro indicators (Vietnam CPI, GDP, policy rate), and a polished README. Likely needs a second `vnstock_data` API surface and a new migration for intraday tables.

Both are *forward-looking* and intentionally not detailed in this retrospective architecture document.

---

## 15. Approval & Sign-off

**Review Status:**
- [ ] Developer (Tùng) — sanity check
- [ ] CEO (Vũ Quang Thụy) — exec summary review
- [ ] Future second developer — onboarding feedback (when hired)

---

## 16. Revision History

| Version | Date | Author | Changes |
|---|---|---|---|
| 1.0 | 2026-04-28 | Đỗ Mạnh Tùng | Initial retrospective architecture document, written via BMAD `/bmad:architecture` workflow against the v0.8.5-dev codebase. |

---

*This document was produced by BMAD Method v6 — Phase 3 (Solutioning), retrospectively against an already-implemented system. To extend: open `/bmad:tech-spec` per upcoming sprint (5b Docker+CI, 6c intraday/FX/macro).*
