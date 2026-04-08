# AI MCP Trading System (AIMTS)

> Automated stock data pipeline for the Vietnamese market — built on MCP (Model Context Protocol), integrated with Vnstock Gold API, PostgreSQL + TimescaleDB, and Claude Desktop.

**Project:** AI MCP Trading System | **Owner:** ATG
**Developer:** Tùng (Do Manh Tung) | **CEO / Stakeholder:** Vũ Quang Thụy (ATG)
**Repository:** https://github.com/domtung11/vnstock-mcp (Private)
**Current version:** v0.3.1 (Sprint 3 + config improvements) | **Status:** Active development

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

1. **15:00 ICT every trading day** — `scheduler.py` automatically fetches EOD price data for all watchlist symbols, computes RSI and MACD signals, and stores everything in PostgreSQL. Holidays and weekends are skipped automatically.
2. **After 15:00** — the analyst opens Claude Desktop, runs a prompt, and Claude synthesizes insights from the database into a structured report.
3. **One command** — the analyst reviews and instructs Claude to push the report to a Telegram group via `send_telegram` MCP tool *(Sprint 4, planned)*.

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
│   Job 4: every 30 min       → DB keepalive ping (SELECT 1)      │
│                                                                 │
│   ┌──────────────┐   ┌──────────────┐   ┌──────────────────┐   │
│   │  Vnstock API │   │ analyst.py   │   │  news crawler    │   │
│   │  EOD prices  │──▶│ RSI + MACD   │   │  vnstock_news    │   │
│   │  (Sprint 1)  │   │  (Sprint 3)  │   │  (Sprint 4)      │   │
│   └──────────────┘   └──────────────┘   └──────────────────┘   │
│          │                   │                    │             │
│          └───────────────────┴────────────────────┘            │
│                              │                                  │
│                              ▼                                  │
│                    ┌──────────────────┐                         │
│                    │   PostgreSQL     │                         │
│                    │ price · signals  │                         │
│                    │ logs · scheduler │                         │
│                    └──────────────────┘                         │
└─────────────────────────────────────────────────────────────────┘
                              │
              ┌───────────────┘  (after 15:00)
              ▼
