"""Builds the Vapi assistant JSON (tools, voice, transcriber, analysis) for a business.

Used by:
 - the `assistant-request` webhook (dynamic per-call assistant: multi-tenant, after-hours aware,
   recognises returning callers), and
 - scripts/setup_vapi.py (to create a static assistant if you prefer).
"""
from __future__ import annotations

from datetime import datetime

from .config import get_settings
from .models import Business, Customer
from .prompts import build_first_message, build_system_prompt


def _fn(name: str, description: str, properties: dict, required: list[str], wait_msg: str | None = None) -> dict:
    s = get_settings()
    tool: dict = {
        "type": "function",
        "async": False,
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
        "server": {"url": f"{s.public_base_url.rstrip('/')}/vapi/tools"},
    }
    if s.vapi_webhook_secret:
        tool["server"]["secret"] = s.vapi_webhook_secret
    if wait_msg:
        tool["messages"] = [{"type": "request-start", "content": wait_msg},
                            {"type": "request-response-delayed", "content": "Thanks for your patience, nearly there.",
                             "timingMilliseconds": 4000}]
    return tool


def function_tools() -> list[dict]:
    """JSON schema for every tool endpoint Vapi can call."""
    return [
        _fn("check_availability",
            "Get open appointment times for a specific date. Always call this before offering times.",
            {
                "date": {"type": "string", "description": "Date in YYYY-MM-DD (business local date)."},
                "duration_min": {"type": "integer", "description": "Appointment length in minutes (optional; defaults to the service length)."},
                "service": {"type": "string", "description": "Service name, if known."},
                "time_of_day": {"type": "string", "enum": ["morning", "afternoon", "evening", "any"],
                                "description": "Caller's preferred part of the day."},
            },
            ["date"], "One moment while I check the schedule."),
        _fn("book_appointment",
            "Book an appointment after the caller confirmed name, time and reason.",
            {
                "name": {"type": "string", "description": "Caller's full name."},
                "phone": {"type": "string", "description": "Best callback number. Omit to use the number they are calling from."},
                "start_time": {"type": "string", "description": "Exact start_time value returned by check_availability, e.g. 2026-12-02T09:30."},
                "reason": {"type": "string", "description": "Short reason for the visit."},
                "service": {"type": "string", "description": "Service name, if any."},
                "duration_min": {"type": "integer", "description": "Length in minutes (optional)."},
                "email": {"type": "string", "description": "Email, only if the caller offered it."},
            },
            ["name", "start_time", "reason"], "Great, let me lock that in for you."),
        _fn("find_appointment",
            "Look up the caller's upcoming appointments by phone number.",
            {"phone": {"type": "string", "description": "Phone number. Omit to use the caller's number."}},
            [], "Let me pull that up."),
        _fn("reschedule_appointment",
            "Move an existing appointment to a new time from check_availability.",
            {
                "appointment_id": {"type": "string", "description": "ID returned by find_appointment."},
                "new_start_time": {"type": "string", "description": "Exact start_time from check_availability."},
            },
            ["appointment_id", "new_start_time"], "Okay, moving that now."),
        _fn("cancel_appointment",
            "Cancel an existing appointment after the caller clearly confirmed.",
            {
                "appointment_id": {"type": "string", "description": "ID returned by find_appointment."},
                "reason": {"type": "string", "description": "Optional cancellation reason."},
            },
            ["appointment_id"], "One moment."),
        _fn("confirm_appointment",
            "Mark an upcoming appointment as confirmed by the caller.",
            {"appointment_id": {"type": "string", "description": "ID returned by find_appointment."}},
            ["appointment_id"]),
        _fn("take_message",
            "Save a message for the staff and notify the owner.",
            {
                "name": {"type": "string"},
                "phone": {"type": "string", "description": "Callback number. Omit to use the caller's number."},
                "message": {"type": "string", "description": "One to three sentence summary of what they need."},
                "urgent": {"type": "boolean", "description": "True only for urgent matters."},
            },
            ["name", "message"], "Got it, I'm writing that down."),
    ]


