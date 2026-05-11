"""Fix news_articles published_at dates that were parsed MM/DD instead of DD/MM.

vnstock_news library interprets dates as US format (MM/DD/YYYY).
Vietnamese websites use DD/MM/YYYY. This script swaps month <-> day
for articles where:
  - published_at is in the future (> now + 1 day)
  - day <= 12 (safety: only swap when it's plausible the day IS a month)

Run: python scripts/fix_news_dates.py
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging
from datetime import datetime, timezone, timedelta
from modules.auth import get_db_connection

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


def main():
    cutoff = datetime.now(timezone.utc) + timedelta(days=1)

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            # Count affected
            cur.execute(
                "SELECT count(*) FROM news_articles "
                "WHERE published_at > %s AND EXTRACT(DAY FROM published_at) <= 12",
                (cutoff,),
            )
            total = cur.fetchone()["count"]
            logger.info("Articles with future dates (day <= 12): %d", total)

            if total == 0:
                logger.info("Nothing to fix.")
                return

            # Swap month <-> day
            cur.execute(
                """
                UPDATE news_articles
                SET published_at =
                    MAKE_TIMESTAMPTZ(
                        EXTRACT(YEAR  FROM published_at)::int,
                        EXTRACT(DAY   FROM published_at)::int,
                        EXTRACT(MONTH FROM published_at)::int,
                        EXTRACT(HOUR  FROM published_at)::int,
                        EXTRACT(MINUTE FROM published_at)::int,
                        FLOOR(EXTRACT(SECOND FROM published_at))::int
                    )
                WHERE published_at > %s
                  AND EXTRACT(DAY FROM published_at) <= 12
                """,
                (cutoff,),
            )
            updated = cur.rowcount
            logger.info("Updated %d rows (month <-> day swap)", updated)

            # Show a few examples
            cur.execute(
                "SELECT id, title, published_at FROM news_articles "
                "ORDER BY published_at DESC NULLS LAST LIMIT 3"
            )
            logger.info("Latest 3 articles after fix:")
            for row in cur.fetchall():
                logger.info("  id=%s date=%s title=%s", row["id"], row["published_at"], row["title"][:60])

        conn.commit()
        logger.info("Commit done.")


if __name__ == "__main__":
    main()
