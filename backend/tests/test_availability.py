from datetime import date, datetime, timedelta, timezone

from app.models import Appointment, Business
from app.services.availability import AvailabilityService, is_open
from app.services.timeutil import parse_date, parse_start_time, tz_for

from .helpers import future_weekday

NY = tz_for("America/New_York")


def _svc(db, calendar, now=None):
    b = db.get(Business, "bright-smile-dental")
    return b, AvailabilityService(db, b, calendar, now or datetime.now(timezone.utc))


def test_full_day_of_slots(db, calendar):
    b, svc = _svc(db, calendar)
    d = future_weekday()
    slots = svc.free_slots(d, 30)
    assert len(slots) == 16  # 9:00 .. 16:30
    assert slots[0].astimezone(NY).hour == 9
    assert (slots[-1] + timedelta(minutes=30)).astimezone(NY).hour == 17


def test_closed_sunday_and_holiday(db, calendar):
    b, svc = _svc(db, calendar)
    d = future_weekday()
    sunday = d + timedelta(days=(6 - d.weekday()))
    assert svc.free_slots(sunday, 30) == []
    b.holidays = [d.isoformat()]
    assert svc.free_slots(d, 30) == []


def test_timezone_winter_and_dst(db, calendar):
    b, _ = _svc(db, calendar)
    b.max_days_ahead = 800
    now = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
    svc = AvailabilityService(db, b, calendar, now)
    winter = svc.free_slots(date(2026, 12, 2), 30)  # EST, UTC-5
    assert winter[0] == datetime(2026, 12, 2, 14, 0, tzinfo=timezone.utc)
    summer = svc.free_slots(date(2027, 3, 16), 30)  # EDT, UTC-4 (DST began 2027-03-14)
    assert summer[0] == datetime(2027, 3, 16, 13, 0, tzinfo=timezone.utc)


def test_other_timezone_business(db, calendar):
    b, _ = _svc(db, calendar)
    b.timezone = "Europe/London"
    now = datetime(2026, 11, 30, 6, tzinfo=timezone.utc)
    svc = AvailabilityService(db, b, calendar, now)
    slots = svc.free_slots(date(2026, 12, 2), 30)
    assert slots[0] == datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc)


def test_external_busy_and_db_appointments_block_slots(db, calendar):
    b, svc = _svc(db, calendar)
    d = future_weekday()
    ten = datetime(d.year, d.month, d.day, 10, tzinfo=NY).astimezone(timezone.utc)
    calendar.busy_blocks = [(ten, ten + timedelta(minutes=60))]  # 10:00-11:00 busy in Google
    db.add(Appointment(business_id=b.id, name="X", phone="+14158675309",
                       start_time=ten + timedelta(hours=3), end_time=ten + timedelta(hours=3, minutes=30)))
    db.commit()
    starts = {s.astimezone(NY).strftime("%H:%M") for s in svc.free_slots(d, 30)}
    assert "10:00" not in starts and "10:30" not in starts and "13:00" not in starts
    assert "09:30" in starts and "11:00" in starts and "13:30" in starts


def test_long_service_does_not_overflow_closing(db, calendar):
    b, svc = _svc(db, calendar)
    slots = svc.free_slots(future_weekday(), 60)
    assert (slots[-1] + timedelta(minutes=60)).astimezone(NY).hour == 17


def test_min_notice(db, calendar):
    b, _ = _svc(db, calendar)
    d = future_weekday()
    now = datetime(d.year, d.month, d.day, 10, 10, tzinfo=NY).astimezone(timezone.utc)
    svc = AvailabilityService(db, b, calendar, now)
    first = svc.free_slots(d, 30)[0].astimezone(NY)
    assert (first.hour, first.minute) == (11, 30)  # 10:10 + 60 min notice -> 11:30


def test_check_slot_reasons(db, calendar):
    b, svc = _svc(db, calendar)
    d = future_weekday()
    assert svc.check_slot(datetime(d.year, d.month, d.day, 8, tzinfo=NY), 30) == "closed"
    assert svc.check_slot(datetime(d.year, d.month, d.day, 16, 45, tzinfo=NY), 30) == "closed"
    assert svc.check_slot(datetime.now(timezone.utc) - timedelta(days=1), 30) == "too_soon"
    assert svc.check_slot(datetime.now(timezone.utc) + timedelta(days=400), 30) == "too_far"
    assert svc.check_slot(datetime(d.year, d.month, d.day, 9, tzinfo=NY), 30) is None


def test_date_parsing():
    now = datetime(2026, 11, 30, 15, tzinfo=timezone.utc)  # Monday
    assert parse_date("2026-12-03", NY, now) == date(2026, 12, 3)
    assert parse_date("tomorrow", NY, now) == date(2026, 12, 1)
    assert parse_date("Friday", NY, now) == date(2026, 12, 4)
    assert parse_date("next monday", NY, now) == date(2026, 12, 7)
    assert parse_date("12/24", NY, now) == date(2026, 12, 24)
    assert parse_date("garbage", NY, now) is None


def test_start_time_parsing():
    assert parse_start_time("2026-12-02T09:30", NY) == datetime(2026, 12, 2, 14, 30, tzinfo=timezone.utc)
    assert parse_start_time("2026-12-02T09:30:00-05:00", NY) == datetime(2026, 12, 2, 14, 30, tzinfo=timezone.utc)
    assert parse_start_time("2026-12-02T14:30:00Z", NY) == datetime(2026, 12, 2, 14, 30, tzinfo=timezone.utc)
    assert parse_start_time("nope", NY) is None


def test_is_open(db):
    b = db.get(Business, "bright-smile-dental")
    assert is_open(b, datetime(2026, 12, 2, 15, tzinfo=timezone.utc))  # Wed 10:00 EST
    assert not is_open(b, datetime(2026, 12, 2, 23, tzinfo=timezone.utc))  # Wed 18:00 EST
    assert not is_open(b, datetime(2026, 12, 6, 15, tzinfo=timezone.utc))  # Sunday
