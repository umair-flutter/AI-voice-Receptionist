"""REST API for the Next.js dashboard (X-API-Key protected)."""
from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..assistant import build_assistant
from ..config import get_settings
from ..db import get_db
from ..models import Appointment, Business, Call, Customer, Message, utcnow
from ..security import sign, verify_api_key
from ..services import golive, notifications
from ..services.availability import AvailabilityService, BookingRequest, SlotUnavailable
from ..services.phone import normalize_phone
from ..services.providers import providers
from ..services.timeutil import parse_start_time, tz_for

router = APIRouter(prefix="/api", tags=["dashboard"], dependencies=[Depends(verify_api_key)])


def _row(obj, exclude: tuple[str, ...] = ()) -> dict[str, Any]:
    out = {}
    for col in obj.__table__.columns:
        if col.key in exclude:
            continue
        v = getattr(obj, col.key)
        out[col.key] = v.isoformat() if isinstance(v, datetime) else v
    return out


def _business(db: Session, business_id: str | None) -> Business:
    b = db.get(Business, business_id or get_settings().default_business_id)
    if not b:
        raise HTTPException(404, "Business not found")
    return b


def _public_business(b: Business) -> dict:
    d = _row(b, exclude=Business.SECRET_FIELDS)
    d["google_connected"] = bool(b.google_refresh_token)
    d["calcom_connected"] = bool(b.calcom_api_key)
    d["hubspot_connected"] = bool(b.hubspot_token)
    return d


# ------------------------------------------------------------- businesses
@router.get("/businesses")
def list_businesses(db: Session = Depends(get_db)):
    return [_public_business(b) for b in db.execute(select(Business).order_by(Business.name)).scalars()]


@router.get("/businesses/{business_id}")
def get_business(business_id: str, db: Session = Depends(get_db)):
    return _public_business(_business(db, business_id))


EDITABLE = {c.key for c in Business.__table__.columns} - {"id", "created_at"}


@router.post("/businesses")
def create_business(payload: dict, db: Session = Depends(get_db)):
    if not payload.get("id") or not payload.get("name"):
        raise HTTPException(400, "id and name are required")
    if db.get(Business, payload["id"]):
        raise HTTPException(409, "Business id already exists")
    b = Business(id=payload["id"], name=payload["name"])
    _apply(b, payload)
    db.add(b)
    db.commit()
    return _public_business(b)


@router.patch("/businesses/{business_id}")
def update_business(business_id: str, payload: dict, db: Session = Depends(get_db)):
    b = _business(db, business_id)
    _apply(b, payload)
    db.commit()
    return _public_business(b)


def _apply(b: Business, payload: dict) -> None:
    for k, v in payload.items():
        if k not in EDITABLE:
            continue
        if k in ("phone_number", "owner_phone", "transfer_number", "emergency_number", "sms_from") and v:
            norm = normalize_phone(v, payload.get("country") or b.country or "US")
            if not norm:
                raise HTTPException(400, f"Invalid phone number for {k}")
            v = norm
        if k == "timezone":
            try:
                tz_for(v)
            except Exception:
                raise HTTPException(400, "Invalid IANA timezone")
        setattr(b, k, v)


@router.get("/businesses/{business_id}/assistant-preview")
def assistant_preview(business_id: str, db: Session = Depends(get_db)):
    """The exact assistant JSON Vapi would receive right now (great for debugging prompts)."""
    return build_assistant(_business(db, business_id), utcnow())


@router.get("/businesses/{business_id}/google-connect-url")
def google_connect_url(business_id: str, db: Session = Depends(get_db)):
    _business(db, business_id)
    s = get_settings()
    q = urlencode({"business_id": business_id, "sig": sign(business_id)})
    return {"url": f"{s.public_base_url.rstrip('/')}/oauth/google/start?{q}"}


@router.get("/businesses/{business_id}/setup-status")
def setup_status(business_id: str, online: bool = True, db: Session = Depends(get_db)):
    """Go-live checklist: what is configured, what is missing, and how to fix each item."""
    return golive.setup_report(get_settings(), _business(db, business_id), online=online).as_dict()


