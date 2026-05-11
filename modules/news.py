"""News crawling module — fetches financial news via vnstock_news, matches to watchlist symbols."""

import logging
import re
import sys
import time
from datetime import datetime, timezone, timedelta

from config import get_settings
from modules.auth import get_db_connection
from modules.watchlist import get_symbols

logger = logging.getLogger(__name__)
settings = get_settings()

NEWS_CACHE_TTL_SECONDS = settings.news_cache_ttl_minutes * 60

# Financial news sites to crawl (stock-market focused)
DEFAULT_NEWS_SITES = ["cafef", "vietstock", "vneconomy"]

# Symbol -> company short names for title matching (18 watchlist symbols)
SYMBOL_ALIASES: dict[str, list[str]] = {
    "VCB": ["Vietcombank"],
    "BID": ["BIDV"],
    "CTG": ["VietinBank"],
    "MBB": ["MB Bank", "MBBank"],
    "VPB": ["VPBank"],
    "ACB": ["ACB"],
    "STB": ["Sacombank"],
    "HDB": ["HDBank"],
    "VIB": ["VIB"],
    "MSB": ["MSB"],
    "TCB": ["Techcombank"],
    "VNM": ["Vinamilk"],
    "FPT": ["FPT"],
    "HPG": ["Hoa Phat", "HPG"],
    "VIC": ["Vingroup"],
    "MWG": ["The Gioi Di Dong", "MWG"],
    "TCX": ["TCX"],
    "QCG": ["QCG"],
}


def _match_symbol(title: str, symbols: list[str]) -> str | None:
    """Match article title against watchlist symbols and aliases.

    Returns the first matching symbol or None.
    Uses word-boundary regex to avoid false positives (e.g. 'AVCB' matching 'VCB').
    """
    title_upper = title.upper()
    for symbol in symbols:
        # Check ticker as whole word
        if re.search(rf"\b{re.escape(symbol)}\b", title_upper):
            return symbol
        # Check aliases
        aliases = SYMBOL_ALIASES.get(symbol, [])
        for alias in aliases:
            if alias.upper() in title_upper:
                return symbol
    return None


def _delete_old_articles(retention_days: int) -> int:
    """Delete news articles older than retention_days. Returns count deleted."""
    sql = "DELETE FROM news_articles WHERE fetched_at < NOW() - INTERVAL '%s days'"
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (retention_days,))
                deleted = cur.rowcount
            conn.commit()
        logger.info(f"Retention cleanup: deleted {deleted} articles older than {retention_days} days")
        return deleted
    except Exception as exc:
        logger.error(f"Retention cleanup failed: {exc}")
        raise


def _get_existing_urls(days: int = 7) -> set[str]:
    """Get URLs already stored in news_articles (last N days).

    Used to skip re-fetching articles we already have in DB.
    """
    sql = "SELECT url FROM news_articles WHERE fetched_at >= NOW() - INTERVAL '%s days'"
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (days,))
                return {r["url"] for r in cur.fetchall()}
    except Exception as exc:
        logger.error(f"Failed to load existing URLs: {exc}")
        return set()


def _upsert_news_article(
    conn,
    title: str,
    source_site: str,
    url: str,
    published_at: datetime | None,
    summary: str | None,
    content: str | None,
    category: str | None,
    author: str | None,
    symbol: str | None,
) -> bool:
    """Insert or update a news article. Returns True on success."""
    sql = """
        INSERT INTO news_articles
            (symbol, title, source_site, url, published_at, fetched_at,
             summary, content, category, author)
        VALUES (%s, %s, %s, %s, %s, NOW(), %s, %s, %s, %s)
        ON CONFLICT (url) DO UPDATE SET
            symbol = COALESCE(EXCLUDED.symbol, news_articles.symbol),
            fetched_at = NOW(),
            summary = COALESCE(EXCLUDED.summary, news_articles.summary),
            content = COALESCE(EXCLUDED.content, news_articles.content)
    """
    try:
        with conn.cursor() as cur:
            cur.execute(sql, (
                symbol, title, source_site, url, published_at,
                summary, content, category, author,
            ))
        return True
    except Exception as exc:
        logger.error(f"Failed to upsert article [{url}]: {exc}")
        return False


