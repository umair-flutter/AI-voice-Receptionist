import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app import db as dbmod
from app.models import Appointment, Business, Call
from app.seed import seed_demo
from app.services.availability import AvailabilityService, BookingRequest, SlotUnavailable
from app.services.calendar import LocalCalendar
from app.services.providers import providers
from app.services.timeutil import tz_for

from .helpers import CALLER, OTHER, future_weekday, tool

NY = tz_for("America/New_York")


def _first_slot(client, d=None, **kw):
    d = d or future_weekday()
    res = tool(client, "check_availability", {"date": d.isoformat(), **kw})
    assert res["success"] and res["slots"], res
    return res


def test_check_then_book_happy_path(client, db, calendar):
    avail = _first_slot(client, service="Cleaning")
    assert avail["duration_min"] == 30
    slot = avail["slots"][0]["start_time"]
    res = tool(client, "book_appointment", {"name": "Jenny Tutone", "start_time": slot, "reason": "cleaning",
                                            "service": "Cleaning"})
    assert res["success"], res
    appt = db.get(Appointment, res["appointment_id"])
    assert appt.phone == CALLER  # defaulted to the caller ID
    assert appt.start_time.astimezone(NY).strftime("%Y-%m-%dT%H:%M") == slot
    assert appt.end_time - appt.start_time == timedelta(minutes=30)
    assert appt.calendar_event_id == "evt-1" and len(calendar.created) == 1
    # SMS confirmation to the caller (no visit reason in it), email to owner
    sms = providers.sms.sent[-1]
    assert sms["to"] == CALLER and "Bright Smile Dental" in sms["body"] and "cleaning" not in sms["body"].lower()
    assert any("Appointment booked" in e["subject"] for e in providers.email.sent)
    # call tagged as booked
    assert "booked" in db.get(Call, "call-1").tags


def test_service_duration_used(client):
    res = _first_slot(client, service="teeth whitening")
    assert res["duration_min"] == 60 and res["service"] == "Teeth whitening"


def test_never_double_books(client, db):
    slot = _first_slot(client)["slots"][0]["start_time"]
    first = tool(client, "book_appointment", {"name": "A Person", "start_time": slot, "reason": "x"})
    second = tool(client, "book_appointment", {"name": "B Person", "phone": OTHER, "start_time": slot, "reason": "y"},
                  call_id="call-2", caller=OTHER)
    assert first["success"] and not second["success"]
    assert "taken" in second["error"]
    assert second["alternatives"], "should offer alternatives"
    assert slot not in [s["start_time"] for alt in second["alternatives"] for s in alt["slots"]]
    count = db.execute(select(Appointment).where(Appointment.status == "booked")).scalars().all()
    assert len(count) == 1
    # and the slot no longer shows as available
    again = tool(client, "check_availability", {"date": slot[:10]})
    assert slot not in [s["start_time"] for s in again["slots"]]


def test_overlapping_longer_booking_rejected(client):
    d = future_weekday()
    slot_930, slot_900 = f"{d}T09:30", f"{d}T09:00"
    assert tool(client, "book_appointment", {"name": "A", "start_time": slot_930, "reason": "x"})["success"]
    res = tool(client, "book_appointment", {"name": "B", "phone": OTHER, "start_time": slot_900, "reason": "y",
                                            "duration_min": 60}, caller=OTHER, call_id="c2")
    assert not res["success"]


def test_external_calendar_conflict_rejected(client, calendar):
    d = future_weekday()
    ten = datetime(d.year, d.month, d.day, 10, tzinfo=NY)
    calendar.busy_blocks = [(ten.astimezone(timezone.utc), (ten + timedelta(minutes=30)).astimezone(timezone.utc))]
    res = tool(client, "book_appointment", {"name": "A", "start_time": f"{d.isoformat()}T10:00", "reason": "x"})
    assert not res["success"]


def test_idempotent_retry(client, db):
    slot = _first_slot(client)["slots"][0]["start_time"]
    args = {"name": "Jenny", "start_time": slot, "reason": "x"}
    r1 = tool(client, "book_appointment", args, tool_call_id="tc-1")
    r2 = tool(client, "book_appointment", args, tool_call_id="tc-1")
    assert r1 == r2 and r1["success"]
    assert len(db.execute(select(Appointment)).scalars().all()) == 1