┌─────────────────────────────────────────────────────────────────┐
│                 USER + CLAUDE DESKTOP                           │
│                                                                 │
│   Analyst ──▶ Claude Desktop ──▶ Reads from PostgreSQL          │
│                    │                                            │
│                    ▼                                            │
│             Synthesized report                                  │
│                    │                                            │
│             Analyst reviews ──▶ send_telegram tool (Sprint 4)   │
│                                        │                        │
│                                        ▼                        │
│                                  Telegram group                 │
└─────────────────────────────────────────────────────────────────┘
```

**Transport:** Claude Desktop connects to `server.py` via **MCP STDIO transport** — no network port required.

**Two independent processes:**
- `server.py` — launched automatically by Claude Desktop on startup
- `scheduler.py` — must be started separately in a dedicated terminal; shares only PostgreSQL and `watchlist.json` with `server.py`, never shares RAM

---

## 3. Sprint Roadmap

| Sprint | Theme | Goal | Status |
|--------|-------|------|--------|
| S1 | Prove it works | MCP server + 7 tools + PostgreSQL storage | ✅ Complete — v0.1.0 |
| S2 | Automate it | APScheduler EOD job at 15:00 ICT + watchlist CRUD + holiday awareness | ✅ Complete — v0.2.0 |
| S3 | Make it smart | RSI + MACD signals, OHLCV cache layer, configurable TTL/schedule | ✅ Complete — v0.3.1 |
| — | Dashboard | Artifact Dashboard system prompt + CLAUDE.md + expanded watchlist | ✅ Complete |
| S4 | Make it aware | News crawling (vnstock_news) + Telegram alerts | 📋 Planned — requires Python 3.11 upgrade first |
| S5 | Make it solid | Docker deployment, CI-enforced test coverage >80% | 📋 Planned |
| S6 | Make it complete | 20+ MCP tools, intraday data, FX rates, macro indicators | 📋 Planned |

---

## 4. Tech Stack

| Component | Technology | Version / Notes |
|-----------|-----------|-----------------|
| AI orchestration | Claude Desktop (MCP client) | Latest |
| MCP framework | FastMCP | Latest |
| Stock data (free) | vnstock | v3.5.0 |
| Stock data (Gold) | vnstock_data | v3.0.0 — Bronze+ tier, mandatory `source=` param |
| Pipeline (Gold) | vnstock_pipeline | v2.0.1 — Gold tier only |
| Database | PostgreSQL + TimescaleDB | v18 |
| Scheduler | APScheduler | 3.x |
| Language | Python | 3.10.6 (upgrade to 3.11 planned before Sprint 4) |
| Config management | pydantic-settings | Latest |
| Testing | pytest + pytest-cov | Latest |

---

## 5. Project Structure

```
vnstock-mcp/
│
├── server.py                  # FastMCP server — 16 MCP tools, STDIO transport
│                              # Hosts OHLCV RAM cache (TTL: OHLCV_CACHE_TTL_MINUTES)
│
├── scheduler.py               # Standalone APScheduler process — 4 scheduled jobs:
│                              #   cache_clear (09:00 ICT), warmup (14:55),
│                              #   eod_fetch (15:00), db_keepalive (every 30 min)
│
├── config.py                  # pydantic-settings — all config loaded from .env
│                              # No convenience properties — callers read settings directly
│
├── conftest.py                # pytest path fix for Windows (sys.path insert)
│
├── watchlist.json             # 18 tracked symbols: VCB, VNM, FPT, HPG, VIC, TCB,
│                              # MWG, BID, CTG, MBB, VPB, ACB, STB, HDB, VIB, MSB,
│                              # TCX, QCG
│
├── holidays.json              # Vietnam public holiday calendar (2025–2026)
│                              # ⚠️ Lunar holidays require manual annual update
│
├── requirements.txt           # Public package dependencies
├── requirements_sprint2.txt   # APScheduler + pytz dependencies
├── requirements-gold.txt      # Vnstock Gold sponsor package dependencies
├── cloudflared.yml            # Cloudflare tunnel config
├── .env.template              # Environment variable template — copy to .env and fill in
├── .env                       # ⚠️ NOT committed — contains real secrets
│
├── prompts/
│   └── dashboard_prompt.md    # Claude Desktop system prompt for HTML dashboard generation
│
├── migrations/
│   ├── 001_init.sql           # price_history + fetch_log tables
│   ├── 002_scheduler.sql      # scheduler_run table
│   └── 003_signals.sql        # signals table (RSI + MACD)
│
├── modules/
│   ├── __init__.py
│   ├── auth.py                # register_vnstock() + get_db_connection() + init_db()
│   │                          # + ping_db() (SELECT 1 keepalive)
│   │                          # + TCP keepalive params in psycopg2.connect()
│   │                          #   (keepalives=1, idle=60s, interval=10s, count=5)
│   │
│   ├── fetcher.py             # Vnstock API wrappers (price, company, financials, board)
│   │
│   ├── storage.py             # PostgreSQL upsert + read queries
│   │                          # + fetch_ohlcv(symbol, days) — used by get_ohlcv tool
│   │
│   ├── watchlist.py           # CRUD operations for watchlist.json
│   ├── holiday.py             # is_trading_day() — checks against holidays.json
│   │
│   ├── eod_job.py             # run_eod_job() — single source of truth for EOD logic
│   │                          # Retry logic: up to 3 attempts per symbol,
│   │                          # backoff: 5s → 10s → 20s
│   │
│   └── analyst.py             # RSI + MACD computation and DB storage
│                              # 2-layer RAM cache for price data (TTL: PRICE_CACHE_TTL_MINUTES)
│                              # PRICE_CACHE_TTL_SECONDS = price_cache_ttl_minutes * 60
│
└── tests/
    ├── test_sprint1.py        # Core MCP tools (Sprint 1)
    ├── test_sprint2.py        # Scheduler + watchlist + holiday logic
    ├── test_sprint2_v2.py     # EOD job integration
    ├── test_sprint3.py        # RSI/MACD signals computation
    ├── test_sprint3_cache.py  # OHLCV + analyst cache behaviour
    ├── test_clear_all_cache.py# Cache-clearing tools
    ├── test_retry_warmup.py   # Retry backoff + warmup job logic
    └── test_config.py         # Config loading and format validation (37 tests)
