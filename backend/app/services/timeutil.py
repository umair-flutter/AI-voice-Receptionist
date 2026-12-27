"""Timezone + date parsing helpers. All storage is UTC; all speech is in the business's local time."""
import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

WEEKDAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WEEKDAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def tz_for(name: str) -> ZoneInfo:
    return ZoneInfo(name)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def parse_hhmm(value: str) -> time:
    h, m = value.strip().split(":")
    return time(int(h), int(m))


def local_dt(day: date, t: time, tz: ZoneInfo) -> datetime:
    """Combine a local wall-clock date+time in tz into an aware datetime (handles DST via zoneinfo)."""
    naive = datetime.combine(day, t)
    aware = naive.replace(tzinfo=tz)
    # Normalise non-existent wall times (spring-forward gap) by round-tripping through UTC.
    return aware.astimezone(timezone.utc).astimezone(tz)


def parse_date(value: str, tz: ZoneInfo, now: datetime | None = None) -> date | None:
    """Parse what the LLM sends for a date. Prefers ISO, tolerates a few natural phrases."""
    if not value:
        return None
    now = (now or now_utc()).astimezone(tz)
    today = now.date()
    v = value.strip().lower()

    # ISO date or ISO datetime
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", v)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    if v in ("today", "this afternoon", "this morning", "tonight"):
        return today
    if v in ("tomorrow", "tmrw", "tomorrow morning", "tomorrow afternoon"):
        return today + timedelta(days=1)
    if v in ("day after tomorrow",):
        return today + timedelta(days=2)
    m = re.match(r"^(next |this |on )?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)$", v)
    if m:
        target = WEEKDAY_NAMES.index(m.group(2))
        delta = (target - today.weekday()) % 7
        if delta == 0 or m.group(1) == "next ":
            delta = delta or 7
        return today + timedelta(days=delta)
    # US-style M/D or M/D/YYYY
    m = re.match(r"^(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?$", v)
    if m:
        year = int(m.group(3)) if m.group(3) else today.year
        if year < 100:
            year += 2000
        try:
            d = date(year, int(m.group(1)), int(m.group(2)))
        except ValueError:
            return None
        if not m.group(3) and d < today:
            d = date(year + 1, d.month, d.day)
        return d
    return None


def parse_start_time(value: str, tz: ZoneInfo) -> datetime | None:
    """Parse a slot start. Naive values are interpreted in the business timezone."""
    if not value:
        return None
    v = value.strip().replace(" ", "T", 1) if re.match(r"^\d{4}-\d{2}-\d{2} \d", value.strip()) else value.strip()
    if v.endswith("Z"):
        v = v[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(v)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = local_dt(dt.date(), dt.time(), tz)
    return dt.astimezone(timezone.utc)


def speak_time(dt: datetime, tz: ZoneInfo) -> str:
    local = dt.astimezone(tz)
    return local.strftime("%I:%M %p").lstrip("0")


def speak_date(d: date) -> str:
    return f"{d.strftime('%A, %B')} {d.day}"


def speak_datetime(dt: datetime, tz: ZoneInfo) -> str:
    local = dt.astimezone(tz)
    return f"{speak_date(local.date())} at {speak_time(local, tz)}"


def iso_local(dt: datetime, tz: ZoneInfo) -> str:
    """Local wall-clock ISO without offset, e.g. 2026-12-02T09:30 — easy for the LLM to echo back."""
    return dt.astimezone(tz).strftime("%Y-%m-%dT%H:%M")


def parse_iso_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        v = value.replace("Z", "+00:00")
        dt = datetime.fromisoformat(v)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, AttributeError):
        return None
