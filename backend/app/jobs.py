"""Background jobs: appointment reminders (SMS + optional outbound AI call)."""
from __future__ import annotations

import logging
import threading
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .assistant import build_assistant
from .db import SessionLocal
from .models import Appointment, Business, utcnow
from .services import notifications
from .services.providers import providers
from .services.timeutil import speak_datetime, tz_for

log = logging.getLogger(__name__)


def run_reminders(db: Session, now=None) -> dict:
    now = now or utcnow()
    sent_sms = calls = 0
    businesses = db.execute(select(Business).where(Business.active.is_(True), Business.reminders_enabled.is_(True))).scalars().all()
    for b in businesses:
        horizon = now + timedelta(hours=b.reminder_hours_before or 24)
        due = db.execute(select(Appointment).where(
            Appointment.business_id == b.id,
            Appointment.status == "booked",
            Appointment.reminder_sent_at.is_(None),
            Appointment.start_time > now,
            Appointment.start_time <= horizon,
        )).scalars().all()
        for a in due:
            # Mark first so a crash mid-send never causes duplicate reminders.
            a.reminder_sent_at = now
            db.commit()
            if notifications.reminder_sms(db, b, a):
                sent_sms += 1
            if b.reminder_call_enabled and b.vapi_phone_number_id and not a.confirmed:
                when = speak_datetime(a.start_time, tz_for(b.timezone))
                context = (f"The appointment is for {a.name} on {when}"
                           f"{' for ' + a.service if a.service else ''}. Appointment ID: {a.id}.")
                assistant = build_assistant(
                    b, now, mode="reminder", extra_context=context,
                    first_message=f"Hi, this is the virtual assistant from {b.name}, calling for {a.name.split()[0]}. "
                                  f"I'm calling to remind you about your appointment on {when}. Will you be able to make it?")
                assistant["metadata"]["appointment_id"] = a.id
                providers.vapi.create_call(b.vapi_phone_number_id, a.phone, assistant,
                                           {"business_id": b.id, "appointment_id": a.id})
                calls += 1
    return {"sms_reminders": sent_sms, "reminder_calls": calls}


class Scheduler:
    """Tiny in-process scheduler (enable with ENABLE_SCHEDULER=true on a single instance).
    On multi-instance deployments use an external cron hitting POST /jobs/reminders instead."""

    def __init__(self, interval_seconds: int):
        self.interval = interval_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _loop(self):
        while not self._stop.wait(self.interval):
            db = SessionLocal()
            try:
                result = run_reminders(db)
                if any(result.values()):
                    log.info("Reminders: %s", result)
            except Exception:
                log.exception("Reminder job failed")
            finally:
                db.close()

    def start(self):
        self._thread = threading.Thread(target=self._loop, name="reminder-scheduler", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
