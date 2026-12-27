"""Simulate a full call against a running backend, without Vapi or a phone.

  python -m scripts.simulate_call --base http://localhost:8000

Walks through: assistant-request -> check_availability -> book_appointment -> end-of-call-report,
then prints the saved call. Useful as a smoke test after deploying.
"""
import argparse
import json
import uuid
from datetime import date, timedelta

import httpx

from app.config import get_settings


def main():
    s = get_settings()
    p = argparse.ArgumentParser()
    p.add_argument("--base", default="http://localhost:8000")
    p.add_argument("--caller", default="+14155550123")
    p.add_argument("--business", default=s.default_business_id)
    a = p.parse_args()

    h = {"X-Vapi-Secret": s.vapi_webhook_secret} if s.vapi_webhook_secret else {}
    call = {"id": f"sim-{uuid.uuid4().hex[:10]}", "customer": {"number": a.caller},
            "metadata": {"business_id": a.business}, "type": "inboundPhoneCall"}
    c = httpx.Client(base_url=a.base, headers=h, timeout=30)

    r = c.post("/vapi/webhook", json={"message": {"type": "assistant-request", "call": call}})
    print("assistant-request:", r.status_code, r.json().get("assistant", {}).get("firstMessage"))

    d = date.today() + timedelta(days=1)
    while d.weekday() == 6:
        d += timedelta(days=1)

    def tool(name, args):
        body = {"message": {"type": "tool-calls", "call": call,
                            "toolCallList": [{"id": uuid.uuid4().hex, "name": name, "arguments": args}]}}
        res = c.post("/vapi/tools", json=body).json()["results"][0]["result"]
        print(f"\n{name}({args}) ->\n{json.dumps(json.loads(res), indent=2)}")
        return json.loads(res)

    avail = tool("check_availability", {"date": d.isoformat(), "service": "Cleaning"})
    if avail.get("slots"):
        tool("book_appointment", {"name": "Test Caller", "start_time": avail["slots"][0]["start_time"],
                                  "reason": "Routine cleaning", "service": "Cleaning"})
    r = c.post("/vapi/end-of-call", json={"message": {
        "type": "end-of-call-report", "call": call, "endedReason": "customer-ended-call", "durationSeconds": 95,
        "artifact": {"transcript": "AI: Thanks for calling...\nUser: I'd like a cleaning tomorrow.", "recordingUrl": None},
        "analysis": {"summary": "Test Caller booked a cleaning.", "structuredData": {"caller_name": "Test Caller", "sentiment": "positive"}},
    }})
    print("\nend-of-call:", r.json())


if __name__ == "__main__":
    main()
