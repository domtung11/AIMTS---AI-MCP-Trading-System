# AIMTS — AI MCP Trading System
### Tài liệu tổng quan dành cho non-technical audience
**Phiên bản:** v0.5.0-dev | **Cập nhật:** 15/04/2026
**Developer:** Tùng (Đỗ Mạnh Tùng) | **CEO / Project Owner:** Vũ Quang Thụy (ATG)

---

## Mục lục

1. [Hướng xử lý](#1-hướng-xử-lý)
2. [Giải thuật & phương án kỹ thuật](#2-giải-thuật--phương-án-kỹ-thuật)
3. [Các feature cần làm](#3-các-feature-cần-làm)
4. [Workflow cho Trader](#4-workflow-cho-trader)

---

## 1. Hướng xử lý

### 1.1 Vấn đề cần giải quyết

Trader cá nhân trên thị trường chứng khoán Việt Nam gặp phải 3 vấn đề lớn:

| Vấn đề | Mô tả |
|--------|-------|
| **Cảm xúc chi phối** | FOMO (sợ bỏ lỡ) khi thị trường tăng, panic sell khi thị trường giảm |
| **Quá tải thông tin** | Theo dõi 30+ mã cổ phiếu mỗi ngày bằng cách thủ công = mệt mỏi, dễ sai sót |
| **Thiếu kỷ luật** | Không có hệ thống đánh giá nhất quán → mỗi ngày ra quyết định theo cảm tính khác nhau |

### 1.2 Giải pháp: AIMTS — Trợ lý AI cho Trading

AIMTS = **AI MCP Trading System** — một hệ thống **hỗ trợ** trader ra quyết định, **KHÔNG phải** robot tự động giao dịch.

**Mô hình hoạt động: Human-in-the-loop (Con người luôn ở trong vòng lặp)**

```
  ┌──────────────┐      ┌──────────────┐      ┌──────────────┐
  │   THU THẬP   │ ───> │  PHÂN TÍCH   │ ───> │   ĐỀ XUẤT   │
  │     DATA     │      │   & CHẤM     │      │    TRADE     │
  │  (Tự động)   │      │    ĐIỂM      │      │   SETUPS     │
  └──────────────┘      └──────────────┘      └──────┬───────┘
                                                      │
                                                      v
                                               ┌──────────────┐
                                               │   TRADER     │
                                               │  XEM XÉT &   │
                                               │  QUYẾT ĐỊNH  │
                                               │  (Con người)  │
                                               └──────┬───────┘
                                                      │
                                          Đồng ý?     │    Từ chối?
                                          ┌────────────┴──────────┐
                                          v                       v
                                   ┌──────────┐           ┌──────────┐
                                   │ ĐẶT LỆNH │           │  KHÔNG   │
                                   │ SL/TP     │           │  TRADE   │
                                   └──────────┘           └──────────┘
```

**Điểm quan trọng:**
- AI chỉ **đề xuất**, trader **quyết định**
- Trader luôn có quyền **veto** (từ chối bất kỳ đề xuất nào)
- Hệ thống giúp trader có **thông tin đầy đủ** + **nhất quán** mỗi ngày

### 1.3 Tại sao chỉ trade trên timeframe 1 ngày (1D)?

- Chứng khoán Việt Nam áp dụng quy tắc **T+2** (mua hôm nay, nhận cổ phiếu sau 2 ngày)
- Đây không phải crypto, giá không biến động từng giây
- Timeframe 1D = đợi **đóng nến cuối ngày** → lấy data 1 lần → phân tích 1 lần → quyết định 1 lần
- Không cần nhìn bảng điện liên tục trong ngày

### 1.4 Khung ra quyết định

```
 ┌──────────────────────────────────────────────────────────────┐
 │                    KHUNG RA QUYẾT ĐỊNH                       │
 │                                                              │
 │  ██████████████████████████████  50%  Phân tích kỹ thuật     │
 │  ████████████████████████        40%  Phân tích cơ bản       │
 │  ██████                          10%  Phán đoán con người    │
 │                                  (Quan trọng nhất)           │
 └──────────────────────────────────────────────────────────────┘
```

| Yếu tố | Tỷ trọng | Vai trò |
|---------|----------|---------|
| **Phân tích kỹ thuật (Technical Analysis)** | 50% | 5 chỉ báo kỹ thuật đánh giá xu hướng giá |
| **Phân tích cơ bản (Fundamental Analysis)** | 40% | Tin tức thị trường tạo bức tranh tâm lý chung |
| **Phán đoán con người (Human Judgement)** | 10% | Trader duyệt cuối cùng — tỷ trọng nhỏ nhất nhưng có **quyền veto** |

> *"Phân tích kỹ thuật mà không có đồng thuận từ tin tức cơ bản thì chỉ là đọc bùa."*

Nói cách khác: nếu đồ thị nói "MUA" nhưng tin tức toàn xấu → chưa nên mua. Phải có sự **đồng thuận** giữa nhiều nguồn thông tin.

---

## 2. Giải thuật & phương án kỹ thuật

### 2.1 Phân tích kỹ thuật: 5 yếu tố đồng thuận

Hệ thống sử dụng 5 "góc nhìn" khác nhau để đánh giá một cổ phiếu. Mỗi góc nhìn cho một tín hiệu riêng. Khi nhiều góc nhìn đồng ý → tín hiệu càng mạnh.

| # | Yếu tố | Giải thích đơn giản | Ví dụ tín hiệu | Trạng thái |
|---|--------|--------------------|---------|----|
| 1 | **RSI** | **"Nhiệt kế"** — Đo xem cổ phiếu đang "nóng" (mọi người mua quá nhiều) hay "lạnh" (mọi người bán quá nhiều) | Quá nóng (>70) = cẩn thận, sắp giảm. Quá lạnh (<30) = cơ hội, sắp tăng | **Da co** |
| 2 | **MACD** | **"La bàn xu hướng"** — Cho biết đường giá đang chuyển hướng đi lên hay đi xuống | Bullish Cross = sắp đi lên. Bearish Cross = sắp đi xuống | **Da co** |
| 3 | **TimesFM** | **"Nha tien tri AI"** — Mô hình trí tuệ nhân tạo của Google dự đoán giá 5 ngày tới | Bullish = dự đoán tăng. Bearish = dự đoán giảm. Kèm theo % độ tin cậy | **Da co** |
| 4 | **Foreign Flow** | **"Dong tien ngoai"** — Theo dõi khối ngoại (nhà đầu tư nước ngoài) đang mua hay bán | Mua ròng nhiều ngày = tích cực. Bán ròng = tiêu cực | **Can lam** |
| 5 | **Volume** | **"Luong giao dich"** — Đợt tăng/giảm giá có nhiều người tham gia không? | Giá tăng + lượng giao dịch lớn = xu hướng tăng mạnh, đáng tin | **Can lam** |

**Nguyên tắc đồng thuận — càng nhiều yếu tố đồng ý, càng tin cậy:**

```
  5/5 đồng thuận LONG  →  Conviction 9-10/10  →  "Rất tự tin, full position"
  4/5 đồng thuận       →  Conviction 7-8/10   →  "Đủ tin cậy, có đề xuất"
  3/5 đồng thuận       →  Conviction 5-6/10   →  "Chưa đủ, KHÔNG đề xuất"
  < 3 đồng thuận       →  Conviction < 5/10   →  "Tín hiệu yếu, đứng ngoài"
  Mâu thuẫn nhau       →  Không trade          →  "Tín hiệu lộn xộn, đứng ngoài"
```

### 2.2 Phân tích cơ bản: Tin tức thị trường

Hệ thống tự động thu thập tin tức từ 3 trang tài chính lớn nhất Việt Nam:

```
  ┌───────────┐   ┌───────────┐   ┌───────────┐
  │   CafeF   │   │ VietStock │   │ VnEconomy │
  └─────┬─────┘   └─────┬─────┘   └─────┬─────┘
        │               │               │
        └───────────────┬┴───────────────┘
                        │
                        v
              ┌──────────────────┐
              │  Thu thập tin tức  │  (Tự động, 15:02 mỗi ngày)
              └────────┬─────────┘
                       │
                       v
              ┌──────────────────┐
              │  AI đọc & phân   │  Gán nhãn cho từng tin:
              │  tích nội dung   │  TÍCH CỰC / TIÊU CỰC / TRUNG LẬP
              └────────┬─────────┘
                       │
                       v
              ┌──────────────────┐
              │  Tổng hợp tâm lý │  "Thị trường đang lạc quan/bi quan"
              │  thị trường      │
              └────────┬─────────┘
                       │
                       v
              ┌──────────────────┐
              │  Đối chiếu với   │  Tin tốt + TA tốt = tăng conviction
              │  phân tích kỹ    │  Tin xấu + TA tốt = giảm conviction
              │  thuật           │  Tin xấu + TA xấu = không trade
              └──────────────────┘
```

**Ví dụ thực tế:**
- TA nói "VCB nên MUA" (RSI thấp, MACD bullish, AI dự đoán tăng)
- Nhưng tin tức: "NHNN siết room tín dụng ngân hàng"
- Kết luận: Tin tức **mâu thuẫn** với TA → giảm conviction → có thể **không trade**

### 2.3 Hệ thống chấm điểm

Mỗi cổ phiếu trong danh sách theo dõi (32 mã) được chấm điểm tối đa **100 điểm**:

```
  ┌─────────────────────────────────────────────────────┐
  │              BẢNG CHẤM ĐIỂM (tối đa 100)            │
  │                                                      │
  │  RSI Extremity ............... 0 - 25 điểm           │
  │  (RSI càng cực đoan → càng nhiều điểm)               │
  │                                                      │
  │  MACD Crossover .............. 0 - 15 điểm           │
  │  (Có tín hiệu đổi hướng = 15, không có = 0)         │
  │                                                      │
  │  AI Prediction ............... 0 - 45 điểm           │
  │  (Dự đoán mạnh + độ tin cậy cao = nhiều điểm)       │
  │                                                      │
  │  Signal Alignment ............ 0 - 15 điểm           │
  │  (Bonus khi nhiều yếu tố đồng thuận cùng hướng)     │
  │                                                      │
  │  TỔNG ........................ 0 - 100 điểm          │
  └─────────────────────────────────────────────────────┘
```

Quy trình:
1. Chấm điểm tất cả 32 mã
2. Xếp hạng từ cao đến thấp
3. **Top 10** mã điểm cao nhất → vào danh sách xem xét
4. Kết hợp với tin tức → sinh **Trade Setups** (đề xuất giao dịch)

### 2.4 Trade Setups — Đề xuất giao dịch

Mỗi đề xuất bao gồm đầy đủ thông tin để trader đặt lệnh ngay:

| Thông tin | Ý nghĩa | Ví dụ |
|-----------|---------|-------|
| **Entry** (Điểm vào) | Giá mà trader nên mua/bán | 85,500 VND |
| **Stop Loss** (Cắt lỗ) | Giá thoát nếu sai → chấp nhận lỗ nhỏ, bảo vệ vốn | 83,000 VND (-2.9%) |
| **Take Profit 1** (Chốt lời 1) | Mục tiêu lời đầu tiên | 89,000 VND (+4.1%) |
| **Take Profit 2** (Chốt lời 2) | Mục tiêu lời lớn hơn | 92,000 VND (+7.6%) |
| **Risk:Reward** | Tỷ lệ rủi ro so với lợi nhuận tiềm năng | 1:1.4 (lỗ 1 đồng, lời 1.4 đồng) |
| **Conviction** | Độ tin tưởng vào trade này (1-10) | 8/10 |
| **Position Size** | Phần trăm vốn đầu tư cho trade này | 3% tổng vốn |
| **Lý do** | Giải thích tại sao đề xuất trade này | "RSI oversold + MACD bullish cross + tin tốt Q1" |

**Quy tắc an toàn:**
- Conviction < 7/10 → **không đề xuất** trade
- Position size luôn từ **2-5% vốn** → 1 trade sai không phá hủy tài khoản
- Luôn có **Stop Loss** → không bao giờ để lỗ vô hạn

---

## 3. Các feature cần làm

### 3.1 Feature đã hoàn thành

Hệ thống đã trải qua 5 giai đoạn phát triển (Sprint) với kết quả:

| Sprint | Chủ đề | Feature chính | Trạng thái |
|--------|--------|--------------|-----------|
| **S1** — Prove it works | Chứng minh khả thi | Thu thập giá lịch sử, thông tin công ty, báo cáo tài chính, bảng giá realtime | XONG |
| **S2** — Automate it | Tự động hóa | Lịch tự động chạy 15:00 hàng ngày, quản lý danh sách theo dõi (32 mã), lịch nghỉ lễ VN | XONG |
| **S3** — Make it smart | Thông minh hóa | Chỉ báo RSI (đo nhiệt độ thị trường), chỉ báo MACD (la bàn xu hướng), bộ nhớ cache 2 tầng | XONG |
| **S4** — Make it aware | Nhận biết tin tức | Thu thập tin tức tự động (CafeF, VietStock, VnEconomy), gửi báo cáo Telegram | XONG |
| **S5a** — Make it predict | Dự đoán AI | Dự đoán giá 5 ngày tới bằng AI (TimesFM - mô hình Google) | XONG |
| **Dashboard** | Bảng điều khiển | Dashboard HTML trực quan, Trade Setups tự sinh mỗi ngày | XONG |

**Tổng kết hiện tại:**
- **22 công cụ** AI có thể sử dụng
- **285 test cases** (kiểm thử tự động)
- **6 tác vụ lên lịch** (chạy tự động hàng ngày)
- **32 mã cổ phiếu** theo dõi (ngân hàng, bluechip, bất động sản)

### 3.2 Feature cần làm tiếp

| # | Feature | Mô tả dễ hiểu | Mức ưu tiên | Khi nào |
|---|---------|---------------|-------------|---------|
| 1 | **Foreign Flow** | Theo dõi khối ngoại mua/bán → thêm vào hệ thống chấm điểm | CAO | Sprint 6 |
| 2 | **Volume Confirmation** | Xác nhận tín hiệu bằng lượng giao dịch → chấm điểm chính xác hơn | CAO | Sprint 6 |
| 3 | **Nâng cấp Scoring** | Cập nhật hệ thống chấm điểm từ 3 → 5 yếu tố đồng thuận | CAO | Sprint 6 |
| 4 | **Docker & CI** | Đóng gói hệ thống để dễ triển khai và cập nhật tự động | TRUNG BÌNH | Sprint 5b |
| 5 | **Dữ liệu trong phiên** | Xem giá trong ngày (chỉ để theo dõi, KHÔNG để ra tín hiệu) | THẤP | Sprint 7 |
| 6 | **Tỷ giá & Vĩ mô** | Tỷ giá USD/VND, lãi suất, chỉ số vĩ mô | THẤP | Sprint 7 |
| 7 | **Backtesting** | Test lại chiến lược với dữ liệu lịch sử để đánh giá hiệu quả | TRUNG BÌNH | Sprint 7+ |

### 3.3 Chi tiết 2 feature ưu tiên cao

**Foreign Flow Filter (Dòng tiền ngoại):**

```
  Dữ liệu giao dịch khối ngoại (đã có từ API vnstock)
                    │
                    v
  ┌─────────────────────────────────────┐
  │  Tính toán: Mua ròng hay Bán ròng? │
  │  (foreign_buy - foreign_sell)       │
  └─────────────────┬───────────────────┘
                    │
                    v
  ┌─────────────────────────────────────┐
  │  Đánh giá xu hướng 3 ngày gần nhất │
  │                                     │
  │  3 ngày mua ròng liên tiếp          │
  │    → ACCUMULATING (tích lũy)        │
  │                                     │
  │  3 ngày bán ròng liên tiếp          │
  │    → DISTRIBUTING (phân phối)       │
  │                                     │
  │  Còn lại                            │
  │    → NEUTRAL (trung lập)            │
  └─────────────────────────────────────┘
```

**Volume Confirmation (Xác nhận bằng khối lượng):**

```
  Khối lượng giao dịch (đã có sẵn trong hệ thống)
                    │
                    v
  ┌─────────────────────────────────────┐
  │  Tính trung bình 20 phiên gần nhất │
  │  (SMA20 Volume)                     │
  └─────────────────┬───────────────────┘
                    │
                    v
  ┌─────────────────────────────────────┐
  │  So sánh volume hôm nay vs TB 20   │
  │                                     │
  │  Volume > 1.5x trung bình          │
  │    + Giá TĂNG = tín hiệu tăng MẠNH │
  │    + Giá GIẢM = tín hiệu giảm MẠNH │
  │                                     │
  │  Volume bình thường                  │
  │    → Chưa xác nhận, tín hiệu yếu   │
  └─────────────────────────────────────┘
```

---

## 4. Workflow cho Trader

### 4.1 Quy trình hàng ngày

```
 ┌──────────────────────────────────────────────────────────────────┐
 │                                                                  │
 │   15:00 — ĐÓNG PHIÊN GIAO DỊCH                                  │
 │   │                                                              │
 │   │   GIAI ĐOẠN 1: TỰ ĐỘNG (Trader không cần làm gì)            │
 │   │   ─────────────────────────────────────────────              │
 │   ├── 15:00  Hệ thống tự lấy giá đóng cửa 32 mã                │
 │   ├── 15:00  Tính toán RSI + MACD cho từng mã                   │
 │   ├── 15:02  Thu thập tin tức từ CafeF, VietStock, VnEconomy    │
 │   ├── 15:05  AI dự đoán giá 5 ngày tới cho 32 mã               │
 │   │          (Sắp tới: + Foreign Flow + Volume)                  │
 │   │                                                              │
 │   │   GIAI ĐOẠN 2: SINH BÁO CÁO (~10 phút)                     │
 │   │   ──────────────────────────────────────                     │
 │   ├── 15:10  Trader mở Claude Desktop, paste prompt              │
 │   ├── 15:20  AI sinh Dashboard HTML tự động                     │
 │   │          Bao gồm: bảng xếp hạng, biểu đồ, tin tức,         │
 │   │                    trade setups đầy đủ SL/TP                 │
 │   │                                                              │
 │   │   GIAI ĐOẠN 3: TRADER REVIEW & QUYẾT ĐỊNH (~15 phút)       │
 │   │   ─────────────────────────────────────────────              │
 │   ├── 15:25  Mở Dashboard xem:                                  │
 │   │          - Top 10 mã điểm cao nhất                          │
 │   │          - Trade Setups với Entry/SL/TP/R:R                  │
 │   │          - Tin tức + đánh giá tâm lý thị trường             │
 │   │          - Dự đoán AI                                        │
 │   │                                                              │
 │   ├── 15:30  Cân nhắc:                                          │
 │   │          - Conviction score >= 7/10 không?                   │
 │   │          - Có tin tức nào đáng lo ngại không?                │
 │   │          - Risk:Reward có hợp lý không?                      │
 │   │                                                              │
 │   ├── 15:35  ĐẶT LỆNH (nếu quyết định trade):                  │
 │   │          - Entry price theo đề xuất                          │
 │   │          - Stop Loss (BẮT BUỘC)                              │
 │   │          - Take Profit 1 + TP2                               │
 │   │          - Position size: 2-5% vốn                           │
 │   │                                                              │
 │   ├── 15:40  Duyệt báo cáo → gửi lên Telegram group (nếu cần)  │
 │   │                                                              │
 │   └── XONG — Đặt lệnh rồi thì quên. Không nhìn bảng điện nữa. │
 │                                                                  │
 │                                                                  │
 │   NGÀY HÔM SAU — Không cần làm gì thêm                         │
 │   ─────────────────────────────────────                          │
 │   - SL/TP đã đặt sẵn trên sàn giao dịch                        │
 │   - Tin sốc xảy ra? → Stop Loss đã chờ sẵn, tự cắt lỗ          │
 │   - Giá nhảy dựng rồi sụp? → Take Profit đã đón lõng           │
 │   - KHÔNG CẦN theo dõi trong ngày                                │
 │                                                                  │
 └──────────────────────────────────────────────────────────────────┘
```

### 4.2 Nguyên tắc kỷ luật

| # | Quy tắc | Lý do |
|---|---------|-------|
| 1 | **Chỉ trade trên timeframe 1 ngày (1D)** | VN là T+2, không phải crypto biến động từng giây. Đủ 1 lần phân tích/ngày. |
| 2 | **Luôn đặt Stop Loss** | Bảo vệ vốn. Không bao giờ để khoản lỗ chạy vô hạn. |
| 3 | **Position size 2-5% vốn** | Một trade sai không bao giờ phá hủy được tài khoản. |
| 4 | **Đặt lệnh xong → quên luôn** | Triệt tiêu yếu tố cảm xúc. Không panic sell, không FOMO buy. |
| 5 | **Không cần nhiều alerts trong ngày** | Alerts trong ngày = noise = ảnh hưởng cảm xúc = quyết định sai. |
| 6 | **Trader có quyền veto cuối cùng** | AI đề xuất, con người quyết định. Luôn có quyền từ chối. |

### 4.3 Tại sao "set and forget" (đặt rồi quên)?

Triết lý cốt lõi của hệ thống: **Trade without emotions** (giao dịch không cảm xúc).

Khi vị thế đã được đặt với SL/TP đầy đủ:

| Tình huống | Hệ thống xử lý |
|------------|----------------|
| Tin sốc xảy ra, giá giảm mạnh | Stop Loss đã chờ sẵn → tự cắt lỗ, giới hạn thiệt hại |
| Giá tăng vọt rồi sụp nhanh | Take Profit đã đón lõng → tự chốt lời ở mức mục tiêu |
| Thị trường đi ngang, không rõ hướng | Không có tín hiệu mới → không cần hành động gì |

Vì vậy:
- Quá nhiều alerts trong ngày sẽ tạo **noise** (nhiễu)
- Nhiễu khiến trader **lo lắng**, muốn can thiệp vào lệnh đã đặt
- Can thiệp cảm xúc = **phá vỡ kỷ luật** = thua lỗ

→ Mục tiêu: Mỗi ngày chỉ cần **30-40 phút** sau 15:00. Phần còn lại, hệ thống và sàn tự xử lý.

---

## Phụ lục: Kiến trúc kỹ thuật (tham khảo)

```
                     ┌─────────────────┐
                     │  Claude Desktop  │  ← "Bộ não" AI
                     │  (Frontend)      │
                     └────────┬────────┘
                              │ MCP Protocol (giao tiếp)
                              v
                     ┌─────────────────┐
                     │  MCP Server     │  ← 22 công cụ
                     │  (server.py)    │
                     └────────┬────────┘
                              │
              ┌───────────────┼───────────────┐
              v               v               v
      ┌──────────┐   ┌──────────┐   ┌──────────────┐
      │ Vnstock  │   │ PostgreSQL│   │ TimesFM      │
      │ API      │   │ Database │   │ AI Service   │
      │ (Data)   │   │ (Lưu trữ)│   │ (Dự đoán)   │
      └──────────┘   └──────────┘   └──────────────┘
                              │
                              v
                     ┌─────────────────┐
                     │   Scheduler     │  ← Tự động 15:00 hàng ngày
                     │  (scheduler.py) │
                     └─────────────────┘
                              │
                              v
                     ┌─────────────────┐
                     │   Telegram      │  ← Gửi báo cáo lên group
                     │   Bot API       │
                     └─────────────────┘
```

**Công nghệ sử dụng:**
- **Python** — ngôn ngữ lập trình chính
- **PostgreSQL** — cơ sở dữ liệu lưu trữ giá, tín hiệu, tin tức, dự đoán
- **Claude AI** — phân tích và tổng hợp thông tin
- **TimesFM (Google)** — mô hình AI dự đoán giá
- **Vnstock** — thư viện lấy dữ liệu chứng khoán Việt Nam
- **Telegram Bot** — kênh gửi báo cáo cho team

---

*Tài liệu này được soạn cho non-technical audience. Chi tiết kỹ thuật đầy đủ xem tại README.md trong source code.*
