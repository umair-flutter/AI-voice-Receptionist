"""Implementation of every tool the voice agent can call. Each returns a JSON string for the LLM."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Appointment, Business, Call, Customer, Message, utcnow
from .services import notifications
from .services.availability import AvailabilityService, BookingRequest, SlotUnavailable
from .services.calendar import CalendarError
from .services.phone import normalize_phone, speakable_phone
from .services.providers import providers
from .services.timeutil import iso_local, parse_date, parse_start_time, speak_date, speak_datetime, speak_time, tz_for

log = logging.getLogger(__name__)

MUTATING_TOOLS = {"book_appointment", "reschedule_appointment", "cancel_appointment", "take_message", "confirm_appointment"}
MAX_SLOTS_SPOKEN = 8


@dataclass
class ToolContext:
    db: Session
    business: Business
    call_id: str | None
    caller_phone: str | None  # E.164 from the phone network
    now: datetime


def _ok(**kw) -> str:
    return json.dumps({"success": True, **kw})


def _err(message: str, **kw) -> str:
    return json.dumps({"success": False, "error": message, **kw})


# ---------------- helpers ----------------
def _service_duration(b: Business, service: str | None, duration_min: int | None) -> tuple[int, str | None]:
    if duration_min and 5 <= int(duration_min) <= 480:
        return int(duration_min), service
    if service:
        s_low = service.lower().strip()
        best: tuple[int, int, dict] | None = None  # (rank, name length, service)
        for s in b.services or []:
            name = str(s.get("name", "")).lower().strip()
            if not name:
                continue
            if name == s_low:
                rank = 0
            elif name in s_low:
                rank = 1  # caller said more than the service name ("a cleaning please")
            elif s_low in name:
                rank = 2  # caller said part of a longer name; prefer the shortest such name
            else:
                continue
            cand = (rank, len(name), s)
            if best is None or cand[:2] < best[:2]:
                best = cand
        if best:
            s = best[2]
            return int(s.get("duration_min") or b.slot_duration_min), s.get("name")
    return b.slot_duration_min, service


def _phone(ctx: ToolContext, raw: str | None) -> str | None:
    return normalize_phone(raw, ctx.business.country) if raw else ctx.caller_phone


def upsert_customer(db: Session, b: Business, phone: str, name: str | None = None, email: str | None = None) -> Customer:
    c = db.execute(select(Customer).where(Customer.business_id == b.id, Customer.phone == phone)).scalar_one_or_none()
    if not c:
        c = Customer(business_id=b.id, phone=phone)
        db.add(c)
    if name:
        c.name = name.strip().title() if name.islower() else name.strip()
    if email:
        c.email = email
    c.last_seen = utcnow()
    db.flush()
    return c


def tag_call(ctx: ToolContext, tag: str, customer_name: str | None = None) -> None:
    if not ctx.call_id:
        return
    call = ctx.db.get(Call, ctx.call_id)
    if not call:
        call = Call(id=ctx.call_id, business_id=ctx.business.id, customer_phone=ctx.caller_phone,
                    started_at=ctx.now, tags=[])
        ctx.db.add(call)
    tags = list(call.tags or [])
    if tag not in tags:
        tags.append(tag)
    call.tags = tags
    if customer_name and not call.customer_name:
        call.customer_name = customer_name


def _filter_time_of_day(slots: list[datetime], tz, tod: str | None) -> list[datetime]:
    if not tod or tod == "any":
        return slots
    ranges = {"morning": (0, 12), "afternoon": (12, 17), "evening": (17, 24)}
    lo, hi = ranges.get(tod, (0, 24))
    return [s for s in slots if lo <= s.astimezone(tz).hour < hi]


def _spread(slots: list[datetime], n: int) -> list[datetime]:
    if len(slots) <= n:
        return slots
    step = len(slots) / n
    return [slots[int(i * step)] for i in range(n)]


def _slot_payload(slots: list[datetime], tz) -> list[dict]:
    return [{"time": speak_time(s, tz), "start_time": iso_local(s, tz)} for s in slots]


def _alternatives(svc: AvailabilityService, day, duration: int) -> list[dict]:
    tz = svc.tz
    out = []
    same_day = svc.free_slots(day, duration)
    if same_day:
        out.append({"date": speak_date(day), "slots": _slot_payload(_spread(same_day, 4), tz)})
    for d, slots in svc.next_available(day, duration, max_days_with_slots=2 if not same_day else 1):
        out.append({"date": speak_date(d), "slots": _slot_payload(_spread(slots, 4), tz)})
    return out


REASON_TEXT = {
    "too_soon": "That time is too soon or already in the past.",
    "too_far": "That date is too far in the future to book.",
    "closed": "The office is closed at that time.",
    "taken": "Sorry, that time was just taken.",
}


# ---------------- tools ----------------
def check_availability(ctx: ToolContext, date: str = "", duration_min: int | None = None, service: str | None = None,
                       time_of_day: str | None = None, **_) -> str:
    b = ctx.business
    tz = tz_for(b.timezone)
    day = parse_date(date, tz, ctx.now)
    if not day:
        return _err("Could not understand the date. Ask the caller for the date again.")
    duration, service_name = _service_duration(b, service, duration_min)
    svc = AvailabilityService(ctx.db, b, providers.calendar_for(b), ctx.now)
    try:
        slots = svc.free_slots(day, duration)
        filtered = _filter_time_of_day(slots, tz, time_of_day)
        if filtered:
            return _ok(
                date=day.isoformat(), day=speak_date(day), duration_min=duration, service=service_name,
                total_open=len(filtered), slots=_slot_payload(_spread(filtered, MAX_SLOTS_SPOKEN), tz),
                instructions="Offer two or three of these times. Use start_time exactly when booking.",
            )
        nxt = svc.next_available(day, duration)
        alt_same_day = _slot_payload(_spread(slots, 4), tz) if slots else []
        return _ok(
            date=day.isoformat(), day=speak_date(day), duration_min=duration, slots=[],
            message=f"No openings on {speak_date(day)}" + (f" in the {time_of_day}" if time_of_day and time_of_day != 'any' else "") + ".",
            other_times_same_day=alt_same_day,
            next_available=[{"date": d.isoformat(), "day": speak_date(d), "slots": _slot_payload(_spread(s, 4), tz)} for d, s in nxt],
            instructions="Tell the caller there is nothing then and offer the nearest alternatives.",
        )
    except CalendarError:
        log.exception("Calendar error in check_availability")
        return _err("The calendar is temporarily unavailable. Apologise and offer to take a message so staff can call back to book.")


def book_appointment(ctx: ToolContext, name: str = "", start_time: str = "", reason: str = "", phone: str | None = None,
                     service: str | None = None, duration_min: int | None = None, email: str | None = None, **_) -> str:
    b = ctx.business
    tz = tz_for(b.timezone)
    if not name.strip():
        return _err("Missing the caller's name. Ask for it.")
    e164 = _phone(ctx, phone)
    if not e164:
        return _err("The phone number is not valid. Ask the caller to repeat their phone number.")
    start = parse_start_time(start_time, tz)
    if not start:
        return _err("Invalid start_time. Call check_availability and use a start_time it returns.")
    duration, service_name = _service_duration(b, service, duration_min)
    customer = upsert_customer(ctx.db, b, e164, name, email)
    ctx.db.commit()
    svc = AvailabilityService(ctx.db, b, providers.calendar_for(b), ctx.now)
    try:
        appt = svc.book(BookingRequest(name=name.strip(), phone=e164, start=start, duration_min=duration,
                                       reason=reason, service=service_name, email=email, call_id=ctx.call_id), customer)
    except SlotUnavailable as e:
        return _err(REASON_TEXT.get(str(e), "That time is not available."),
                    alternatives=_alternatives(svc, start.astimezone(tz).date(), duration),
                    instructions="Apologise and offer these alternatives. Do not say it is booked.")
    except CalendarError:
        log.exception("Calendar error while booking")
        return _err("The calendar system had an error, so it is NOT booked. Apologise, take a message with take_message "
                    "including the requested time, and say staff will call to confirm.")
    tag_call(ctx, "booked", appt.name)
    ctx.db.commit()
    sms_ok = notifications.booking_confirmation(ctx.db, b, appt)
    notifications.notify_owner_appointment_change(b, appt, "booked")
    return _ok(
        appointment_id=appt.id,
        confirmed_time=speak_datetime(appt.start_time, tz),
        name=appt.name,
        phone_spoken=speakable_phone(appt.phone),
        sms_sent=sms_ok,
        instructions="Confirm the day and time, tell them a text confirmation is on its way" + ("" if sms_ok else " (actually SMS failed, so do not mention a text)") + ", and ask if there is anything else.",
    )


def _upcoming_for_phone(ctx: ToolContext, phone: str) -> list[Appointment]:
    q = (select(Appointment)
         .where(Appointment.business_id == ctx.business.id, Appointment.phone == phone,
                Appointment.status == "booked", Appointment.start_time >= ctx.now - timedelta(hours=1))
         .order_by(Appointment.start_time))
    return list(ctx.db.execute(q).scalars().all())


def find_appointment(ctx: ToolContext, phone: str | None = None, **_) -> str:
    e164 = _phone(ctx, phone)
    if not e164:
        return _err("No valid phone number. Ask for the phone number the appointment was booked under.")
    tz = tz_for(ctx.business.timezone)
    appts = _upcoming_for_phone(ctx, e164)
    if not appts:
        return _ok(appointments=[], message="No upcoming appointments found for that number. Ask if it might be under a different number.")
    return _ok(appointments=[{
        "appointment_id": a.id, "name": a.name, "when": speak_datetime(a.start_time, tz),
        "service": a.service or a.reason, "confirmed": a.confirmed,
    } for a in appts[:5]])


def _load_owned(ctx: ToolContext, appointment_id: str) -> Appointment | None:
    a = ctx.db.get(Appointment, appointment_id)
    if not a or a.business_id != ctx.business.id or a.status != "booked":
        return None
    return a


def reschedule_appointment(ctx: ToolContext, appointment_id: str = "", new_start_time: str = "", **_) -> str:
    b = ctx.business
    tz = tz_for(b.timezone)
    appt = _load_owned(ctx, appointment_id)
    if not appt:
        return _err("Appointment not found. Call find_appointment first.")
    start = parse_start_time(new_start_time, tz)
    if not start:
        return _err("Invalid new_start_time. Use a start_time from check_availability.")
    svc = AvailabilityService(ctx.db, b, providers.calendar_for(b), ctx.now)
    old = speak_datetime(appt.start_time, tz)
    try:
        svc.reschedule(appt, start)
    except SlotUnavailable as e:
        duration = int((appt.end_time - appt.start_time).total_seconds() // 60)
        return _err(REASON_TEXT.get(str(e), "That time is not available."),
                    alternatives=_alternatives(svc, start.astimezone(tz).date(), duration))
    except CalendarError:
        log.exception("Calendar error while rescheduling")
        return _err("Calendar error; the appointment was NOT moved. Offer to take a message.")
    tag_call(ctx, "rescheduled", appt.name)
    ctx.db.commit()
    notifications.reschedule_confirmation(ctx.db, b, appt)
    notifications.notify_owner_appointment_change(b, appt, f"rescheduled (was {old})")
    return _ok(appointment_id=appt.id, old_time=old, new_time=speak_datetime(appt.start_time, tz))


def cancel_appointment(ctx: ToolContext, appointment_id: str = "", reason: str | None = None, **_) -> str:
    b = ctx.business
    appt = _load_owned(ctx, appointment_id)
    if not appt:
        return _err("Appointment not found or already cancelled. Call find_appointment first.")
    AvailabilityService(ctx.db, b, providers.calendar_for(b), ctx.now).cancel(appt, reason)
    tag_call(ctx, "cancelled", appt.name)
    ctx.db.commit()
    notifications.cancellation_confirmation(ctx.db, b, appt)
    notifications.notify_owner_appointment_change(b, appt, "cancelled")
    return _ok(cancelled_time=speak_datetime(appt.start_time, tz_for(b.timezone)),
               instructions="Confirm the cancellation and offer to book a new time.")


def confirm_appointment(ctx: ToolContext, appointment_id: str = "", **_) -> str:
    appt = _load_owned(ctx, appointment_id)
    if not appt:
        return _err("Appointment not found.")
    appt.confirmed = True
    tag_call(ctx, "confirmed", appt.name)
    ctx.db.commit()
    return _ok(when=speak_datetime(appt.start_time, tz_for(ctx.business.timezone)))


def take_message(ctx: ToolContext, name: str = "", message: str = "", phone: str | None = None, urgent: bool = False, **_) -> str:
    b = ctx.business
    urgent = urgent if isinstance(urgent, bool) else str(urgent).strip().lower() in ("true", "1", "yes")
    if not message.strip():
        return _err("The message is empty. Ask what they would like to pass on.")
    e164 = _phone(ctx, phone) or (phone or "unknown")
    m = Message(business_id=b.id, call_id=ctx.call_id, name=(name or "Unknown caller").strip(), phone=e164,
                message=message.strip(), urgent=bool(urgent))
    ctx.db.add(m)
    if e164 != "unknown" and e164.startswith("+"):
        upsert_customer(ctx.db, b, e164, name or None)
    tag_call(ctx, "message", m.name)
    ctx.db.commit()
    notifications.notify_owner_message(b, m)
    return _ok(message_id=m.id, instructions="Tell the caller their message was passed on and someone will call back" +
               (" as soon as possible." if urgent else " soon."))


TOOLS = {
    "check_availability": check_availability,
    "book_appointment": book_appointment,
    "find_appointment": find_appointment,
    "reschedule_appointment": reschedule_appointment,
    "cancel_appointment": cancel_appointment,
    "confirm_appointment": confirm_appointment,
    "take_message": take_message,
}


def run_tool(ctx: ToolContext, name: str, args: dict) -> str:
    fn = TOOLS.get(name)
    if not fn:
        return _err(f"Unknown tool {name}.")
    try:
        return fn(ctx, **(args or {}))
    except TypeError as e:
        log.warning("Bad tool arguments for %s: %s", name, e)
        return _err("Invalid arguments for this tool.")
    except Exception:
        log.exception("Tool %s crashed", name)
        ctx.db.rollback()
        return _err("Something went wrong on our side. Apologise and offer to take a message.")