def _crawl_site(site_name: str, limit: int, symbols: list[str]) -> dict:
    """Crawl a single news site. Returns {articles_fetched, articles_matched, errors}.

    Uses Crawler directly (not BatchCrawler) to get metadata first, sort by
    date descending, then fetch article details only for new URLs.
    """
    import pandas as pd

    result = {"articles_fetched": 0, "articles_matched": 0, "errors": []}

    # --- Phase 1: get article metadata (URLs + dates) ----------------------
    old_stdout = sys.stdout
    sys.stdout = sys.stderr
    try:
        from vnstock_news import Crawler
        crawler = Crawler(site_name=site_name, debug=False)
        # Fetch more metadata than needed so we can sort by date and pick newest
        metadata = crawler.get_articles(limit=limit * 5)
    except Exception as exc:
        logger.error(f"Crawl metadata failed for site [{site_name}]: {exc}")
        result["errors"].append(f"{site_name}: {exc}")
        return result
    finally:
        sys.stdout = old_stdout

    if not metadata:
        logger.info(f"No article metadata from [{site_name}]")
        return result

    # --- Phase 2: sort by date descending, pick newest N -------------------
    meta_df = pd.DataFrame(metadata)

    # Normalise URL column name (RSS uses 'link', sitemap uses 'url')
    if "link" in meta_df.columns and "url" not in meta_df.columns:
        meta_df = meta_df.rename(columns={"link": "url"})

    # Sort by whichever date column is available
    date_col = None
    for col in ("lastmod", "publish_time", "pubDate"):
        if col in meta_df.columns:
            meta_df[col] = pd.to_datetime(meta_df[col], errors="coerce")
            if not meta_df[col].dropna().empty:
                date_col = col
                break

    if date_col:
        meta_df = meta_df.dropna(subset=[date_col])
        meta_df = meta_df.sort_values(by=date_col, ascending=False)

    meta_df = meta_df.head(limit)

    # --- Phase 3: skip URLs already in DB ----------------------------------
    existing_urls = _get_existing_urls()
    new_urls = []
    for _, row in meta_df.iterrows():
        url = row.get("url", "")
        if url and url not in existing_urls:
            new_urls.append(url)

    if not new_urls:
        logger.info(f"Site [{site_name}]: all {len(meta_df)} articles already in DB")
        return result

    logger.info(f"Site [{site_name}]: {len(new_urls)} new URLs to fetch details for")

    # --- Phase 4: fetch article details + store ----------------------------
    old_stdout = sys.stdout
    sys.stdout = sys.stderr
    try:
        from vnstock_news import Crawler
        crawler = Crawler(site_name=site_name, debug=False)

        with get_db_connection() as conn:
            for url in new_urls:
                try:
                    detail = crawler.get_article_details(url)
                    if detail is None:
                        continue
                    time.sleep(0.5)  # rate limit
                except Exception as exc:
                    logger.warning(f"Failed to fetch article detail [{url}]: {exc}")
                    continue

                title = detail.get("title", "")
                if not title:
                    continue

                # Parse publish_time from article detail
                pub_time = detail.get("publish_time")
                if pub_time is not None:
                    try:
                        if hasattr(pub_time, "to_pydatetime"):
                            pub_time = pub_time.to_pydatetime()
                        elif isinstance(pub_time, str):
                            from dateutil.parser import parse as dt_parse
                            pub_time = dt_parse(pub_time, dayfirst=True)
                        # vnstock_news may parse DD/MM as MM/DD → swap if far future
                        if pub_time is not None:
                            from datetime import datetime as _dt, timedelta as _td
                            _now = _dt.now(tz=pub_time.tzinfo) if pub_time.tzinfo else _dt.now()
                            _pub_cmp = pub_time.replace(tzinfo=None) if pub_time.tzinfo else pub_time
                            _now_cmp = _now.replace(tzinfo=None) if _now.tzinfo else _now
                            if _pub_cmp > _now_cmp + _td(days=1):
                                if pub_time.day <= 12:
                                    try:
                                        swapped = pub_time.replace(month=pub_time.day, day=pub_time.month)
                                        logger.warning(
                                            "News date fix: %s -> %s (future date swap)",
                                            pub_time.isoformat(), swapped.isoformat(),
                                        )
                                        pub_time = swapped
                                    except ValueError:
                                        pass
                    except Exception:
                        pub_time = None

                symbol = _match_symbol(title, symbols)

                ok = _upsert_news_article(
                    conn=conn,
                    title=title,
                    source_site=site_name,
                    url=url,
                    published_at=pub_time,
                    summary=detail.get("short_description"),
                    content=detail.get("content"),
                    category=detail.get("category"),
                    author=detail.get("author"),
                    symbol=symbol,
                )
                if ok:
                    result["articles_fetched"] += 1
                    if symbol:
                        result["articles_matched"] += 1

            conn.commit()
    except Exception as exc:
        logger.error(f"DB error while storing articles from [{site_name}]: {exc}")
        result["errors"].append(f"{site_name} DB: {exc}")
    finally:
        sys.stdout = old_stdout

    logger.info(
        f"Site [{site_name}]: fetched={result['articles_fetched']}, "
        f"matched={result['articles_matched']}"
    )
    return result


