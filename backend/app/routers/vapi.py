"""Vapi server URL + tool endpoints.

Point the Vapi phone number's Server URL at  POST {PUBLIC_BASE_URL}/vapi/webhook
Tools call                                   POST {PUBLIC_BASE_URL}/vapi/tools
Legacy / explicit end-of-call URL            POST {PUBLIC_BASE_URL}/vapi/end-of-call
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from starlette.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..assistant import build_assistant
from ..call_logic import (
    caller_number,
    call_id_of,
    ensure_call,
    notify_after_call,
    parse_tool_calls,
    resolve_business,
    save_end_of_call,
)
from ..db import SessionLocal, get_db
from ..models import Call, Customer, ToolInvocation, utcnow
from ..security import verify_vapi
from ..services.availability import is_open
from ..tools import MUTATING_TOOLS, ToolContext, run_tool, tag_call

log = logging.getLogger(__name__)
router = APIRouter(prefix="/vapi", tags=["vapi"], dependencies=[Depends(verify_vapi)])


def _bg_notify(business_id: str, call_id: str) -> None:
    db = SessionLocal()
    try:
        notify_after_call(db, business_id, call_id)
    finally:
        db.close()


async def _message(request: Request) -> dict:
    body = await request.json()
    return body.get("message") or body


@router.post("/webhook")
async def webhook(request: Request, background: BackgroundTasks, db: Session = Depends(get_db)):
    msg = await _message(request)
    mtype = msg.get("type")
    if mtype == "tool-calls":
        return await run_in_threadpool(handle_tool_calls, db, msg)
    if mtype == "assistant-request":
        return await run_in_threadpool(handle_assistant_request, db, msg)
    if mtype == "end-of-call-report":
        return await run_in_threadpool(handle_end_of_call, db, msg, background)
    if mtype == "transfer-destination-request":
        return await run_in_threadpool(handle_transfer_request, db, msg)
    if mtype == "status-update":
        return await run_in_threadpool(handle_status_update, db, msg)
    return {}


@router.post("/tools")
async def tools(request: Request, db: Session = Depends(get_db)):
    return await run_in_threadpool(handle_tool_calls, db, await _message(request))


@router.post("/end-of-call")
async def end_of_call(request: Request, background: BackgroundTasks, db: Session = Depends(get_db)):
    return await run_in_threadpool(handle_end_of_call, db, await _message(request), background)


# ---------------------------------------------------------------- handlers
def handle_tool_calls(db: Session, msg: dict) -> dict:
    b = resolve_business(db, msg)
    calls = parse_tool_calls(msg)
    if not b:
        return {"results": [{"toolCallId": tid, "result": "Error: business not configured."} for tid, _, _ in calls]}
    now = utcnow()
    ensure_call(db, b, msg, now)
    db.commit()
    ctx = ToolContext(db=db, business=b, call_id=call_id_of(msg), caller_phone=caller_number(msg, b.country), now=now)
    results = []
    for tool_call_id, name, args in calls:
        cached = db.get(ToolInvocation, tool_call_id) if tool_call_id and name in MUTATING_TOOLS else None
        if cached:
            result = cached.result
        else:
            result = run_tool(ctx, name, args)
            if tool_call_id and name in MUTATING_TOOLS:
                db.add(ToolInvocation(tool_call_id=tool_call_id, call_id=ctx.call_id, name=name, arguments=args, result=result))
                db.commit()
        log.info("tool %s(%s) -> %s", name, args, result[:200])
        results.append({"name": name, "toolCallId": tool_call_id, "result": result})
    return {"results": results}


def handle_assistant_request(db: Session, msg: dict) -> dict:
    b = resolve_business(db, msg)
    if not b or not b.active:
        return {"error": "Sorry, this number is not in service right now. Goodbye."}
    now = utcnow()
    open_now = is_open(b, now)
    # After-hours-only mode: during business hours ring the office directly.
    if b.mode == "after_hours_only" and open_now and b.transfer_number:
        return {"destination": {"type": "number", "number": b.transfer_number, "message": ""}}
    phone = caller_number(msg, b.country)
    caller = None
    if phone:
        caller = db.execute(select(Customer).where(Customer.business_id == b.id, Customer.phone == phone)).scalar_one_or_none()
        if caller and not caller.name:
            caller = None
    ensure_call(db, b, msg, now)
    db.commit()
    return {"assistant": build_assistant(b, now, caller)}


def handle_end_of_call(db: Session, msg: dict, background: BackgroundTasks) -> dict:
    b = resolve_business(db, msg)
    if not b:
        log.warning("end-of-call for unknown business")
        return {"ok": False}
    call = save_end_of_call(db, b, msg)
    if call:
        background.add_task(_bg_notify, b.id, call.id)
    return {"ok": True, "call_id": call.id if call else None, "outcome": call.outcome if call else None}


def handle_transfer_request(db: Session, msg: dict) -> dict:
    """Used when transferCall has no static destination: route dynamically and log it."""
    b = resolve_business(db, msg)
    if not b:
        return {"error": "No transfer destination"}
    now = utcnow()
    ensure_call(db, b, msg, now)
    ctx = ToolContext(db=db, business=b, call_id=call_id_of(msg), caller_phone=caller_number(msg, b.country), now=now)
    tag_call(ctx, "transferred")
    db.commit()
    number = b.transfer_number or b.emergency_number or b.owner_phone
    if not number:
        return {"error": "No one is available to take the call. Please leave a message."}
    return {"destination": {"type": "number", "number": number,
                            "message": "Transferring you now, please hold."}}


def handle_status_update(db: Session, msg: dict) -> dict:
    status = msg.get("status")
    cid = call_id_of(msg)
    if not cid:
        return {}
    if status == "forwarding":
        b = resolve_business(db, msg)
        if b:
            ensure_call(db, b, msg, utcnow())
            ctx = ToolContext(db=db, business=b, call_id=cid, caller_phone=None, now=utcnow())
            tag_call(ctx, "transferred")
            db.commit()
    elif status == "ended":
        call = db.get(Call, cid)
        if call and call.status != "ended":
            call.status = "ended"
            db.commit()
    return {}
