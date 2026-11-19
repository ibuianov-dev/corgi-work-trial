"""Time. Timestamps are stored in UTC; business dates are US Eastern.

US markets and ACH settle on New York time, so a deposit at 6pm Pacific on Nov 18 is a
Nov 18 business event even though it is already Nov 19 in UTC. Every place that turns a
timestamp into a date (effective dates, "as of", price lookups) goes through here.
"""

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

BUSINESS_TZ = ZoneInfo("America/New_York")


def now() -> datetime:
    return datetime.now(UTC)


def business_date(ts: datetime) -> date:
    return ts.astimezone(BUSINESS_TZ).date()


def start_of_business_day(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=BUSINESS_TZ)