def run_news_crawl(
    symbols: list[str] | None = None,
    triggered_by: str = "manual",
    sites: list[str] | None = None,
) -> dict:
    """Crawl financial news sites, match to symbols, store in DB.

    Args:
        symbols: List of stock tickers to match against. Defaults to watchlist.
        triggered_by: 'manual' or 'scheduler'.
        sites: News sites to crawl. Defaults to DEFAULT_NEWS_SITES.

    Returns:
        Summary dict with status, counts, duration.
    """
    if not settings.news_fetch_enabled:
        logger.info("News fetch disabled via config")
        return {"status": "disabled", "articles_fetched": 0, "articles_matched": 0}

    # Retention cleanup — delete old articles before crawling
    retention_days = settings.news_retention_days
    try:
        deleted = _delete_old_articles(retention_days)
    except Exception:
        deleted = 0

    start = time.time()
    symbols = symbols or get_symbols()
    sites = sites or DEFAULT_NEWS_SITES
    limit = settings.news_max_articles_per_symbol

    logger.info(
        f"News crawl started (triggered_by={triggered_by}, "
        f"sites={sites}, symbols={len(symbols)}, limit={limit})"
    )

    total_fetched = 0
    total_matched = 0
    all_errors = []

    for site in sites:
        site_result = _crawl_site(site, limit=limit, symbols=symbols)
        total_fetched += site_result["articles_fetched"]
        total_matched += site_result["articles_matched"]
        all_errors.extend(site_result["errors"])

    duration_ms = int((time.time() - start) * 1000)
    status = "success" if not all_errors else ("partial" if total_fetched > 0 else "failed")

    logger.info(
        f"News crawl complete: status={status}, fetched={total_fetched}, "
        f"matched={total_matched}, duration={duration_ms}ms"
    )

    return {
        "status": status,
        "triggered_by": triggered_by,
        "articles_deleted": deleted,
        "articles_fetched": total_fetched,
        "articles_matched": total_matched,
        "sites_crawled": sites,
        "duration_ms": duration_ms,
        "errors": all_errors if all_errors else None,
    }


def get_news_for_symbol(symbol: str, days: int = 7) -> list[dict]:
    """Query DB for news articles matched to a symbol.

    Args:
        symbol: Stock ticker (e.g. 'VCB').
        days: Look-back window in days.

    Returns:
        List of article dicts sorted by published_at DESC.
    """
    sql = """
        SELECT id, symbol, title, source_site, url, published_at,
               fetched_at, summary, category, author
        FROM news_articles
        WHERE symbol = %s
          AND fetched_at >= NOW() - INTERVAL '%s days'
        ORDER BY published_at DESC NULLS LAST
        LIMIT 50
    """
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (symbol.upper(), days))
                rows = cur.fetchall()
        return [dict(r) for r in rows]
    except Exception as exc:
        logger.error(f"Failed to query news for [{symbol}]: {exc}")
        return []


def search_news_articles(query: str, limit: int = 10) -> list[dict]:
    """Search news articles by keyword in title or summary.

    Args:
        query: Search keywords.
        limit: Max results (capped at 50).

    Returns:
        List of matching article dicts.
    """
    sql = """
        SELECT id, symbol, title, source_site, url, published_at,
               fetched_at, summary, category, author
        FROM news_articles
        WHERE title ILIKE %s OR summary ILIKE %s
        ORDER BY published_at DESC NULLS LAST
        LIMIT %s
    """
    pattern = f"%{query}%"
    capped = min(limit, 50)
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (pattern, pattern, capped))
                rows = cur.fetchall()
        return [dict(r) for r in rows]
    except Exception as exc:
        logger.error(f"Failed to search news [{query}]: {exc}")
        return []
