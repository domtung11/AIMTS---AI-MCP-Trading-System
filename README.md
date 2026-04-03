# VnStock MCP — AI-Powered Vietnamese Stock Trading System

> Automated stock data pipeline for the Vietnamese market — built on MCP (Model Context Protocol), integrated with Vnstock Gold API, PostgreSQL, and Claude Desktop.

**Owner:** ATG | **Developer:** Tùng (Do Manh Tung) | **Stakeholder:** Vũ Quang Thùy (CEO, ATG)
**Current Sprint:** S3 complete (RSI + MACD signals) | **Status:** Active development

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
10. [Running the System](#10-running-the-system)
11. [Daily Workflow](#11-daily-workflow)
12. [Testing](#12-testing)
13. [Security Notes](#13-security-notes)
14. [Known Constraints](#14-known-constraints)
15. [Branch Strategy](#15-branch-strategy)

---

## 1. Project Overview

This system automates the full daily research cycle for Vietnamese stock market analysis:

1. **15:00 ICT every trading day** — `scheduler.py` automatically fetches EOD price data for all watchlist symbols, computes RSI and MACD signals, and stores everything in PostgreSQL.
2. **After 15:00** — the analyst opens Claude Desktop, runs a pre-written prompt, and Claude synthesizes insights from the database into a structured report.
3. **One command** — the analyst reviews the report, then instructs Claude to push it to the Telegram group via the `send_telegram` MCP tool *(Sprint 4)*.

**Result:** ~10 minutes of human intervention per day. Everything else is automated.

---

## 2. System Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                    AUTOMATED (scheduler.py)                     │
│                                                                 │
│   15:00 ICT Mon–Fri (skip VN public holidays)                   │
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
│                    │ news · logs      │                         │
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

---

## 3. Sprint Roadmap

| Sprint | Theme | Goal | Status |
|--------|-------|------|--------|
| S1 | Prove it works | MCP server + 7 tools + PostgreSQL storage | ✅ Complete |
| S2 | Automate it | APScheduler EOD job at 15:00 ICT + watchlist + holiday awareness | ✅ Complete |
| S3 | Make it smart | RSI + MACD signals computed and stored after each EOD fetch | ✅ Complete |
| S4 | Make it aware | News crawling (vnstock_news) + Telegram alerts | 📋 Planned |
| S5 | Make it solid | Docker deployment, test coverage >80% enforced in CI | 📋 Planned |
| S6 | Make it complete | 20+ MCP tools, intraday data, FX rates, macro indicators | 📋 Planned |

---

## 4. Tech Stack

| Component | Technology | Version |
|-----------|-----------|---------|
| AI orchestration | Claude Desktop (MCP client) | Latest |
| MCP framework | FastMCP | Latest |
| Stock data | Vnstock Gold API | v3.5.0 (free) + vnstock_data v3.0.0 (Gold) |
| Database | PostgreSQL + TimescaleDB | v18 |
| Scheduler | APScheduler | 3.x |
| Language | Python | 3.10.6 |
| Config management | pydantic-settings | Latest |
| Testing | pytest + pytest-cov | Latest |

---

## 5. Project Structure

```
vnstock-mcp/
│
├── server.py                  # FastMCP server — 13 MCP tools, STDIO transport
├── scheduler.py               # Standalone APScheduler process (fires at 15:00 ICT)
├── config.py                  # pydantic-settings — loads all config from .env
├── conftest.py                # pytest path fix for Windows
│
├── watchlist.json             # Tracked symbols: VCB, VNM, FPT, HPG, VIC, TCB, MWG
├── holidays.json              # Vietnam public holiday calendar (2025–2026)
│
├── requirements.txt           # Public package dependencies
├── requirements-gold.txt      # Vnstock Gold sponsor package dependencies
├── .env.template              # Environment variable template — copy to .env and fill in
├── .env                       # ⚠️ NOT committed — contains real secrets
│
├── migrations/
│   ├── 001_init.sql           # price_history + fetch_log tables
│   ├── 002_scheduler.sql      # scheduler_run table
│   └── 003_signals.sql        # signals table (RSI + MACD)
│
├── modules/
│   ├── __init__.py
│   ├── auth.py                # register_vnstock() + get_db_connection() + init_db()
│   ├── fetcher.py             # Vnstock API wrappers (price, company, financials, board)
│   ├── storage.py             # PostgreSQL upsert + read queries
│   ├── watchlist.py           # CRUD operations for watchlist.json
│   ├── holiday.py             # is_trading_day() — checks against holidays.json
│   ├── eod_job.py             # run_eod_job() — single source of truth for EOD logic
│   └── analyst.py             # RSI + MACD computation and DB storage
│
└── tests/
    ├── test_sprint1.py        # 26 tests — core MCP tools
    ├── test_sprint2.py        # 15 tests — scheduler + watchlist
    ├── test_sprint2_v2.py     # 17 tests — EOD job integration
    └── test_sprint3.py        # 24 tests — RSI/MACD signals
```

**Key design principle:** `eod_job.py` is the single source of truth for EOD fetch logic. Both `scheduler.py` (automated 15:00 job) and the `trigger_eod_fetch` MCP tool (manual trigger) call `run_eod_job()` from here — no duplicated logic.

---

## 6. MCP Tools Reference

All tools are accessible from Claude Desktop after server setup.

### Sprint 1 — Core Data Tools (7 tools)

| Tool | Description |
|------|-------------|
| `fetch_price_history(symbol, from_date, to_date, interval, source)` | Fetch OHLCV price history for a symbol |
| `fetch_company_info(symbol)` | Company overview — name, exchange, sector, industry |
| `fetch_financial_report(symbol, report_type, period_type)` | Balance sheet, income statement, or cash flow |
| `fetch_price_board(symbols)` | Real-time price board for a list of symbols |
| `get_latest_fetch(symbol, data_type)` | Check when a symbol was last fetched |
| `get_cache_status(symbol, data_type)` | Check cache freshness (intraday <4h, EOD <24h) |
| `query_db(sql)` | Read-only SQL query against PostgreSQL (max 1000 rows) |

### Sprint 2 — Automation Tools (4 tools)

| Tool | Description |
|------|-------------|
| `add_to_watchlist(symbol)` | Add a symbol to watchlist.json |
| `remove_from_watchlist(symbol)` | Remove a symbol from watchlist.json |
| `trigger_eod_fetch(force)` | Manually trigger EOD job (fetch + compute signals) |
| `get_scheduler_status()` | Check last run time, next run, success/failure stats |

### Sprint 3 — Analysis Tools (2 tools)

| Tool | Description |
|------|-------------|
| `get_signals(symbol, days)` | Read RSI + MACD signals from DB for last N days |
| `analyze_symbol(symbol)` | Full analysis — current price + latest signals (auto-computes if not cached) |

---

## 7. Database Schema

### `price_history` *(TimescaleDB hypertable)*
Stores daily OHLCV data for all tracked symbols.

| Column | Type | Notes |
|--------|------|-------|
| symbol | VARCHAR(10) | Stock ticker |
| time | TIMESTAMPTZ | Trading date (TimescaleDB partition key) |
| open / high / low / close | NUMERIC(15,2) | Price in thousands VND |
| volume | BIGINT | |
| source | VARCHAR(20) | Data provider (VCI, KBS, VND…) |

### `signals` *(Sprint 3)*
Stores computed technical indicators.

| Column | Type | Notes |
|--------|------|-------|
| symbol | VARCHAR(10) | |
| signal_date | DATE | |
| indicator | VARCHAR(20) | `RSI` or `MACD` |
| value | NUMERIC(20,6) | Computed value |
| signal_label | VARCHAR(20) | `OVERBOUGHT`, `OVERSOLD`, `NEUTRAL`, `BULLISH_CROSS`, `BEARISH_CROSS` |
| computed_at | TIMESTAMPTZ | |

### `fetch_log`
Every fetch attempt is logged here — success or failure.

### `scheduler_run`
Every scheduler execution is recorded with symbol counts and duration.

---

## 8. Prerequisites

Before setup, ensure you have:

- **Python 3.10.6** installed
- **PostgreSQL v18** installed and running locally
- **Claude Desktop** installed ([download here](https://claude.ai/download))
- **Vnstock Gold API key** (provided by project stakeholder)
- **Git** installed

> ⚠️ **Windows users:** All commands in this guide use PowerShell. Do not use bash or Command Prompt.

---

## 9. Installation & Setup

### Step 1 — Clone the repository

```powershell
git clone https://github.com/domtung11/vnstock-mcp.git
cd vnstock-mcp
```

### Step 2 — Create Python virtual environment

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

If PowerShell blocks the activation script, run this first:
```powershell
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser
```

### Step 3 — Install dependencies

Install public packages:
```powershell
& "C:\Users\<YourUsername>\.venv\Scripts\python.exe" -m pip install -r requirements.txt
```

Install Vnstock Gold packages (requires Gold API access):
```powershell
& "C:\Users\<YourUsername>\.venv\Scripts\python.exe" -m pip install --extra-index-url https://vnstocks.com/api/simple vnstock_installer
& "C:\Users\<YourUsername>\.venv\Scripts\python.exe" -m vnstock_installer
```

### Step 4 — Configure environment variables

Copy the template and fill in real values:
```powershell
Copy-Item .env.template .env
notepad .env
```

Fill in `.env`:
```
VNSTOCK_API_KEY=your_gold_api_key_here
DB_HOST=localhost
DB_PORT=5432
DB_NAME=vnstock_mcp
DB_USER=vnstock
DB_PASSWORD=your_db_password_here
```

> ⚠️ Save `.env` as **UTF-8 without BOM** in Notepad. Never commit this file.

### Step 5 — Set up PostgreSQL database

Connect to PostgreSQL as superuser and create the database and user:

```sql
CREATE DATABASE vnstock_mcp;
CREATE USER vnstock WITH PASSWORD 'your_db_password_here';
GRANT ALL PRIVILEGES ON DATABASE vnstock_mcp TO vnstock;
```

Run migrations (replace `postgres` with your superuser):
```powershell
psql -U postgres -d vnstock_mcp -f migrations/001_init.sql
psql -U postgres -d vnstock_mcp -f migrations/002_scheduler.sql
psql -U postgres -d vnstock_mcp -f migrations/003_signals.sql
```

Grant ownership to `vnstock` user after each migration:
```sql
ALTER TABLE price_history OWNER TO vnstock;
ALTER TABLE fetch_log OWNER TO vnstock;
ALTER TABLE scheduler_run OWNER TO vnstock;
ALTER TABLE signals OWNER TO vnstock;
```

### Step 6 — Configure Claude Desktop

Open the Claude Desktop config file:
```powershell
notepad "$env:APPDATA\Claude\claude_desktop_config.json"
```

Replace its content with (adjust username):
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

> ⚠️ Save as **UTF-8 without BOM** (not UTF-8 BOM). Use Notepad, not PowerShell `Out-File`.

Restart Claude Desktop completely. You should see the vnstock MCP tools available.

### Step 7 — Verify setup

In Claude Desktop, type:
```
Get cache status for VCB
```

If it returns a response (even "no data yet") without errors, the MCP connection is working.

---

## 10. Running the System

### MCP Server
The MCP server (`server.py`) is launched automatically by Claude Desktop whenever it starts. No manual action needed.

### Scheduler (must run separately)

Open a dedicated PowerShell terminal and run:
```powershell
& "C:\Users\<YourUsername>\.venv\Scripts\python.exe" "C:\path\to\vnstock-mcp\scheduler.py"
```

Keep this terminal open. The scheduler will:
- Fire at **15:00 ICT Monday–Friday**
- Skip Vietnamese public holidays automatically
- Fetch EOD prices for all symbols in `watchlist.json`
- Compute RSI + MACD signals immediately after fetch
- Log every run to `scheduler_run` table and `logs/scheduler.log`

To check if the scheduler ran successfully:
```
[In Claude Desktop] Get scheduler status
```

### Watchlist Management

Current watchlist: `VCB, VNM, FPT, HPG, VIC, TCB, MWG`

To add or remove symbols via Claude Desktop:
```
Add VHM to my watchlist
Remove MWG from my watchlist
```

---

## 11. Daily Workflow

```
15:00 ICT  → scheduler.py fires automatically
             → fetches OHLCV for 7 symbols (~3 seconds)
             → computes RSI + MACD for each symbol
             → stores to price_history + signals tables
             → logs run to scheduler_run

After 15:00 → Open Claude Desktop
             → Run analysis prompt:
               "Analyze all symbols in my watchlist and give me a summary report"
             → Claude reads from PostgreSQL, synthesizes insights
             → Review the report
             → [Sprint 4] Instruct Claude to send report to Telegram
```

### Example Claude Desktop prompts

```
Analyze VCB and give me a technical summary
Get the last 30 days of signals for FPT
Show me the price board for all my watchlist symbols
Query the signals table for any overbought stocks today
Trigger EOD fetch manually
```

---

## 12. Testing

Run the full test suite:
```powershell
& "C:\Users\<YourUsername>\.venv\Scripts\python.exe" -m pytest tests/ -v
```

Run with coverage report:
```powershell
& "C:\Users\<YourUsername>\.venv\Scripts\python.exe" -m pytest tests/ --cov=. --cov-report=term-missing
```

**Current test status:** 82/82 pass | Coverage: ~84%

| Test file | Tests | Coverage area |
|-----------|-------|---------------|
| `test_sprint1.py` | 26 | Core MCP tools, fetcher, storage |
| `test_sprint2.py` | 15 | Scheduler, watchlist, holiday logic |
| `test_sprint2_v2.py` | 17 | EOD job integration |
| `test_sprint3.py` | 24 | RSI/MACD computation, signals DB |

---

## 13. Security Notes

| Item | Approach |
|------|----------|
| API keys | Stored in `.env` only — never committed to Git |
| `.env` | Listed in `.gitignore` — cannot be accidentally pushed |
| `.env.template` | Committed — contains placeholder values only, no real secrets |
| DB password | Stored in `.env` — never hardcoded in any Python file |
| Repository | Private — access by invitation only |

**If you suspect an API key was accidentally committed:** rotate the key immediately at vnstocks.com, then contact the project owner.

---

## 14. Known Constraints

| Constraint | Detail |
|-----------|--------|
| Python version | 3.10.6 — `vnstock_news` requires Python ≥3.11 (scipy conflict). Python upgrade planned before Sprint 4. |
| stdout is sacred | Any `print()` to stdout corrupts the MCP JSON stream. All logging uses Python `logging` module (stderr only). |
| English-only logs | Windows CP1252 encoding crashes on Vietnamese characters in log output via stdio. |
| `source=` mandatory | All `vnstock_data` calls must include `source=` parameter (enforced since vnstock_data v2.1.0). |
| TCBS screener broken | Do not use TCBS screener — use `Insights().screener()` (VCI) instead. |
| Config file encoding | `claude_desktop_config.json` must be UTF-8 **without BOM** — PowerShell `Out-File` adds BOM and breaks JSON parsing. |

---

## 15. Branch Strategy

| Branch | Purpose |
|--------|---------|
| `main` | Stable, production-ready code. What the stakeholder reviews. |
| `develop` | Active development branch. All new code goes here first. |
| `feature/<name>` | One branch per sprint item. Create → develop → merge to `develop` → delete. |
| `hotfix/<name>` | Emergency fixes only. Branch from `main`, merge back to both `main` and `develop`. |

### Day-to-day workflow

```powershell
# Start new feature
git checkout develop
git pull
git checkout -b feature/sprint4-news-crawler

# After coding, commit and push
git add .
git commit -m "add: news crawler module (Sprint 4)"
git push origin feature/sprint4-news-crawler

# Open Pull Request on GitHub: base=develop, compare=feature/sprint4-news-crawler
```

### Version tags

| Tag | Milestone |
|-----|-----------|
| `v0.1.0` | Sprint 1 — MCP working end-to-end |
| `v0.2.0` | Sprint 2 — Scheduler + automation |
| `v0.3.0` | Sprint 3 — RSI + MACD signals *(current)* |
| `v0.4.0` | Sprint 4 — News + Telegram |
| `v0.5.0` | Sprint 5 — Docker + full test coverage |
| `v1.0.0` | Sprint 6 — Full product |

---

*Last updated: 2026-04-03 | Sprint 3 complete*
