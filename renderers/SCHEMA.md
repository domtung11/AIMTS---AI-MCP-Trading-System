# Dashboard Data Schema

Reference for the 10 required keys Claude must include when calling
`render_dashboard(data, output_path)`. All other CSS / HTML / JS rendering
logic lives in `renderers/template.html` and is NOT Claude's responsibility.

Types are Python types — the server runs `json.dumps(..., ensure_ascii=False)`
to convert them to JS-safe literals during injection.

---

## 1. `SYMBOLS_DATA` (list)

Array of per-symbol signal rows, one per watchlist entry. Feed the signals table.

**Per-entry required fields:**
| Field | Type | Notes |
|---|---|---|
| `symbol` | str | e.g. "VCB" |
| `date` | str | ISO date "YYYY-MM-DD" |
| `close` | float | Closing price |
| `score` | float | Composite score 0-100 |
| `error` | bool | True if data fetch failed for this symbol |

**Per-entry optional fields (omit via `null` if unknown):** `rsi_value`,
`rsi_label`, `macd_value`, `macd_label`, `ff_label`, `ff_streak`,
`ff_net_volume`, `ff_room_pct`, `ff_foreign_pct`, `ff_relative_mag`,
`vol_label`, `vol_streak`, `vol_ratio_20d`, `vol_ratio_10d`, `vol_change_pct`,
`pred_direction`, `pred_confidence`, `pred_forecast_5d` (list of 5 floats),
`pred_range_low`, `pred_range_high`, `pred_model`, `pred_target_5d`,
`pred_change_pct`.

Empty list `[]` is invalid — the dashboard signals table would be empty.
Typically length 32 (full watchlist).

---

## 2. `OHLCV_DATA` (list)

Top-N ranked symbols for the price chart grid. Usually length 10
(from `rank_watchlist(top_k=10)`).

**Per-entry required fields:**
| Field | Type | Notes |
|---|---|---|
| `symbol` | str | Matches a SYMBOLS_DATA entry |
| `rank` | int | 1-based rank |
| `score` | float | Composite score |
| `latest_close` | float | |
| `dates` | list[str] | Usually 21 trading days ISO "YYYY-MM-DD" |
| `closes` | list[float] | Same length as `dates` |
| `volumes` | list[int] | Same length as `dates` |

Empty list `[]` hides the charts grid.

---

## 3. `SCHEDULER_STATUS` (dict)

Current EOD scheduler state badge.

**Required keys:**
| Key | Type | Values |
|---|---|---|
| `last_run_time` | str | e.g. "20/04/2026 15:21 ICT" |
| `symbols_success` | int | |
| `symbols_failed` | int | |
| `status` | str | enum `"success"` \| `"partial"` \| `"failed"` \| `"N/A"` |

---

## 4. `NEWS_DATA` (list)

Up to 10 filtered news articles. Produced by
`select_news_for_dashboard(limit=10)`.

**Per-entry required fields:**
| Field | Type | Notes |
|---|---|---|
| `rank` | int | |
| `title` | str | |
| `source_site` | str | e.g. "cafef", "vietstock" |
| `url` | str | Full URL |
| `published_at` | str | "DD/MM/YYYY HH:MM" |
| `symbol` | str \| null | Matched watchlist symbol (or null if macro) |
| `sentiment` | str | enum `"POSITIVE"` \| `"NEGATIVE"` \| `"NEUTRAL"` |
| `analysis` | str | Vietnamese 1-2 sentence analysis |

Empty list `[]` hides the news section AND the combined-insights section.

---

## 5. `NEWS_SENTIMENT` (str)

Vietnamese prose, 3-5 sentences. Macro sentiment summary for the news
cluster. Empty string `""` is allowed (hides the overall sentiment card).

---

## 6. `TECHNICAL_SUMMARY` (str)

Vietnamese prose, 3-5 sentences. Technical signals (RSI/MACD/FF/Vol/Pred)
across the watchlist. Non-empty required — renders as the "Nhận định kỹ
thuật" card.

---

## 7. `COMBINED_INSIGHTS` (str)

Vietnamese prose, 3-5 sentences. Holistic synthesis of technical + news +
prediction. Non-empty required — renders as the "Tổng hợp" card.

