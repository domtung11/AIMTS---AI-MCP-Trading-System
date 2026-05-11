"""Special Interest deep-dive bundle builder (server-side).

Imports are lazy (at call time) so the module can be imported without
triggering the full vnstock auth chain during MCP server startup.

Single entry point:
    build_si_bundle(symbol, max_age_hours=24) -> dict

Flow:
    1. Check file cache (modules.si_cache) -> HIT returns bundle
    2. Get dashboard bundle (_bundle_for_symbol) for technicals + pred + score
    3. Webfetch finance.vietstock.vn for fundamental data
    4. Parse market_cap, EPS, P/E, P/B, industry, description
    5. Query news_articles for per-symbol news (DB, limit 5, last 14 days)
    6. Compute trade setup with allow_low_score=True (sensible defaults)
    7. Compose provisional narrative (8-12 Vietnamese sentences)
    8. Save cache
    9. Return full SPECIAL_INTEREST_DATA dict
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)

VIETSTOCK_URL = "https://finance.vietstock.vn/{symbol}-{suffix}.htm"
SUFFIX_MAP = {
    "QCG": "cong-ty-co-phan-quoc-cuong-gia-lai",
    "TCX": "ctcp-chung-khoan-ky-thuong",
    "VIC": "tap-doan-vingroup",
    "VCB": "ngan-hang-tmcp-ngoai-thuong-viet-nam",
    "FPT": "cong-ty-co-phan-fpt",
}

# ── HTML-to-data parsers ────────────────────────────────────────────────

def _extract_float(text: str) -> Optional[float]:
    """Extract the first float from text like '3,741.76' or '14.11'."""
    m = re.search(r"[\d,]+\.?\d*", str(text).replace(",", ""))
    if m:
        val = m.group().replace(",", "")
        try:
            return float(val)
        except ValueError:
            return None
    return None


def _strip_tags(text: str) -> str:
    """Remove HTML tags."""
    return re.sub(r"<[^>]+>", "", text)


def _parse_vietstock(html: str) -> dict:
    """Parse fundamental data from a vietstock finance page HTML."""
    result: dict = {
        "industry": None,
        "market_cap_bn_vnd": None,
        "business_summary": None,
        "charter_capital_bn": None,
        "eps": None,
        "pe": None,
        "pb": None,
        "recent_quarters": [],
        "source_notes": ["web — finance.vietstock.vn"],
    }

    text = html

    # Market cap — look for "Vốn hóa" with a large number nearby
    m = re.search(r"Vốn hóa[:\s]*([\d,.]+)\s*(tỷ|nghìn tỷ|tr)", text, re.IGNORECASE)
    if m:
        val = _extract_float(m.group(1))
        unit = m.group(2).lower() if m.lastindex and m.lastindex >= 2 else "tỷ"
        if val:
            if "nghìn tỷ" in unit or "nghin ty" in unit:
                val *= 1000
            result["market_cap_bn_vnd"] = round(val, 2)

    # EPS
    m = re.search(r"EPS[:\s]*([\d,.]+)", text, re.IGNORECASE)
    if m:
        result["eps"] = _extract_float(m.group(1))

    # P/E
    m = re.search(r"P/E[:\s]*([\d,.]+)", text, re.IGNORECASE)
    if m:
        result["pe"] = _extract_float(m.group(1))

    # P/B
    m = re.search(r"P/B[:\s]*([\d,.]+)", text, re.IGNORECASE)
    if m:
        result["pb"] = _extract_float(m.group(1))

    # Industry — look for "Ngành:" or "Nhóm ngành:"
    m = re.search(r"(?:Ngành|Nhóm ngành)[:\s]*<[^>]*>([^<]+)", text)
    if not m:
        m = re.search(r"(?:Ngành|Nhóm ngành)[:\s]*([^<\n]{3,80})", text)
    if m:
        result["industry"] = _strip_tags(m.group(1)).strip()

    # Charter capital
    m = re.search(r"(?:Vốn điều lệ|vốn điều lệ)[:\s]*([\d,.]+)\s*(tỷ|nghìn)", text, re.IGNORECASE)
    if m:
        val = _extract_float(m.group(1))
        if val:
            result["charter_capital_bn"] = round(val, 2)

    # Business description — look between "Ngành nghề kinh doanh chính" and next section
    m = re.search(r"(?:Ngành nghề kinh doanh|Giới thiệu).*?</h[23]>(.{50,800})</div>", text, re.DOTALL)
    if m:
        result["business_summary"] = _strip_tags(m.group(1)).strip()[:500]

    return result


def _fetch_vietstock_page(symbol: str, timeout: int = 15) -> Optional[str]:
    """Fetch the vietstock finance page for a symbol."""
    suffix = SUFFIX_MAP.get(symbol.upper())
    if not suffix:
        # Generic: try to guess the suffix from the symbol
        url = VIETSTOCK_URL.format(symbol=symbol.upper(), suffix=symbol.lower())
    else:
        url = VIETSTOCK_URL.format(symbol=symbol.upper(), suffix=suffix)

    try:
        req = Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        with urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except Exception as exc:
        logger.warning("vietstock fetch failed for %s: %s", symbol, exc)
        return None


def _query_news_for_symbol(symbol: str, days: int = 14, limit: int = 5) -> list[dict]:
    """Query DB for recent news articles matched to symbol."""
    try:
        from modules.auth import get_db_connection
        sql = """
            SELECT title, source_site, url, published_at, summary
            FROM news_articles
            WHERE symbol = %s
              AND published_at >= NOW() - INTERVAL '%s days'
            ORDER BY published_at DESC NULLS LAST
            LIMIT %s
        """
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (symbol.upper(), days, limit))
                rows = cur.fetchall()
        return [dict(r) for r in rows]
    except Exception as exc:
        logger.warning("news query failed for %s: %s", symbol, exc)
        return []


def _build_si_trade_setup(bundle_raw: dict, direction: str = "LONG") -> dict:
    """Build a trade setup dict for Special Interest using PA3 conviction formula.

    Calls modules.scoring.apply_conviction_adjustments(5, ...) — the same
    formula used by compute_trade_setup_metrics. No more hardcoded
    base_conviction or boilerplate "tham khao" reasoning.
    """
    close = bundle_raw.get("close")
    if not close:
        return {"valid": False, "error_msg": "No close price available"}

    # Sensible default levels based on close price
    entry = round(close * 0.97, 1) if direction == "LONG" else round(close * 1.03, 1)
    sl = round(entry * 0.95, 1) if direction == "LONG" else round(entry * 1.05, 1)
    tp1 = round(entry * 1.06, 1) if direction == "LONG" else round(entry * 0.94, 1)
    tp2 = round(entry * 1.10, 1) if direction == "LONG" else round(entry * 0.90, 1)

    try:
        from modules.scoring import (
            compute_rr,
            apply_conviction_adjustments,
            MIN_ACCEPTABLE_RR,
        )

        rr_valid, rr_str, rr_val, rr_err = compute_rr(entry, sl, tp1, direction)
        if not rr_valid:
            rr_val = 0.0
            rr_str = "N/A"

        adjusted, notes = apply_conviction_adjustments(
            base_score=5,
            direction=direction,
            pred_dir=bundle_raw.get("pred_direction"),
            pred_confidence=bundle_raw.get("pred_confidence"),
            ff_label=bundle_raw.get("ff_label"),
            ff_relative_mag=bundle_raw.get("ff_relative_mag"),
            vol_label=bundle_raw.get("vol_label"),
            vol_ratio_20d=bundle_raw.get("vol_ratio_20d"),
            rsi_label=bundle_raw.get("rsi_label"),
            macd_label=bundle_raw.get("macd_label"),
        )

        position_pct = 0  # SI always informational
        low_score_override = adjusted < 7

    except Exception as exc:
        logger.warning("trade setup computation failed: %s", exc)
        rr_val = 0.0
        rr_str = "N/A"
        notes = [str(exc)]
        adjusted = 5
        position_pct = 0
        low_score_override = True

    # Build contextual Vietnamese reasoning — no boilerplate
    sym = bundle_raw.get("symbol", "???")
    rsi_value = bundle_raw.get("rsi_value")
    rsi_label = bundle_raw.get("rsi_label", "NEUTRAL")
    macd_label = bundle_raw.get("macd_label", "NEUTRAL")
    ff_label = bundle_raw.get("ff_label")
    ff_streak = bundle_raw.get("ff_streak")
    pred_dir = bundle_raw.get("pred_direction")
    pred_conf = bundle_raw.get("pred_confidence")

    parts = []
    if rsi_value is not None:
        parts.append(f"RSI {rsi_value:.1f} ({rsi_label})")
    if macd_label and macd_label != "NEUTRAL":
        parts.append(f"MACD {macd_label}")
    if ff_label:
        parts.append(f"Khối ngoại {ff_label}" + (f" ({ff_streak}d)" if ff_streak else ""))
    if pred_dir and pred_dir not in ("NEUTRAL",):
        parts.append(f"TimesFM {pred_dir}" + (f" ({pred_conf:.0f}%)" if pred_conf else ""))

    if adjusted >= 8:
        parts.append(f"— tín hiệu đồng thuận mạnh, conviction {adjusted}/10.")
    elif adjusted >= 7:
        parts.append(f"— tín hiệu khá, conviction {adjusted}/10. Cần thêm xác nhận khối lượng.")
    elif adjusted >= 5:
        parts.append(f"— tín hiệu yếu, conviction {adjusted}/10. Chờ thêm tín hiệu rõ ràng.")
    else:
        parts.append(f"— tín hiệu rất yếu, conviction {adjusted}/10. Chưa phù hợp để giải ngân.")

    if low_score_override:
        parts.append("(Card thông tin — không phải khuyến nghị mua/bán)")

    reasoning = " ".join(parts)

    return {
        "direction": direction,
        "entry": entry,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "rr": rr_str if rr_str else "1:2.0",
        "score": 5,
        "adjusted_score": adjusted,
        "position_pct": position_pct,
        "conviction_notes": notes,
        "valid": True,
        "low_score_override": low_score_override,
        "reasoning": reasoning,
    }


def _compose_narrative(bundle: dict, fundamental: dict, news: list[dict]) -> str:
    """Compose provisional 8-12 sentence Vietnamese narrative."""
    raw = bundle.get("raw", {})
    derived = bundle.get("derived", {})
    sym = bundle.get("symbol", "???")
    close = raw.get("close", "?")
    rsi = raw.get("rsi_value")
    rsi_label = raw.get("rsi_label", "NEUTRAL")
    macd_label = raw.get("macd_label", "NEUTRAL")
    ff_label = raw.get("ff_label")
    vol_label = raw.get("vol_label", "NEUTRAL")
    pred_dir = raw.get("pred_direction")
    pred_conf = raw.get("pred_confidence")
    pred_target = derived.get("pred_target_5d")
    pred_pct = derived.get("pred_change_pct")
    score = derived.get("score", "?")

    lines = []

    # Technical (2 sentences)
    tech_parts = [f"{sym} hiện có RSI {rsi:.2f} ({rsi_label})" if rsi else f"{sym} RSI không khả dụng"]
    tech_parts.append(f"MACD {macd_label}")
    if ff_label:
        ff_streak = raw.get("ff_streak", "")
        tech_parts.append(f"khối ngoại {ff_label} ({ff_streak}d)" if ff_streak else f"khối ngoại {ff_label}")
    if vol_label and vol_label != "NEUTRAL":
        tech_parts.append(f"khối lượng {vol_label}")
    lines.append(". ".join(tech_parts) + ".")

    # Prediction (2 sentences)
    if pred_dir and pred_dir not in ("NEUTRAL",):
        lines.append(
            f"TimesFM dự báo {pred_dir} với độ tin cậy {pred_conf}%"
            + (f", mục tiêu 5 phiên {pred_target:,.0f}đ (thay đổi {pred_pct:+.2f}%)" if pred_target else "")
            + "."
        )
    else:
        lines.append("TimesFM không đưa ra dự báo xu hướng rõ ràng cho phiên này.")

    # Fundamental (2 sentences)
    if fundamental:
        ind = fundamental.get("industry", "")
        cap = fundamental.get("market_cap_bn_vnd")
        desc = fundamental.get("business_summary", "")
        if ind:
            lines.append(f"{sym} thuộc ngành {ind}." + (f" Vốn hóa {cap:,.0f} tỷ đồng." if cap else ""))
        if desc:
            lines.append(desc[:200] + ".")
        if fundamental.get("eps"):
            lines.append(f"EPS {fundamental['eps']:,.0f}đ, P/E {fundamental.get('pe', '?')}, P/B {fundamental.get('pb', '?')}.")
    else:
        lines.append("Dữ liệu cơ bản đang được cập nhật — vui lòng kiểm tra dashboard lần sau.")

    # News (2 sentences)
    if news:
        top_news = news[:2]
        for n in top_news:
            title = n.get("title", "")[:120]
            lines.append(f"Tin tức: {title}.")
    else:
        lines.append("Không có tin tức đáng chú ý trong 14 ngày qua.")

    # Thesis (2 sentences — contextual risk assessment)
    if score is not None:
        lines.append(f"Điểm tổng hợp {score}/100.")
    risk_parts = []
    if ff_label and "OUTFLOW" in ff_label:
        risk_parts.append("khối ngoại bán ròng")
    if vol_label and vol_label == "NEUTRAL":
        risk_parts.append("khối lượng giao dịch thấp")
    if pred_dir and pred_dir == "BEARISH":
        risk_parts.append("dự báo AI tiêu cực")
    if rsi_label and rsi_label == "OVERBOUGHT":
        risk_parts.append("RSI quá mua")
    if rsi_label and rsi_label == "OVERSOLD":
        risk_parts.append("RSI quá bán — rủi ro capitulation")

    if risk_parts:
        lines.append(f"Rủi ro chính: {', '.join(risk_parts)}.")
    else:
        lines.append("Nhà đầu tư nên theo dõi thêm 1-2 phiên để xác nhận tín hiệu trước khi quyết định.")

    return " ".join(lines)


# ── Main entry point ────────────────────────────────────────────────────

def build_si_bundle(symbol: str,
                    bundle: dict | None = None,
                    max_age_hours: float = 24.0) -> dict:
    """Build a complete SPECIAL_INTEREST_DATA dict for one symbol.

    Args:
        symbol: Stock ticker.
        bundle: Pre-built dashboard bundle dict (from _bundle_for_symbol).
                If None, the function will attempt a lazy import of server.py
                to build the bundle. Caller (server.py MCP tool) should always
                pass this to avoid circular-import drama.
        max_age_hours: Cache TTL for the fundamental + news data.

    Returns:
        dict matching SPECIAL_INTEREST_DATA schema (orchestrator prompt Section 6.8.1).
    """
    sym = symbol.upper().strip()

    # 1. Check cache
    from modules.si_cache import read_cache
    cached = read_cache(sym, max_age_hours=max_age_hours)
    if cached:
        # Cache contains {fundamental, related_news}
        fundamental = cached.get("fundamental", {})
        related_news = cached.get("related_news", [])
        logger.info("si_bundle cache HIT for %s", sym)
    else:
        logger.info("si_bundle cache MISS for %s — fetching from web", sym)
        fundamental = {}
        related_news = _query_news_for_symbol(sym)

        # 2. Webfetch vietstock for fundamental data
        html = _fetch_vietstock_page(sym)
        if html:
            parsed = _parse_vietstock(html)
            fundamental.update(parsed)
            # Also try DB news if web returned nothing
            if not related_news:
                related_news = _query_news_for_symbol(sym)
        else:
            fundamental["source_notes"] = ["web fetch failed — using cached data if available"]

        # 3. Write cache
        try:
            from modules.si_cache import write_cache
            write_cache(sym, {"fundamental": fundamental, "related_news": related_news})
        except Exception as exc:
            logger.warning("si_bundle cache write failed for %s: %s", sym, exc)

    # 4. Get dashboard bundle for technicals (use provided bundle or build)
    if bundle is None:
        try:
            import server as _server
            bundle = _server._bundle_for_symbol(sym)
        except Exception as exc:
            logger.error("bundle fetch failed for %s: %s", sym, exc)
            bundle = {
                "symbol": sym,
                "raw": {},
                "derived": {},
                "conflicts": [],
                "validation_status": "errored",
            }

    # 5. Build trade setup
    raw = bundle.get("raw", {})
    trade_setup = _build_si_trade_setup(raw)

    # 6. Compose narrative
    narrative = _compose_narrative(bundle, fundamental, related_news)

    # 7. Assemble the full entry
    derived = bundle.get("derived", {})
    return {
        "symbol": sym,
        "date": raw.get("date") or datetime.now().strftime("%Y-%m-%d"),
        "close": raw.get("close"),
        "score": derived.get("score"),
        "narrative": narrative,
        "fundamental": {
            "industry": fundamental.get("industry"),
            "market_cap_bn_vnd": fundamental.get("market_cap_bn_vnd"),
            "business_summary": fundamental.get("business_summary"),
            "recent_quarters": fundamental.get("recent_quarters", []),
            "source_notes": fundamental.get("source_notes", ["web — finance.vietstock.vn"]),
        },
        "prediction": {
            "direction": raw.get("pred_direction"),
            "confidence": raw.get("pred_confidence"),
            "target_5d": derived.get("pred_target_5d"),
            "change_pct": derived.get("pred_change_pct"),
        },
        "technicals": {
            "rsi_value": raw.get("rsi_value"),
            "rsi_label": raw.get("rsi_label"),
            "macd_label": raw.get("macd_label"),
            "ff_label": raw.get("ff_label"),
            "vol_label": raw.get("vol_label"),
        },
        "trade_setup": trade_setup,
        "related_news": related_news,
    }