# ------------------------------------------------------------- stats
@router.get("/stats")
def stats(business_id: str | None = None, days: int = Query(30, ge=1, le=365), db: Session = Depends(get_db)):
    b = _business(db, business_id)
    since = utcnow() - timedelta(days=days)
    calls = db.execute(select(Call).where(Call.business_id == b.id, Call.created_at >= since)).scalars().all()
    total = len(calls)
    by_outcome: dict[str, int] = {}
    for c in calls:
        by_outcome[c.outcome or "in-progress"] = by_outcome.get(c.outcome or "in-progress", 0) + 1
    booked = by_outcome.get("booked", 0)
    minutes = sum((c.duration_seconds or 0) for c in calls) / 60
    tz = tz_for(b.timezone)
    per_day: dict[str, int] = {}
    for i in range(days - 1, -1, -1):
        per_day[(utcnow() - timedelta(days=i)).astimezone(tz).date().isoformat()] = 0
    for c in calls:
        k = c.created_at.astimezone(tz).date().isoformat()
        if k in per_day:
            per_day[k] += 1
    upcoming = db.execute(select(func.count()).select_from(Appointment).where(
        Appointment.business_id == b.id, Appointment.status == "booked", Appointment.start_time >= utcnow())).scalar_one()
    open_msgs = db.execute(select(func.count()).select_from(Message).where(
        Message.business_id == b.id, Message.status == "new")).scalar_one()
    return {
        "business": {"id": b.id, "name": b.name, "timezone": b.timezone},
        "days": days,
        "total_calls": total,
        "by_outcome": by_outcome,
        "booked": booked,
        "booking_rate": round(booked / total, 3) if total else 0,
        "after_hours_calls": sum(1 for c in calls if c.after_hours),
        "transferred": by_outcome.get("transferred", 0),
        "messages_taken": by_outcome.get("message", 0),
        "total_minutes": round(minutes, 1),
        "avg_duration_sec": round(minutes * 60 / total, 1) if total else 0,
        "total_cost": round(sum((c.cost or 0) for c in calls), 2),
        "estimated_revenue": round(booked * (b.avg_appointment_value or 0), 2),
        "upcoming_appointments": upcoming,
        "open_messages": open_msgs,
        "calls_per_day": [{"date": k, "calls": v} for k, v in per_day.items()],
    }


# ------------------------------------------------------------- calls
def _calls_query(b: Business, outcome: str | None, q: str | None):
    stmt = select(Call).where(Call.business_id == b.id)
    if outcome:
        stmt = stmt.where(Call.outcome == outcome)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(Call.customer_name.ilike(like), Call.customer_phone.ilike(like),
                              Call.summary.ilike(like), Call.transcript.ilike(like)))
    return stmt.order_by(Call.created_at.desc())


@router.get("/calls")
def list_calls(business_id: str | None = None, outcome: str | None = None, q: str | None = None,
               limit: int = Query(50, le=200), offset: int = 0, db: Session = Depends(get_db)):
    b = _business(db, business_id)
    stmt = _calls_query(b, outcome, q)
    total = db.execute(select(func.count()).select_from(stmt.order_by(None).subquery())).scalar_one()
    rows = db.execute(stmt.limit(limit).offset(offset)).scalars().all()
    return {"total": total, "items": [_row(c, exclude=("messages", "transcript")) for c in rows]}


@router.get("/calls.csv")
def export_calls(business_id: str | None = None, db: Session = Depends(get_db)):
    b = _business(db, business_id)
    rows = db.execute(_calls_query(b, None, None)).scalars().all()
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = ["id", "created_at", "direction", "customer_name", "customer_phone", "outcome", "duration_seconds",
            "after_hours", "summary", "recording_url"]
    w.writerow(cols)
    for c in rows:
        d = _row(c)
        w.writerow([d.get(k) for k in cols])
    buf.seek(0)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="calls-{b.id}.csv"'})


@router.get("/calls/{call_id}")
def get_call(call_id: str, db: Session = Depends(get_db)):
    c = db.get(Call, call_id)
    if not c:
        raise HTTPException(404, "Call not found")
    d = _row(c)
    d["appointments"] = [_row(a) for a in db.execute(select(Appointment).where(Appointment.call_id == c.id)).scalars()]
    d["messages_left"] = [_row(m) for m in db.execute(select(Message).where(Message.call_id == c.id)).scalars()]
    return d