---

## 8. `TRADE_SETUPS` (list)

1-5 trade setups sorted by score descending. Produced by repeated calls to
`compute_trade_setup_metrics(...)`. Empty list `[]` shows a "no setups
today" placeholder (valid).

**Per-entry required fields:**
| Field | Type | Notes |
|---|---|---|
| `symbol` | str | |
| `direction` | str | enum `"LONG"` \| `"SHORT"` |
| `entry` | float | |
| `sl` | float | Stop-loss level |
| `tp1` | float | Take-profit 1 |
| `score` | int | 1-10 |
| `position_pct` | int | Suggested position % (2 / 3 / 5) |

**Typical optional fields:** `type` (enum SWING / POSITIONAL), `timeframe`,
`entry_type` (market / limit / breakout), `entry_note`, `tp2`, `rr`
(e.g. "1:1.6"), `reasoning`, `invalidation`, `technicals`, `prediction`,
`fundamentals`.

---

## 9. `SPECIAL_INTEREST_DATA` (list)

0-5 deep-dive cards for watchlist symbols flagged as special interest.
Empty list `[]` hides the entire section (valid, expected on most days).

**Per-entry required fields:**
| Field | Type | Notes |
|---|---|---|
| `symbol` | str | |
| `date` | str | ISO date |
| `close` | float | |
| `score` | float | Composite score |
| `narrative` | str | Vietnamese prose, 8-12 sentences |
| `fundamental` | dict | See sub-schema below |
| `prediction` | dict \| null | `{direction, confidence, target_5d, change_pct}` |
| `technicals` | dict | `{rsi_value, rsi_label, macd_label, ff_label, vol_label}` |
| `trade_setup` | dict \| null | Shape of a TRADE_SETUPS entry + `adjusted_score`, `conviction_notes`, `valid`, `low_score_override` |
| `related_news` | list | Up to 5 `{title, source_site, url, published_at, summary}` |

**`fundamental` sub-schema:**
- `industry` (str)
- `market_cap_bn_vnd` (float \| null)
- `business_summary` (str)
- `recent_quarters` (list of `{quarter, revenue_bn, operating_profit_bn, net_income_bn}`)
- `source_notes` (list of str)

---

## 10. `DASHBOARD_DATE` (str)

"DD/MM/YYYY" format. Usually derived from `SYMBOLS_DATA[0].date` reformatted.

---

## Placeholder convention (for internal reference)

Each key maps to a `/*<<KEY>>*/` placeholder in `template.html`:

| Key | Placeholder in template |
|---|---|
| SYMBOLS_DATA | `const SYMBOLS_DATA = /*<<SYMBOLS_DATA>>*/;` |
| OHLCV_DATA | `const OHLCV_DATA = /*<<OHLCV_DATA>>*/;` |
| SCHEDULER_STATUS | `const SCHEDULER_STATUS = /*<<SCHEDULER_STATUS>>*/;` |
| NEWS_DATA | `const NEWS_DATA = /*<<NEWS_DATA>>*/;` |
| NEWS_SENTIMENT | `const NEWS_SENTIMENT = /*<<NEWS_SENTIMENT>>*/;` |
| TECHNICAL_SUMMARY | `const TECHNICAL_SUMMARY = /*<<TECHNICAL_SUMMARY>>*/;` |
| COMBINED_INSIGHTS | `const COMBINED_INSIGHTS = /*<<COMBINED_INSIGHTS>>*/;` |
| TRADE_SETUPS | `const TRADE_SETUPS = /*<<TRADE_SETUPS>>*/;` |
| SPECIAL_INTEREST_DATA | `const SPECIAL_INTEREST_DATA = /*<<SPECIAL_INTEREST_DATA>>*/;` |
| DASHBOARD_DATE | `const DASHBOARD_DATE = /*<<DASHBOARD_DATE>>*/;` |

Vietnamese prose fields (NEWS_SENTIMENT / TECHNICAL_SUMMARY /
COMBINED_INSIGHTS) were JS template literals (backticks) in v2. In v3 they
become standard JSON-escaped double-quoted strings — semantically identical
for `.textContent` assignment, safer (no backtick-escape edge case).
