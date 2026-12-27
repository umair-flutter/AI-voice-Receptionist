"""Human-facing messages: caller SMS confirmations and owner summaries.

Caller SMS deliberately omits the visit reason (minimises health info sent over SMS)."""
from __future__ import annotations

import html
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Appointment, Business, Call, Customer, Message
from .phone import mask_phone
from .providers import providers
from .timeutil import speak_datetime, tz_for

log = logging.getLogger(__name__)


def _opted_out(db: Session, business: Business, phone: str) -> bool:
    c = db.execute(select(Customer).where(Customer.business_id == business.id, Customer.phone == phone)).scalar_one_or_none()
    return bool(c and c.sms_opt_out)


def sms_caller(db: Session, business: Business, phone: str, body: str) -> bool:
    if not phone or _opted_out(db, business, phone):
        return False
    return providers.sms.send(phone, body, business.sms_from or business.phone_number) is not None


def sms_owner(business: Business, body: str) -> None:
    if business.owner_phone:
        providers.sms.send(business.owner_phone, body, business.sms_from or business.phone_number)


def booking_confirmation(db: Session, b: Business, a: Appointment) -> bool:
    when = speak_datetime(a.start_time, tz_for(b.timezone))
    addr = f" at {b.address}" if b.address else ""
    body = (f"Hi {a.name.split()[0]}, you're booked with {b.name} on {when}{addr}. "
            f"Reply C to confirm or CANCEL to cancel. Reply STOP to opt out.")
    return sms_caller(db, b, a.phone, body)


def reschedule_confirmation(db: Session, b: Business, a: Appointment) -> bool:
    when = speak_datetime(a.start_time, tz_for(b.timezone))
    return sms_caller(db, b, a.phone, f"{b.name}: your appointment has been moved to {when}. Reply C to confirm or CANCEL to cancel.")


def cancellation_confirmation(db: Session, b: Business, a: Appointment) -> bool:
    when = speak_datetime(a.start_time, tz_for(b.timezone))
    return sms_caller(db, b, a.phone, f"{b.name}: your appointment on {when} is cancelled. Call us anytime to rebook.")


def reminder_sms(db: Session, b: Business, a: Appointment) -> bool:
    when = speak_datetime(a.start_time, tz_for(b.timezone))
    return sms_caller(db, b, a.phone, f"Reminder from {b.name}: you have an appointment on {when}. Reply C to confirm or CANCEL to cancel.")


def notify_owner_appointment_change(b: Business, a: Appointment, action: str) -> None:
    when = speak_datetime(a.start_time, tz_for(b.timezone))
    subject = f"[{b.name}] Appointment {action}: {a.name} - {when}"
    body = (f"<p><b>{html.escape(a.name)}</b> ({html.escape(a.phone)}) {action} an appointment.</p>"
            f"<p>When: {when}<br>Service: {html.escape(a.service or '-')}<br>Reason: {html.escape(a.reason or '-')}</p>")
    if b.owner_email:
        providers.email.send(b.owner_email, subject, body)


def notify_owner_message(b: Business, m: Message) -> None:
    tag = "URGENT message" if m.urgent else "New message"
    if b.owner_email:
        providers.email.send(
            b.owner_email,
            f"[{b.name}] {tag} from {m.name}",
            f"<p><b>{html.escape(m.name)}</b> ({html.escape(m.phone)}) left a message:</p>"
            f"<blockquote>{html.escape(m.message)}</blockquote>"
            f"<p><a href='{get_settings().dashboard_url}/messages'>Open dashboard</a></p>",
        )
    if m.urgent or b.owner_sms_summaries:
        sms_owner(b, f"{tag} for {b.name} from {m.name} {m.phone}: {m.message[:300]}")


OUTCOME_LABELS = {
    "booked": "Appointment booked",
    "rescheduled": "Appointment rescheduled",
    "cancelled": "Appointment cancelled",
    "message": "Message taken",
    "transferred": "Transferred to staff",
    "info": "Question answered",
    "hangup": "Caller hung up",
    "spam": "Spam / sales call",
}


def owner_call_summary(db: Session, b: Business, call: Call) -> None:
    """Sent after every call (the 'owner gets a summary after every call' requirement)."""
    s = get_settings()
    label = OUTCOME_LABELS.get(call.outcome or "", call.outcome or "Call")
    if call.customer_name and call.customer_phone:
        who = f"{call.customer_name} ({call.customer_phone})"
    else:
        who = call.customer_name or call.customer_phone or mask_phone(None)
    appt = db.execute(select(Appointment).where(Appointment.call_id == call.id).order_by(Appointment.created_at.desc())).scalars().first()
    appt_html = ""
    if appt:
        appt_html = (f"<p><b>Appointment:</b> {speak_datetime(appt.start_time, tz_for(b.timezone))} "
                     f"- {html.escape(appt.service or appt.reason or '')} ({appt.status})</p>")
    mins = f"{(call.duration_seconds or 0) / 60:.1f} min"
    rec = f"<p><a href='{html.escape(call.recording_url)}'>Listen to recording</a></p>" if call.recording_url else ""
    body = (
        f"<h2 style='margin:0'>{html.escape(label)}</h2>"
        f"<p><b>Caller:</b> {html.escape(who)}<br><b>Duration:</b> {mins}"
        f"{'<br><b>After hours</b>' if call.after_hours else ''}</p>"
        f"{appt_html}<p><b>Summary:</b><br>{html.escape(call.summary or 'No summary available.')}</p>{rec}"
        f"<p><a href='{s.dashboard_url}/calls/{call.id}'>View transcript in dashboard</a></p>"
    )
    if b.owner_email:
        providers.email.send(b.owner_email, f"[{b.name}] {label} - {who}", body, text=call.summary or label)
    if b.owner_sms_summaries:
        sms_owner(b, f"{b.name} call: {label}. {who}. {(call.summary or '')[:240]}")