```

**Key design principle:** `eod_job.py` is the single source of truth for EOD fetch logic. Both `scheduler.py` (automated 15:00 job) and the `trigger_eod_fetch` MCP tool (manual trigger) call `run_eod_job()` — no duplicated logic.

**RAM cache architecture (3 layers):**
- `server.py` — OHLCV cache keyed by `{SYMBOL}_{days}`, TTL = `OHLCV_CACHE_TTL_MINUTES`
- `analyst.py` — price history cache per symbol, TTL = `PRICE_CACHE_TTL_MINUTES`
- PostgreSQL `signals` table — persistent DB-level stale check

`clear_ohlcv_cache` and `clear_analyst_cache` tools clear RAM only — PostgreSQL is never affected.

---

## 6. MCP Tools Reference

All 16 tools are accessible from Claude Desktop after server setup.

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

### Sprint 2 — Automation Tools (4 tools)

| Tool | Description |
|------|-------------|
| `add_to_watchlist(symbol)` | Add a symbol to `watchlist.json` |
| `remove_from_watchlist(symbol)` | Remove a symbol from `watchlist.json` |
| `trigger_eod_fetch(force)` | Manually trigger EOD fetch + signal computation for all watchlist symbols. `force=True` overrides trading calendar check |
| `get_scheduler_status(limit)` | Returns watchlist, last N scheduler runs, and upcoming public holidays (next 30 days) |

### Sprint 3 — Analysis & Cache Tools (5 tools)

| Tool | Description |
|------|-------------|
| `get_ohlcv(symbol, days)` | OHLCV price data for last N days, served from RAM cache (TTL 1h) or DB |
| `get_signals(symbol, days)` | RSI + MACD signals from the `signals` table for last N days |
| `analyze_symbol(symbol)` | Full snapshot: latest price + RSI + MACD. Computes on-the-fly if no signals in DB |
| `clear_ohlcv_cache(symbol)` | Clear OHLCV RAM cache — optionally per-symbol, or all entries if symbol is empty |
| `clear_analyst_cache()` | Clear analyst price RAM cache — forces fresh DB read on next `analyze_symbol` call |

---

## 7. Database Schema

### `price_history` *(TimescaleDB hypertable)*
Stores daily OHLCV data for all tracked symbols.

| Column | Type | Notes |
|--------|------|-------|
| `symbol` | VARCHAR(10) | Stock ticker |
| `time` | TIMESTAMPTZ | Trading date (TimescaleDB partition key) |
| `open` / `high` / `low` / `close` | NUMERIC(15,2) | Price in thousands VND |
| `volume` | BIGINT | |
| `source` | VARCHAR(20) | Data provider: `VCI`, `KBS`, `VND`… |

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

### `fetch_log`
Every fetch attempt logged here — symbol, data type, status (`success`/`failed`), row count, error message.

### `scheduler_run`
Every scheduler execution recorded — timestamp (ICT), triggered_by, symbols total/success/failed, duration_ms, status.

---

## 8. Prerequisites

Before setup, ensure you have:

- **Python 3.10.6** installed and on PATH
- **PostgreSQL v18** with **TimescaleDB extension** installed and running locally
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

### Step 2 — Create Python virtual environment

```powershell
python -m venv C:\Users\<YourUsername>\.venv
```

> The venv is created at the user root level, not inside the project folder. This matches the existing team setup.

Bootstrap pip (the venv created by `vnstock_installer` does not include pip by default):

```powershell
& "C:\Users\<YourUsername>\.venv\Scripts\python.exe" -m ensurepip --upgrade
```

### Step 3 — Install public dependencies

```powershell
& "C:\Users\<YourUsername>\.venv\Scripts\python.exe" -m pip install -r requirements.txt
```

### Step 4 — Install Vnstock Gold packages

The Gold packages are not on public PyPI. Install via the `vnstock_installer` GUI:

```powershell
& "C:\Users\<YourUsername>\.venv\Scripts\python.exe" -m pip install --extra-index-url https://vnstocks.com/api/simple vnstock_installer
& "C:\Users\<YourUsername>\.venv\Scripts\python.exe" -m vnstock_installer
```

Follow the GUI prompts. When complete, verify the Gold packages are installed:

```powershell
& "C:\Users\<YourUsername>\.venv\Scripts\python.exe" -m pip show vnstock_data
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
```

Grant table ownership to the `vnstock` user:

```sql
ALTER TABLE price_history OWNER TO vnstock;
ALTER TABLE fetch_log OWNER TO vnstock;
ALTER TABLE scheduler_run OWNER TO vnstock;
ALTER TABLE signals OWNER TO vnstock;
```

> ⚠️ Each migration file must include `ALTER TABLE ... OWNER TO vnstock`. If adding future migrations, follow this pattern.

### Step 7 — Configure Claude Desktop

Open the Claude Desktop config file in Notepad:

```powershell
notepad "$env:APPDATA\Claude\claude_desktop_config.json"
```

Set the content to (adjust username and path):

```json
{
  "mcpServers": {
    "vnstock": {
      "command": "C:\\Users\\<YourUsername>\\.venv\\Scripts\\python.exe",
      "args": ["C:\\Users\\<YourUsername>\\path\\to\\vnstock-mcp\\server.py"]
    }
  }
}
```

> ⚠️ Save as **UTF-8 without BOM** — use Notepad, never PowerShell `Out-File` (which adds a BOM character that breaks JSON parsing).

Restart Claude Desktop completely. The vnstock MCP tools should now appear.

### Step 8 — Verify the connection

In Claude Desktop, type:

```
Get cache status for VCB
```

If it returns a response (even "no data yet") without errors, the MCP connection is working correctly.

---

## 10. Configuration Reference

All configuration is loaded from `.env` via `config.py` (pydantic-settings). There are no hardcoded values and no convenience properties — callers read directly from the settings object.

```env
# ── Vnstock Gold API ──────────────────────────────────────────────────────────
VNSTOCK_API_KEY=your_gold_api_key_here