def transfer_tool(b: Business) -> dict | None:
    destinations = []
    if b.transfer_number:
        destinations.append({"type": "number", "number": b.transfer_number,
                             "description": "Front desk / a human staff member",
                             "message": "Sure, I'm transferring you to a team member now. Please hold."})
    if b.emergency_number:
        destinations.append({"type": "number", "number": b.emergency_number,
                             "description": "Emergency on-call line",
                             "message": "I'm connecting you to our emergency line right now. Please stay on the line."})
    if not destinations:
        return None
    return {"type": "transferCall", "destinations": destinations}


STRUCTURED_DATA_SCHEMA = {
    "type": "object",
    "properties": {
        "caller_name": {"type": "string"},
        "caller_phone": {"type": "string"},
        "reason": {"type": "string", "description": "Why they called, a few words"},
        "outcome": {"type": "string", "enum": ["booked", "rescheduled", "cancelled", "message", "transferred", "info", "hangup", "spam"]},
        "urgency": {"type": "string", "enum": ["low", "normal", "urgent"]},
        "sentiment": {"type": "string", "enum": ["positive", "neutral", "negative"]},
        "follow_up_needed": {"type": "boolean"},
    },
}


def build_assistant(b: Business, now: datetime, caller: Customer | None = None, mode: str = "inbound",
                    extra_context: str = "", first_message: str | None = None) -> dict:
    s = get_settings()
    multilingual = len(b.languages or []) > 1
    tools = function_tools()
    t = transfer_tool(b)
    if t:
        tools.append(t)
    tools.append({"type": "endCall"})

    server: dict = {"url": f"{s.public_base_url.rstrip('/')}/vapi/webhook"}
    if s.vapi_webhook_secret:
        server["secret"] = s.vapi_webhook_secret

    assistant = {
        "name": f"{b.name} Receptionist"[:40],
        "firstMessage": first_message if first_message is not None else build_first_message(b, caller, now),
        "firstMessageMode": "assistant-speaks-first",
        "model": {
            "provider": s.vapi_model_provider,
            "model": s.vapi_model,
            "temperature": 0.3,
            "messages": [{"role": "system", "content": build_system_prompt(b, now, caller, mode, extra_context)}],
            "tools": tools,
        },
        "voice": {
            "provider": s.vapi_voice_provider,
            "voiceId": b.voice_id or s.vapi_voice_id,
            **({"model": s.vapi_voice_model} if s.vapi_voice_provider == "11labs" else {}),
        },
        "transcriber": {
            "provider": s.vapi_transcriber_provider,
            "model": s.vapi_transcriber_model,
            "language": "multi" if multilingual else (b.languages or ["en"])[0],
        },
        "server": server,
        "serverMessages": ["end-of-call-report", "status-update", "tool-calls", "transfer-destination-request"],
        "recordingEnabled": bool(b.record_calls),
        "silenceTimeoutSeconds": 30,
        "maxDurationSeconds": 900,
        "backgroundSound": "office",
        "backgroundDenoisingEnabled": True,
        "endCallMessage": f"Thanks for calling {b.name}. Have a great day!",
        "endCallPhrases": ["goodbye", "bye bye", "have a good day"],
        "analysisPlan": {
            "summaryPlan": {"messages": [
                {"role": "system", "content": "Summarise this receptionist call for the business owner in 2-4 sentences: "
                                              "who called, what they wanted, what was done, and any follow-up needed."},
                {"role": "user", "content": "Transcript:\n\n{{transcript}}"},
            ]},
            "structuredDataPlan": {"enabled": True, "schema": STRUCTURED_DATA_SCHEMA},
            "successEvaluationPlan": {"rubric": "PassFail"},
        },
        "metadata": {"business_id": b.id, "mode": mode},
    }
    if mode == "reminder":
        assistant["voicemailDetection"] = {"provider": "twilio"}
        assistant["voicemailMessage"] = (f"Hi, this is {b.name} with a reminder about your upcoming appointment. "
                                         f"{extra_context} Please call us back at {b.phone_number or 'our office'} "
                                         "if you need to change it. Thank you!")
    return assistant
