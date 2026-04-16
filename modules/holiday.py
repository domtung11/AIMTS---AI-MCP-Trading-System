"""
Holiday calendar for Vietnamese stock exchange.

Reads holidays.json (manually updated each year).
Used by scheduler.py to skip non-trading days.
"""

import json
import logging
from datetime import date
from pathlib import Path

logger = logging.getLogger(__name__)

HOLIDAYS_PATH = Path(__file__).parent.parent / "holidays.json"


def load_holidays(year: int | None = None) -> set[str]:
    """
    Load holiday dates for a given year from holidays.json.

    Args:
        year: Calendar year (default: current year)

    Returns:
        Set of date strings in YYYY-MM-DD format.
        Returns empty set if year not found (logs a warning).
    """
    target_year = str(year or date.today().year)

    if not HOLIDAYS_PATH.exists():
        logger.error(f"holidays.json not found at {HOLIDAYS_PATH}")
        return set()

    with open(HOLIDAYS_PATH, encoding="utf-8") as f:
        data = json.load(f)

    if target_year not in data:
        logger.warning(
            f"No holiday data for year {target_year} in holidays.json — "
            f"scheduler will only skip weekends. "
            f"Please update holidays.json for {target_year}."
        )
        return set()

    holidays = set(data[target_year])
    logger.debug(f"Loaded {len(holidays)} holidays for {target_year}")
    return holidays


def is_trading_day(check_date: date | None = None) -> tuple[bool, str]:
    """
    Check if a given date is a Vietnamese stock exchange trading day.

    Args:
        check_date: Date to check (default: today)

    Returns:
        Tuple of (is_trading_day: bool, reason: str)
        reason explains why it's not a trading day, or 'Trading day' if it is.

    Examples:
        is_trading_day()  → (False, "Weekend: Sunday")
        is_trading_day(date(2025, 1, 29))  → (False, "Public holiday: Tet New Year (lunar 1/1)")
        is_trading_day(date(2025, 3, 3))   → (True, "Trading day")
    """
    target = check_date or date.today()
    date_str = target.isoformat()

    # ── Check weekend ──────────────────────────────────────────────────────
    weekday = target.weekday()  # 0=Mon, 6=Sun
    if weekday == 5:
        return False, f"Weekend: Saturday ({date_str})"
    if weekday == 6:
        return False, f"Weekend: Sunday ({date_str})"

    # ── Check public holiday ───────────────────────────────────────────────
    holidays = load_holidays(target.year)
    if date_str in holidays:
        # Try to get the holiday name from _notes
        note = _get_holiday_note(target)
        reason = f"Public holiday: {note}" if note else f"Public holiday ({date_str})"
        return False, reason

    return True, f"Trading day ({date_str})"


def _get_holiday_note(check_date: date) -> str | None:
    """Look up the holiday name from the _notes section."""
    year_str = str(check_date.year)
    notes_key = f"{year_str}_notes"
    date_str = check_date.isoformat()

    try:
        with open(HOLIDAYS_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data.get(notes_key, {}).get(date_str)
    except Exception:
        return None


def get_trading_days(start_date: date, end_date: date) -> list[date]:
    """
    Return all trading days between start and end (inclusive).

    Filters out weekends and Vietnamese public holidays.
    Used by gap-fill to compute expected trading dates.

    Args:
        start_date: First date of the range
        end_date:   Last date of the range

    Returns:
        Sorted list of dates that are trading days.
    """
    from datetime import timedelta

    result = []
    current = start_date
    while current <= end_date:
        is_td, _ = is_trading_day(current)
        if is_td:
            result.append(current)
        current += timedelta(days=1)
    return result


def get_upcoming_holidays(days_ahead: int = 30) -> list[dict]:
    """
    Return upcoming holidays within the next N days.
    Useful for get_scheduler_status tool to warn about upcoming closures.

    Returns:
        List of dicts with keys: date, name, days_until
    """
    from datetime import timedelta

    today = date.today()
    result = []

    # Check both current year and next year (handles year boundary)
    for year in {today.year, today.year + 1}:
        holidays = load_holidays(year)
        notes_key = f"{year}_notes"

        try:
            with open(HOLIDAYS_PATH, encoding="utf-8") as f:
                data = json.load(f)
            notes = data.get(notes_key, {})
        except Exception:
            notes = {}

        for date_str in holidays:
            holiday_date = date.fromisoformat(date_str)
            days_until = (holiday_date - today).days
            if 0 <= days_until <= days_ahead:
                result.append({
                    "date": date_str,
                    "name": notes.get(date_str, "Public holiday"),
                    "days_until": days_until,
                })

    result.sort(key=lambda x: x["date"])
    return result
