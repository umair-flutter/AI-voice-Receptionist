from app.models import Business, Call, Customer, Message
from app.services.providers import providers

from .helpers import CALLER, call_obj, end_of_call, future_weekday, tool

ALWAYS_OPEN = {k: [["00:00", "23:59"]] for k in ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]}
NEVER_OPEN = {k: [] for k in ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]}


def test_rejects_missing_secret(client):
    r = client.post("/vapi/webhook", json={"message": {"type": "status-update"}}, headers={"X-Vapi-Secret": "wrong"})
    assert r.status_code == 401


def test_assistant_request_builds_full_assistant(client, db):
    r = client.post("/vapi/webhook", json={"message": {"type": "assistant-request", "call": call_obj()}})
    a = r.json()["assistant"]
    names = {t.get("function", {}).get("name") or t["type"] for t in a["model"]["tools"]}
    assert {"check_availability", "book_appointment", "take_message", "find_appointment",
            "reschedule_appointment", "cancel_appointment", "endCall"} <= names
    prompt = a["model"]["messages"][0]["content"]
    assert "Bright Smile Dental" in prompt and "medical or dental advice" in prompt and "911" in prompt
    assert a["metadata"]["business_id"] == "bright-smile-dental"
    assert a["transcriber"]["language"] == "multi"  # demo has en + es
    assert db.get(Call, "call-1") is not None


def test_returning_caller_greeted_by_name(client, db):
    db.add(Customer(business_id="bright-smile-dental", phone=CALLER, name="Jenny Tutone", call_count=3))
    db.commit()
    a = client.post("/vapi/webhook", json={"message": {"type": "assistant-request", "call": call_obj()}}).json()["assistant"]
    assert "Hi Jenny" in a["firstMessage"]
    assert "Jenny Tutone" in a["model"]["messages"][0]["content"]


def test_transfer_tool_present_with_numbers(client, db):
    b = db.get(Business, "bright-smile-dental")
    b.transfer_number, b.emergency_number = "+12125550100", "+12125550199"
    db.commit()
    a = client.post("/vapi/webhook", json={"message": {"type": "assistant-request", "call": call_obj()}}).json()["assistant"]
    transfer = [t for t in a["model"]["tools"] if t["type"] == "transferCall"][0]
    assert {d["number"] for d in transfer["destinations"]} == {"+12125550100", "+12125550199"}


def test_after_hours_only_mode_forwards_when_open(client, db):
    b = db.get(Business, "bright-smile-dental")
    b.mode, b.business_hours, b.transfer_number, b.holidays = "after_hours_only", ALWAYS_OPEN, "+12125550100", []
    db.commit()
    r = client.post("/vapi/webhook", json={"message": {"type": "assistant-request", "call": call_obj()}}).json()
    assert r["destination"]["number"] == "+12125550100"


def test_after_hours_closed_prompt(client, db):
    b = db.get(Business, "bright-smile-dental")
    b.mode, b.business_hours, b.transfer_number = "after_hours_only", NEVER_OPEN, "+12125550100"
    db.commit()
    a = client.post("/vapi/webhook", json={"message": {"type": "assistant-request", "call": call_obj()}}).json()["assistant"]
    assert "CLOSED" in a["model"]["messages"][0]["content"]
    assert "closed right now" in a["firstMessage"]
    assert db.get(Call, "call-1").after_hours is True


def test_transfer_destination_request_and_outcome(client, db):
    b = db.get(Business, "bright-smile-dental")
    b.transfer_number = "+12125550100"
    db.commit()
    r = client.post("/vapi/webhook", json={"message": {"type": "transfer-destination-request", "call": call_obj()}}).json()
    assert r["destination"]["number"] == "+12125550100"
    end_of_call(client, endedReason="assistant-forwarded-call")
    assert db.get(Call, "call-1").outcome == "transferred"


def test_end_of_call_saves_and_notifies_owner_once(client, db):
    slot = tool(client, "check_availability", {"date": future_weekday().isoformat()})["slots"][0]["start_time"]
    tool(client, "book_appointment", {"name": "Jenny Tutone", "start_time": slot, "reason": "cleaning"})
    providers.email.sent.clear()
    r = end_of_call(client)
    assert r.json()["outcome"] == "booked"
    db.expire_all()
    c = db.get(Call, "call-1")
    assert c.transcript and c.summary and c.recording_url and c.duration_seconds == 120 and c.status == "ended"
    assert c.owner_notified_at is not None
    assert len(providers.email.sent) == 1 and "Appointment booked" in providers.email.sent[0]["subject"]
    cust = db.query(Customer).filter_by(phone=CALLER).one()
    assert cust.call_count == 1 and cust.name == "Jenny Tutone"
    end_of_call(client)  # Vapi retry
    assert len(providers.email.sent) == 1


def test_legacy_end_of_call_path(client, db):
    r = client.post("/vapi/end-of-call", json={"message": {"type": "end-of-call-report", "call": call_obj("c-legacy"),
                                                            "durationSeconds": 5, "endedReason": "customer-ended-call"}})
    assert r.status_code == 200
    assert db.get(Call, "c-legacy").outcome == "hangup"


def test_take_message_urgent_notifies_owner(client, db):
    b = db.get(Business, "bright-smile-dental")
    b.owner_phone = "+12125550111"
    db.commit()
    res = tool(client, "take_message", {"name": "Jenny", "message": "Crown fell out, in pain", "urgent": True})
    assert res["success"]
    m = db.get(Message, res["message_id"])
    assert m.urgent and m.phone == CALLER
    assert any("URGENT" in e["subject"] for e in providers.email.sent)
    assert any(s["to"] == "+12125550111" for s in providers.sms.sent)
    end_of_call(client)
    assert db.get(Call, "call-1").outcome == "message"


def test_unknown_tool_and_bad_json_args(client):
    body = {"message": {"type": "tool-calls", "call": call_obj(),
                        "toolCallList": [{"id": "1", "function": {"name": "hack", "arguments": "{bad json"}}]}}
    res = client.post("/vapi/tools", json=body).json()["results"][0]
    assert "Unknown tool" in res["result"]
