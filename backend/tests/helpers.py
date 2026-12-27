import json
import uuid
from datetime import date, timedelta

CALLER = "+14158675309"
OTHER = "+16179823456"
HOLIDAYS = {"2026-12-25", "2027-01-01"}


def future_weekday(days_ahead: int = 3) -> date:
    d = date.today() + timedelta(days=days_ahead)
    while d.weekday() >= 5 or d.isoformat() in HOLIDAYS:
        d += timedelta(days=1)
    return d


def call_obj(call_id="call-1", caller=CALLER, business_id="bright-smile-dental"):
    return {"id": call_id, "customer": {"number": caller}, "type": "inboundPhoneCall",
            "metadata": {"business_id": business_id}}


def tool(client, name, args, call_id="call-1", caller=CALLER, tool_call_id=None, path="/vapi/tools"):
    body = {"message": {"type": "tool-calls", "call": call_obj(call_id, caller),
                        "toolCallList": [{"id": tool_call_id or uuid.uuid4().hex, "type": "function",
                                          "function": {"name": name, "arguments": json.dumps(args)}}]}}
    r = client.post(path, json=body)
    assert r.status_code == 200, r.text
    results = r.json()["results"]
    assert results[0]["toolCallId"]
    return json.loads(results[0]["result"])


def end_of_call(client, call_id="call-1", caller=CALLER, **extra):
    msg = {"type": "end-of-call-report", "call": call_obj(call_id, caller), "endedReason": "customer-ended-call",
           "durationSeconds": 120,
           "artifact": {"transcript": "AI: Hello\nUser: Hi", "recordingUrl": "https://example.com/rec.wav",
                        "messages": [{"role": "bot", "message": "Hello"}]},
           "analysis": {"summary": "Caller booked a cleaning.", "structuredData": {"caller_name": "Jenny Tutone"},
                        "successEvaluation": "true"}}
    msg.update(extra)
    return client.post("/vapi/webhook", json={"message": msg})