# ------------------------------------------------------------- appointments
@router.get("/appointments")
def list_appointments(business_id: str | None = None, status: str | None = None, upcoming: bool = True,
                      limit: int = Query(100, le=500), db: Session = Depends(get_db)):
    b = _business(db, business_id)
    stmt = select(Appointment).where(Appointment.business_id == b.id)
    if status:
        stmt = stmt.where(Appointment.status == status)
    if upcoming:
        stmt = stmt.where(Appointment.start_time >= utcnow() - timedelta(hours=2)).order_by(Appointment.start_time)
    else:
        stmt = stmt.order_by(Appointment.start_time.desc())
    return [_row(a) for a in db.execute(stmt.limit(limit)).scalars()]


class ManualBooking(BaseModel):
    business_id: str | None = None
    name: str
    phone: str
    start_time: str
    reason: str | None = None
    service: str | None = None
    duration_min: int | None = None
    send_sms: bool = True


@router.post("/appointments")
def create_appointment(body: ManualBooking, db: Session = Depends(get_db)):
    b = _business(db, body.business_id)
    phone = normalize_phone(body.phone, b.country)
    start = parse_start_time(body.start_time, tz_for(b.timezone))
    if not phone or not start:
        raise HTTPException(400, "Invalid phone or start_time")
    svc = AvailabilityService(db, b, providers.calendar_for(b))
    try:
        a = svc.book(BookingRequest(name=body.name, phone=phone, start=start,
                                    duration_min=body.duration_min or b.slot_duration_min,
                                    reason=body.reason, service=body.service, source="dashboard"))
    except SlotUnavailable as e:
        raise HTTPException(409, f"Slot unavailable: {e}")
    if body.send_sms:
        notifications.booking_confirmation(db, b, a)
    return _row(a)


@router.post("/appointments/{appointment_id}/cancel")
def cancel_appointment(appointment_id: str, notify: bool = True, db: Session = Depends(get_db)):
    a = db.get(Appointment, appointment_id)
    if not a or a.status != "booked":
        raise HTTPException(404, "Active appointment not found")
    b = db.get(Business, a.business_id)
    AvailabilityService(db, b, providers.calendar_for(b)).cancel(a, "Cancelled from dashboard")
    if notify:
        notifications.cancellation_confirmation(db, b, a)
    return _row(a)


@router.post("/appointments/{appointment_id}/status")
def set_appointment_status(appointment_id: str, status: str = Query(..., pattern="^(completed|no_show)$"),
                           db: Session = Depends(get_db)):
    a = db.get(Appointment, appointment_id)
    if not a:
        raise HTTPException(404, "Appointment not found")
    a.status = status
    db.commit()
    return _row(a)


# ------------------------------------------------------------- messages & customers
@router.get("/messages")
def list_messages(business_id: str | None = None, status: str | None = None, db: Session = Depends(get_db)):
    b = _business(db, business_id)
    stmt = select(Message).where(Message.business_id == b.id)
    if status:
        stmt = stmt.where(Message.status == status)
    return [_row(m) for m in db.execute(stmt.order_by(Message.created_at.desc()).limit(200)).scalars()]


@router.post("/messages/{message_id}/resolve")
def resolve_message(message_id: str, db: Session = Depends(get_db)):
    m = db.get(Message, message_id)
    if not m:
        raise HTTPException(404, "Message not found")
    m.status = "resolved"
    db.commit()
    return _row(m)


@router.get("/customers")
def list_customers(business_id: str | None = None, q: str | None = None, db: Session = Depends(get_db)):
    b = _business(db, business_id)
    stmt = select(Customer).where(Customer.business_id == b.id)
    if q:
        stmt = stmt.where(or_(Customer.name.ilike(f"%{q}%"), Customer.phone.ilike(f"%{q}%")))
    return [_row(c) for c in db.execute(stmt.order_by(Customer.last_seen.desc()).limit(200)).scalars()]
