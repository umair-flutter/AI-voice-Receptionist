"""Inbound SMS replies from callers: C/CONFIRM, CANCEL, STOP/START, or anything else -> message to owner.

Twilio console: Phone number -> Messaging -> "A message comes in" -> Webhook POST {PUBLIC_BASE_URL}/twilio/sms
"""
from __future__ import annotations

import logging
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import Appointment, Business, Customer, Message, utcnow
from ..services import notifications
from ..services.availability import AvailabilityService
from ..services.messaging import validate_twilio_signature
from ..services.phone import normalize_phone
from ..services.providers import providers
from ..services.timeutil import speak_datetime, tz_for

log = logging.getLogger(__name__)
router = APIRouter(prefix="/twilio", tags=["twilio"])

CONFIRM_WORDS = {"c", "confirm", "yes", "y", "confirmed", "ok"}
CANCEL_WORDS = {"cancel", "cancel appointment"}
STOP_WORDS = {"stop", "stopall", "unsubscribe", "end", "quit"}
START_WORDS = {"start", "unstop"}


def twiml(text: str | None) -> Response:
    body = f"<Response><Message>{escape(text)}</Message></Response>" if text else "<Response/>"
    return Response(content=f'<?xml version="1.0" encoding="UTF-8"?>{body}', media_type="application/xml")


@router.post("/sms")
async def inbound_sms(request: Request, db: Session = Depends(get_db)):
    form = dict((await request.form()).items())
    s = get_settings()
    if s.twilio_auth_token and s.twilio_validate_signature:
        url = f"{s.public_base_url.rstrip('/')}/twilio/sms"
        if not validate_twilio_signature(s.twilio_auth_token, url, {k: str(v) for k, v in form.items()},
                                         request.headers.get("X-Twilio-Signature", "")):
            raise HTTPException(403, "Invalid Twilio signature")

    to = normalize_phone(str(form.get("To", "")))
    from_ = normalize_phone(str(form.get("From", "")))
    text = str(form.get("Body", "")).strip()
    b = db.execute(select(Business).where(Business.phone_number == to)).scalar_one_or_none() if to else None
    b = b or db.get(Business, s.default_business_id)
    if not b or not from_:
        return twiml(None)
    return handle_sms(db, b, from_, text)


def handle_sms(db: Session, b: Business, phone: str, text: str) -> Response:
    word = text.lower().strip(" .!")
    cust = db.execute(select(Customer).where(Customer.business_id == b.id, Customer.phone == phone)).scalar_one_or_none()
    if word in STOP_WORDS:
        if not cust:
            cust = Customer(business_id=b.id, phone=phone)
            db.add(cust)
        cust.sms_opt_out = True
        db.commit()
        return twiml(None)  # Twilio sends the carrier-required opt-out reply itself
    if word in START_WORDS:
        if cust:
            cust.sms_opt_out = False
            db.commit()
        return twiml(None)

    appt = db.execute(select(Appointment).where(
        Appointment.business_id == b.id, Appointment.phone == phone,
        Appointment.status == "booked", Appointment.start_time > utcnow(),
    ).order_by(Appointment.start_time)).scalars().first()
    tz = tz_for(b.timezone)

    if word in CONFIRM_WORDS and appt:
        appt.confirmed = True
        db.commit()
        return twiml(f"Thanks! Your appointment on {speak_datetime(appt.start_time, tz)} is confirmed. - {b.name}")
    if word in CANCEL_WORDS and appt:
        AvailabilityService(db, b, providers.calendar_for(b)).cancel(appt, "Cancelled by SMS")
        notifications.notify_owner_appointment_change(b, appt, "cancelled (via SMS)")
        return twiml(f"Your appointment on {speak_datetime(appt.start_time, tz)} is cancelled. Call {b.phone_number or 'us'} to rebook. - {b.name}")

    m = Message(business_id=b.id, name=(cust.name if cust and cust.name else "SMS sender"), phone=phone,
                message=text[:2000] or "(empty SMS)", channel="sms")
    db.add(m)
    db.commit()
    notifications.notify_owner_message(b, m)
    return twiml(f"Thanks, we got your message and will get back to you soon. - {b.name}")