def test_rejects_closed_past_and_bad_input(client):
    d = future_weekday()
    assert "closed" in tool(client, "book_appointment", {"name": "A", "start_time": f"{d}T07:00", "reason": "x"})["error"]
    past = (datetime.now(NY) - timedelta(days=2)).strftime("%Y-%m-%dT10:00")
    assert not tool(client, "book_appointment", {"name": "A", "start_time": past, "reason": "x"})["success"]
    assert not tool(client, "book_appointment", {"name": "A", "start_time": "next week", "reason": "x"})["success"]
    assert not tool(client, "book_appointment", {"name": "A", "phone": "12", "start_time": f"{d}T10:00", "reason": "x"})["success"]
    assert not tool(client, "check_availability", {"date": "someday"})["success"]


def test_no_slots_offers_next_available(client):
    d = future_weekday()
    sunday = d + timedelta(days=(6 - d.weekday()))
    res = tool(client, "check_availability", {"date": sunday.isoformat()})
    assert res["success"] and res["slots"] == [] and res["next_available"]


def test_time_of_day_filter(client):
    res = _first_slot(client, time_of_day="afternoon")
    assert all(int(s["start_time"][11:13]) >= 12 for s in res["slots"])


def test_find_reschedule_cancel(client, db, calendar):
    avail = _first_slot(client)
    tool(client, "book_appointment", {"name": "Jenny", "start_time": avail["slots"][0]["start_time"], "reason": "x"})
    found = tool(client, "find_appointment", {}, call_id="call-9")
    assert len(found["appointments"]) == 1
    appt_id = found["appointments"][0]["appointment_id"]

    new_slot = avail["slots"][3]["start_time"]
    res = tool(client, "reschedule_appointment", {"appointment_id": appt_id, "new_start_time": new_slot}, call_id="call-9")
    assert res["success"], res
    a = db.get(Appointment, appt_id)
    db.refresh(a)
    assert a.start_time.astimezone(NY).strftime("%Y-%m-%dT%H:%M") == new_slot

    assert tool(client, "confirm_appointment", {"appointment_id": appt_id}, call_id="call-9")["success"]
    res = tool(client, "cancel_appointment", {"appointment_id": appt_id}, call_id="call-9")
    assert res["success"]
    db.refresh(a)
    assert a.status == "cancelled" and calendar.deleted == ["evt-1"]
    # the freed slot is bookable again
    assert tool(client, "book_appointment", {"name": "Other", "phone": OTHER, "start_time": new_slot, "reason": "y"},
                caller=OTHER, call_id="c3")["success"]


def test_cannot_touch_other_business_appointment(client, db):
    db.add(Business(id="other-biz", name="Other"))
    db.commit()
    slot = _first_slot(client)["slots"][0]["start_time"]
    appt_id = tool(client, "book_appointment", {"name": "J", "start_time": slot, "reason": "x"})["appointment_id"]
    body = {"message": {"type": "tool-calls", "call": {"id": "x", "metadata": {"business_id": "other-biz"}},
                        "toolCallList": [{"id": "t", "name": "cancel_appointment", "arguments": {"appointment_id": appt_id}}]}}
    import json
    res = json.loads(client.post("/vapi/tools", json=body).json()["results"][0]["result"])
    assert not res["success"]


def test_concurrent_bookings_same_slot(tmp_path):
    """Many simultaneous callers grabbing the same slot: exactly one wins."""
    dbmod.configure_database(f"sqlite:///{tmp_path / 'race.db'}")
    dbmod.init_db()
    with dbmod.session_scope() as s:
        seed_demo(s)
    d = future_weekday()
    start = datetime(d.year, d.month, d.day, 11, tzinfo=NY).astimezone(timezone.utc)
    wins, losses = [], []

    def worker(i):
        s = dbmod.SessionLocal()
        try:
            b = s.get(Business, "bright-smile-dental")
            AvailabilityService(s, b, LocalCalendar()).book(
                BookingRequest(name=f"P{i}", phone=f"+1415867{5300 + i}", start=start, duration_min=30))
            wins.append(i)
        except SlotUnavailable:
            losses.append(i)
        finally:
            s.close()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(wins) == 1 and len(losses) == 7