# ── PostgreSQL ────────────────────────────────────────────────────────────────
DB_HOST=localhost
DB_PORT=5432
DB_NAME=vnstock_mcp
DB_USER=vnstock
DB_PASSWORD=your_db_password_here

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
```

**How values are read in code:**

```python
# TTL conversion — done inline, not via property
OHLCV_CACHE_TTL_SECONDS = get_settings().ohlcv_cache_ttl_minutes * 60
PRICE_CACHE_TTL_SECONDS = get_settings().price_cache_ttl_minutes * 60

# Scheduler time parsing — done inline
hour, minute = int(settings.scheduler_eod_time.split(":")[0]), int(settings.scheduler_eod_time.split(":")[1])
```

---

## 11. Running the System

### MCP Server (`server.py`)

Launched **automatically** by Claude Desktop on startup. No manual action needed. Logs are written to:

```
%APPDATA%\Claude\logs\mcp-server-vnstock.log
```

### Scheduler (`scheduler.py`) — must be started manually

Open a dedicated PowerShell terminal and keep it running:

```powershell
& "C:\Users\<YourUsername>\.venv\Scripts\python.exe" "C:\path\to\vnstock-mcp\scheduler.py"
```

The scheduler runs **4 jobs**:

| Job | Schedule | Action |
|-----|----------|--------|
| `cache_clear` | 09:00 ICT, Mon–Fri | Clears analyst RSI/MACD RAM cache (stale from prior day) |
| `warmup` | 14:55 ICT, Mon–Fri | Pre-warms DB connection 5 minutes before EOD fetch |
| `eod_fetch` | 15:00 ICT, Mon–Fri | Fetches OHLCV for all watchlist symbols → upserts to DB → computes RSI/MACD → logs to `scheduler_run` |
| `db_keepalive` | Every 30 min, daily | Runs `SELECT 1` via `ping_db()` to keep TCP connection alive |

The scheduler skips Vietnamese public holidays automatically (from `holidays.json`). It also retries failed symbol fetches up to **3 times** with exponential backoff (5s → 10s → 20s).

To check last run results in Claude Desktop:

```
Get scheduler status
```

### Watchlist Management

Current watchlist (18 symbols): `VCB, VNM, FPT, HPG, VIC, TCB, MWG, BID, CTG, MBB, VPB, ACB, STB, HDB, VIB, MSB, TCX, QCG`

Manage via Claude Desktop:

```
Add VHM to my watchlist
Remove MSB from my watchlist
```

---

## 12. Daily Workflow

```
09:00 ICT  → scheduler clears analyst cache (stale from yesterday)

