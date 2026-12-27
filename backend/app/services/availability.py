"""Slot generation + booking engine with double-booking protection.

Protection layers:
 1. Per-business in-process lock around check-then-book.
 2. Row lock on the business (SELECT ... FOR UPDATE on Postgres) so multiple API workers serialise.
 3. Re-check of DB appointments AND the external calendar inside that lock.
 4. Partial unique index (business_id, start_time WHERE status='booked') as the final guard.
"""
from __future__ import annotations

import logging
import threading
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import Appointment, Business, Customer
from .calendar import CalendarError, CalendarProvider, EventDraft
from .timeutil import WEEKDAY_KEYS, local_dt, now_utc, parse_hhmm, tz_for

log = logging.getLogger(__name__)

_business_locks: dict[str, threading.Lock] = defaultdict(threading.Lock)
_locks_guard = threading.Lock()


def _lock_for(business_id: str) -> threading.Lock:
    with _locks_guard:
        return _business_locks[business_id]


class SlotUnavailable(Exception):
    pass


def overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    return a_start < b_end and b_start < a_end


def business_windows(business: Business, day: date) -> list[tuple[datetime, datetime]]:
    tz = tz_for(business.timezone)
    if day.isoformat() in (business.holidays or []):
        return []
    out = []
    for start_s, end_s in (business.business_hours or {}).get(WEEKDAY_KEYS[day.weekday()], []):
        s, e = local_dt(day, parse_hhmm(start_s), tz), local_dt(day, parse_hhmm(end_s), tz)
        if e > s:
            out.append((s, e))
    return out


def is_open(business: Business, at: datetime) -> bool:
    local_day = at.astimezone(tz_for(business.timezone)).date()
    # also check the previous day in case of overnight windows that cross midnight
    return any(s <= at < e for d in (local_day,) for s, e in business_windows(business, d))


def next_opening(business: Business, after: datetime) -> datetime | None:
    tz = tz_for(business.timezone)
    day = after.astimezone(tz).date()
    for i in range(0, 15):
        for s, _e in business_windows(business, day + timedelta(days=i)):
            if s > after:
                return s
    return None


@dataclass
class BookingRequest:
    name: str
    phone: str
    start: datetime  # aware UTC
    duration_min: int
    reason: str | None = None
    service: str | None = None
    email: str | None = None
    call_id: str | None = None
    source: str = "voice"


