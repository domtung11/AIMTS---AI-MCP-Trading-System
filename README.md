# VnStock MCP Server — Sprint 1 MVP

## Cấu trúc project

```
vnstock-mcp/
├── .env.example          # Template biến môi trường
├── config.py             # Load settings từ .env
├── server.py             # FastMCP server + 7 MVP tools
├── requirements.txt
├── cloudflared.yml       # Cloudflare Tunnel config
├── migrations/
│   └── 001_init.sql      # Tạo price_history + fetch_log
├── modules/
│   ├── auth.py           # Vnstock key + DB init
│   ├── fetcher.py        # 4 hàm gọi Vnstock API
│   └── storage.py        # Upsert PostgreSQL + query
└── tests/
    └── test_sprint1.py   # Unit tests (>80% coverage)
```

## Setup

```bash
# 1. Cài dependencies
pip install -r requirements.txt

# 2. Tạo .env từ template
cp .env.example .env
# Điền VNSTOCK_API_KEY, POSTGRES_PASSWORD

# 3. Tạo PostgreSQL database
psql -U postgres -c "CREATE DATABASE vnstock_mcp;"
psql -U postgres -c "CREATE USER vnstock WITH PASSWORD 'yourpass';"
psql -U postgres -c "GRANT ALL ON DATABASE vnstock_mcp TO vnstock;"

# 4. Chạy server (migration tự động chạy khi khởi động)
python server.py
```

## Chạy tests

```bash
pytest tests/ -v --cov=modules --cov-report=term-missing
```

## Cloudflare Tunnel

```bash
# Cài cloudflared
brew install cloudflare/cloudflare/cloudflared  # macOS
# hoặc: https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/

# Đăng nhập
cloudflared tunnel login

# Tạo tunnel
cloudflared tunnel create vnstock-mcp

# Điền TUNNEL_ID vào cloudflared.yml, sau đó chạy
cloudflared tunnel run --config cloudflared.yml vnstock-mcp
```

## Thêm vào Claude Desktop

Mở file `~/Library/Application Support/Claude/claude_desktop_config.json` và thêm:

```json
{
  "mcpServers": {
    "vnstock": {
      "url": "https://mcp.yourdomain.com"
    }
  }
}
```

## Definition of Done (Sprint 1)

- [ ] Claude Desktop gọi `fetch_price_history("VCB", ...)` → có kết quả
- [ ] Dữ liệu xuất hiện trong bảng `price_history` PostgreSQL
- [ ] Cloudflare Tunnel hoạt động, có Zero Trust auth
- [ ] `pytest tests/ --cov=modules` đạt >80% coverage