14:55 ICT  → scheduler warms up DB connection

15:00 ICT  → scheduler fires EOD fetch
               → fetches OHLCV for 18 symbols (~3–10 seconds)
               → computes RSI + MACD for each symbol
               → upserts to price_history + signals tables
               → logs run to scheduler_run

After 15:00 → Open Claude Desktop
              → Run:
                "Analyze all symbols in my watchlist and give me a summary report"
              → Claude reads from PostgreSQL, synthesizes insights
              → Review the report
              → [Sprint 4] Instruct Claude to push report to Telegram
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
```

---

## 13. Testing

Run the full test suite:

```powershell
& "C:\Users\<YourUsername>\.venv\Scripts\python.exe" -m pytest tests/ -v
```

Run with coverage report:

```powershell
& "C:\Users\<YourUsername>\.venv\Scripts\python.exe" -m pytest tests/ --cov=. --cov-report=term-missing
```

**Current test status:** 180 tests | Coverage: >80%

| Test file | Coverage area |
|-----------|---------------|
| `test_sprint1.py` | Core MCP tools, fetcher, storage |
| `test_sprint2.py` | Scheduler, watchlist, holiday logic |
| `test_sprint2_v2.py` | EOD job integration |
| `test_sprint3.py` | RSI/MACD computation, signals DB |
| `test_sprint3_cache.py` | OHLCV cache and analyst cache behaviour |
| `test_clear_all_cache.py` | Cache-clearing tool logic |
| `test_retry_warmup.py` | Retry backoff (3×) and warmup job logic |
| `test_config.py` | Config loading, HH:MM format, TTL conversion (37 tests) |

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
| **Python 3.10.6** | `vnstock_news` requires `scipy >= 1.16.0` which needs Python ≥ 3.11. Do not import `vnstock_news` until Python is upgraded. Upgrade is planned before Sprint 4. |
| **stdout is sacred** | Any `print()` to stdout corrupts the MCP JSON stream. All logging must use Python `logging` module (writes to stderr only). Third-party libraries that print to stdout (e.g. `register_user()`) must have stdout temporarily redirected to stderr before the call. |
| **English-only logs** | Windows CP1252 encoding crashes on Vietnamese characters in log output when running via STDIO transport. All `logger.*()` calls must use English text only. |
| **`source=` is mandatory** | All `vnstock_data` calls must include the `source=` parameter — enforced since `vnstock_data v2.1.0`. Code without it raises `NotSupportedError`. |
| **TCBS screener is broken** | Do not use the TCBS screener. Use `Insights().screener()` (VCI source) instead. |
| **Config file encoding** | `claude_desktop_config.json` must be UTF-8 **without BOM**. PowerShell `Out-File` adds a BOM → JSON parse error. Always use Notepad or `[System.IO.File]::WriteAllText()` with explicit UTF-8. |
| **No convenience properties in `config.py`** | All convenience properties have been removed. Code reads settings directly (e.g. `get_settings().ohlcv_cache_ttl_minutes * 60`). Do not re-add properties. |
| **`holidays.json` requires annual update** | Gregorian public holidays are pre-filled. Lunar calendar holidays (e.g. Tết) must be added manually each year. The current file covers 2025–2026. Add 2027 data before the year starts. |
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
| `v0.4.0` | Sprint 4 — News + Telegram | 📋 Planned |
| `v0.5.0` | Sprint 5 — Docker + full CI coverage | 📋 Planned |
| `v1.0.0` | Sprint 6 — Full product | 📋 Planned |

---

*Last updated: 2026-04-08 | v0.3.1 complete — Dashboard milestone done*