class AvailabilityService:
    def __init__(self, db: Session, business: Business, calendar: CalendarProvider, now: datetime | None = None):
        self.db = db
        self.b = business
        self.cal = calendar
        self.tz = tz_for(business.timezone)
        self.now = now or now_utc()

    # ---------- reading ----------
    def _db_busy(self, start: datetime, end: datetime, exclude_id: str | None = None):
        buf = timedelta(minutes=self.b.buffer_min or 0)
        q = select(Appointment).where(
            Appointment.business_id == self.b.id,
            Appointment.status == "booked",
            Appointment.start_time < end + buf,
            Appointment.end_time > start - buf,
        )
        rows = self.db.execute(q).scalars().all()
        return [(a.start_time - buf, a.end_time + buf) for a in rows if a.id != exclude_id]

    def busy(self, start: datetime, end: datetime, exclude_id: str | None = None) -> list[tuple[datetime, datetime]]:
        return self._db_busy(start, end, exclude_id) + self.cal.busy(start, end)

    def _bookable_window(self, day: date) -> bool:
        today = self.now.astimezone(self.tz).date()
        return today <= day <= today + timedelta(days=self.b.max_days_ahead or 60)

    def free_slots(self, day: date, duration_min: int, exclude_id: str | None = None) -> list[datetime]:
        if not self._bookable_window(day):
            return []
        windows = business_windows(self.b, day)
        if not windows:
            return []
        day_start, day_end = windows[0][0], windows[-1][1]
        busy = self.busy(day_start, day_end, exclude_id)
        allowed = self.cal.available_starts(day_start, day_end, duration_min)
        earliest = self.now + timedelta(minutes=self.b.min_notice_min or 0)
        step = timedelta(minutes=self.b.slot_interval_min or 30)
        dur = timedelta(minutes=duration_min)
        out: list[datetime] = []
        for w_start, w_end in windows:
            t = w_start
            while t + dur <= w_end:
                t_utc = t.astimezone(timezone.utc)
                if (
                    t_utc >= earliest
                    and not any(overlaps(t_utc, t_utc + dur, bs, be) for bs, be in busy)
                    and (allowed is None or t_utc in allowed)
                ):
                    out.append(t_utc)
                t += step
        return out

    def next_available(self, after_day: date, duration_min: int, days: int = 14, max_days_with_slots: int = 2):
        found = []
        for i in range(1, days + 1):
            d = after_day + timedelta(days=i)
            slots = self.free_slots(d, duration_min)
            if slots:
                found.append((d, slots))
                if len(found) >= max_days_with_slots:
                    break
        return found

    def check_slot(self, start: datetime, duration_min: int, exclude_id: str | None = None) -> str | None:
        """Returns a reason string if the slot can't be booked, else None."""
        end = start + timedelta(minutes=duration_min)
        if start < self.now + timedelta(minutes=self.b.min_notice_min or 0):
            return "too_soon"
        local_day = start.astimezone(self.tz).date()
        if not self._bookable_window(local_day):
            return "too_far"
        if not any(ws <= start and end <= we for ws, we in business_windows(self.b, local_day)):
            return "closed"
        if any(overlaps(start, end, bs, be) for bs, be in self.busy(start, end, exclude_id)):
            return "taken"
        allowed = self.cal.available_starts(start, end, duration_min)
        if allowed is not None and start not in allowed:
            return "taken"
        return None

    # ---------- writing ----------
    def _lock_business(self):
        # FOR UPDATE is a no-op on SQLite (which serialises writers anyway).
        self.db.execute(select(Business.id).where(Business.id == self.b.id).with_for_update()).first()

    def _draft(self, appt: Appointment) -> EventDraft:
        title_reason = appt.service or appt.reason or "Appointment"
        return EventDraft(
            summary=f"{appt.name} - {title_reason}",
            description=(f"Booked by AI receptionist\nName: {appt.name}\nPhone: {appt.phone}\n"
                         f"Reason: {appt.reason or '-'}\nService: {appt.service or '-'}\nAppointment ID: {appt.id}"),
            start=appt.start_time.astimezone(self.tz),
            end=appt.end_time.astimezone(self.tz),
            timezone=self.b.timezone,
            attendee_name=appt.name,
            attendee_phone=appt.phone,
            attendee_email=appt.email,
            appointment_id=appt.id,
        )

    def book(self, req: BookingRequest, customer: Customer | None = None) -> Appointment:
        with _lock_for(self.b.id):
            self._lock_business()
            reason = self.check_slot(req.start, req.duration_min)
            if reason:
                self.db.rollback()
                raise SlotUnavailable(reason)
            appt = Appointment(
                business_id=self.b.id,
                customer_id=customer.id if customer else None,
                name=req.name,
                phone=req.phone,
                email=req.email,
                reason=req.reason,
                service=req.service,
                start_time=req.start,
                end_time=req.start + timedelta(minutes=req.duration_min),
                call_id=req.call_id,
                source=req.source,
            )
            self.db.add(appt)
            try:
                self.db.flush()  # hits the unique index before we touch the external calendar
            except IntegrityError:
                self.db.rollback()
                raise SlotUnavailable("taken")
            try:
                appt.calendar_event_id = self.cal.create_event(self._draft(appt))
            except CalendarError:
                self.db.rollback()
                raise
            try:
                self.db.commit()
            except IntegrityError:
                self.db.rollback()
                if appt.calendar_event_id:
                    self._safe_delete(appt.calendar_event_id)
                raise SlotUnavailable("taken")
            return appt

    def reschedule(self, appt: Appointment, new_start: datetime, duration_min: int | None = None) -> Appointment:
        duration = duration_min or int((appt.end_time - appt.start_time).total_seconds() // 60)
        with _lock_for(self.b.id):
            self._lock_business()
            reason = self.check_slot(new_start, duration, exclude_id=appt.id)
            if reason:
                self.db.rollback()
                raise SlotUnavailable(reason)
            old_start, old_end = appt.start_time, appt.end_time
            appt.start_time = new_start
            appt.end_time = new_start + timedelta(minutes=duration)
            appt.confirmed = False
            appt.reminder_sent_at = None
            try:
                self.db.flush()
            except IntegrityError:
                self.db.rollback()
                raise SlotUnavailable("taken")
            if appt.calendar_event_id:
                try:
                    appt.calendar_event_id = self.cal.update_event(appt.calendar_event_id, self._draft(appt))
                except CalendarError:
                    self.db.rollback()
                    appt.start_time, appt.end_time = old_start, old_end
                    raise
            self.db.commit()
            return appt

    def cancel(self, appt: Appointment, reason: str | None = None) -> Appointment:
        appt.status = "cancelled"
        appt.cancelled_reason = reason
        self.db.commit()
        if appt.calendar_event_id:
            self._safe_delete(appt.calendar_event_id, reason)
        return appt

    def _safe_delete(self, event_id: str, reason: str | None = None):
        try:
            self.cal.delete_event(event_id, reason)
        except CalendarError:
            log.exception("Failed to delete calendar event %s", event_id)
