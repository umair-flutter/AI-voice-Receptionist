"""Vapi payload parsing, tenant resolution, and end-of-call processing."""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import Appointment, Business, Call, Customer, utcnow
from .services import crm, notifications
from .services.availability import is_open
from .services.phone import normalize_phone
from .services.timeutil import parse_iso_utc

log = logging.getLogger(__name__)


def _call(msg: dict) -> dict:
    return msg.get("call") or {}


def call_id_of(msg: dict) -> str | None:
    return _call(msg).get("id")


def caller_number(msg: dict, region: str = "US") -> str | None:
    c = _call(msg)
    raw = (c.get("customer") or {}).get("number") or (msg.get("customer") or {}).get("number")
    return normalize_phone(raw, region) if raw else None


def resolve_business(db: Session, msg: dict) -> Business | None:
    c = _call(msg)
    assistant = msg.get("assistant") or c.get("assistant") or {}
    overrides = c.get("assistantOverrides") or {}
    metadata: dict[str, Any] = {**(c.get("metadata") or {}), **(overrides.get("metadata") or {}),
                                **(assistant.get("metadata") or {})}
    bid = metadata.get("business_id")
    if bid and (b := db.get(Business, bid)):
        return b
    pn = msg.get("phoneNumber") or c.get("phoneNumber") or {}
    pn_id = c.get("phoneNumberId") or pn.get("id")
    if pn_id and (b := db.execute(select(Business).where(Business.vapi_phone_number_id == pn_id)).scalar_one_or_none()):
        return b
    number = normalize_phone(pn.get("number")) if pn.get("number") else None
    if number and (b := db.execute(select(Business).where(Business.phone_number == number)).scalar_one_or_none()):
        return b
    return db.get(Business, get_settings().default_business_id)


def ensure_call(db: Session, b: Business, msg: dict, now: datetime) -> Call | None:
    cid = call_id_of(msg)
    if not cid:
        return None
    call = db.get(Call, cid)
    if not call:
        c = _call(msg)
        call = Call(
            id=cid,
            business_id=b.id,
            direction="outbound" if "outbound" in str(c.get("type", "")).lower() else "inbound",
            customer_phone=caller_number(msg, b.country),
            started_at=parse_iso_utc(c.get("startedAt")) or now,
            after_hours=not is_open(b, now),
            tags=[],
        )
        db.add(call)
        db.flush()
    return call


def parse_tool_calls(msg: dict) -> list[tuple[str, str, dict]]:
    """Returns [(tool_call_id, name, args)], tolerant of Vapi's payload variants."""
    items = msg.get("toolCallList") or msg.get("toolCalls") or []
    if not items and msg.get("toolWithToolCallList"):
        items = [t.get("toolCall", {}) | {"name": t.get("name")} for t in msg["toolWithToolCallList"]]
    out = []
    for it in items:
        fn = it.get("function") or {}
        name = it.get("name") or fn.get("name")
        args = it.get("arguments") or fn.get("arguments") or it.get("parameters") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args) if args.strip() else {}
            except json.JSONDecodeError:
                args = {}
        out.append((it.get("id") or "", name, args if isinstance(args, dict) else {}))
    return out


def derive_outcome(call: Call, ended_reason: str | None, structured: dict | None) -> str:
    tags = call.tags or []
    er = (ended_reason or "").lower()
    if "forward" in er or "transferred" in tags:
        return "transferred"
    for t in ("booked", "rescheduled", "cancelled", "message"):
        if t in tags:
            return t
    so = (structured or {}).get("outcome")
    if so == "spam":
        return "spam"
    if (call.duration_seconds or 0) < 12 and not call.summary:
        return "hangup"
    if er in ("customer-ended-call",) and (call.duration_seconds or 0) < 12:
        return "hangup"
    return "info"


def save_end_of_call(db: Session, b: Business, msg: dict) -> Call | None:
    now = utcnow()
    call = ensure_call(db, b, msg, now)
    if not call:
        log.warning("end-of-call-report without call id")
        return None
    already_processed = call.status == "ended" and call.ended_at is not None  # Vapi retry
    c = _call(msg)
    artifact = msg.get("artifact") or {}
    analysis = msg.get("analysis") or {}
    call.ended_reason = msg.get("endedReason") or c.get("endedReason")
    call.started_at = parse_iso_utc(msg.get("startedAt")) or parse_iso_utc(c.get("startedAt")) or call.started_at
    call.ended_at = parse_iso_utc(msg.get("endedAt")) or parse_iso_utc(c.get("endedAt")) or now
    dur = msg.get("durationSeconds")
    if dur is None and call.started_at and call.ended_at:
        dur = (call.ended_at - call.started_at).total_seconds()
    call.duration_seconds = float(dur) if dur is not None else None
    call.transcript = artifact.get("transcript") or msg.get("transcript")
    call.messages = artifact.get("messages") or msg.get("messages")
    call.recording_url = artifact.get("recordingUrl") or msg.get("recordingUrl") or msg.get("stereoRecordingUrl")
    call.summary = analysis.get("summary") or msg.get("summary")
    structured = analysis.get("structuredData") if isinstance(analysis.get("structuredData"), dict) else None
    call.structured_data = structured
    se = analysis.get("successEvaluation")
    call.success_evaluation = str(se)[:50] if se is not None else None
    cost = msg.get("cost") if msg.get("cost") is not None else c.get("cost")
    call.cost = float(cost) if isinstance(cost, (int, float)) else None
    call.status = "ended"
    if structured:
        call.customer_name = call.customer_name or structured.get("caller_name")
        call.sentiment = structured.get("sentiment")
    call.outcome = derive_outcome(call, call.ended_reason, structured)

    if call.customer_phone:
        cust = db.execute(select(Customer).where(Customer.business_id == b.id, Customer.phone == call.customer_phone)).scalar_one_or_none()
        if not cust:
            cust = Customer(business_id=b.id, phone=call.customer_phone)
            db.add(cust)
        if not already_processed:
            cust.call_count = (cust.call_count or 0) + 1
        cust.last_seen = now
        if call.customer_name and not cust.name:
            cust.name = call.customer_name
        call.customer_name = call.customer_name or cust.name
    db.commit()
    return call


def notify_after_call(db: Session, business_id: str, call_id: str) -> None:
    """Runs in a background task: owner summary + CRM sync, exactly once per call."""
    b = db.get(Business, business_id)
    call = db.get(Call, call_id)
    if not b or not call or call.owner_notified_at:
        return
    call.owner_notified_at = utcnow()
    db.commit()
    try:
        notifications.owner_call_summary(db, b, call)
    except Exception:
        log.exception("Owner summary failed for call %s", call_id)
    appt = db.execute(select(Appointment).where(Appointment.call_id == call.id)).scalars().first()
    appt_payload = None
    if appt:
        appt_payload = {"id": appt.id, "start_time": appt.start_time.isoformat(), "status": appt.status,
                        "service": appt.service, "reason": appt.reason}
    crm.sync_call(b, call, appt_payload)
