from datetime import timedelta

from app.models import Appointment, Business, Customer, Message, utcnow
from app.services.messaging import validate_twilio_signature
from app.services.providers import providers

from .helpers import CALLER, end_of_call, future_weekday, tool


def _book(client):
    slot = tool(client, "check_availability", {"date": future_weekday().isoformat()})["slots"][0]["start_time"]
    return tool(client, "book_appointment", {"name": "Jenny Tutone", "start_time": slot, "reason": "cleaning"})["appointment_id"]


def _sms(client, body, frm=CALLER):
    return client.post("/twilio/sms", data={"From": frm, "To": "+12125550000", "Body": body})


# ---------------- SMS replies
def test_sms_confirm_and_cancel(client, db):
    appt_id = _book(client)
    assert "confirmed" in _sms(client, "C").text
    db.expire_all()
    assert db.get(Appointment, appt_id).confirmed
    assert "cancelled" in _sms(client, "Cancel").text
    db.expire_all()
    assert db.get(Appointment, appt_id).status == "cancelled"


def test_sms_stop_blocks_future_texts(client, db):
    _sms(client, "STOP")
    assert db.query(Customer).filter_by(phone=CALLER).one().sms_opt_out
    providers.sms.sent.clear()
    _book(client)
    assert not any(s["to"] == CALLER for s in providers.sms.sent)


def test_sms_free_text_becomes_message(client, db):
    r = _sms(client, "Can I bring my son too?")
    assert "got your message" in r.text
    assert db.query(Message).filter_by(channel="sms").count() == 1


def test_twilio_signature():
    params = {"From": "+1", "Body": "hi"}
    import base64
    import hashlib
    import hmac
    url = "https://x.test/twilio/sms"
    sig = base64.b64encode(hmac.new(b"tok", (url + "Bodyhi" + "From+1").encode(), hashlib.sha1).digest()).decode()
    assert validate_twilio_signature("tok", url, params, sig)
    assert not validate_twilio_signature("tok", url, params, "bad")


# ---------------- reminders
def test_reminders_sent_once(client, db):
    db.add(Appointment(business_id="bright-smile-dental", name="Jenny", phone=CALLER,
                       start_time=utcnow() + timedelta(hours=5), end_time=utcnow() + timedelta(hours=5, minutes=30)))
    db.add(Appointment(business_id="bright-smile-dental", name="Later", phone="+16179823456",
                       start_time=utcnow() + timedelta(days=3), end_time=utcnow() + timedelta(days=3, minutes=30)))
    db.commit()
    assert client.post("/jobs/reminders").status_code == 401
    r = client.post("/jobs/reminders", headers={"X-Cron-Secret": "cron"}).json()
    assert r["sms_reminders"] == 1
    assert "Reminder" in providers.sms.sent[-1]["body"]
    r = client.post("/jobs/reminders", headers={"X-Cron-Secret": "cron"}).json()
    assert r["sms_reminders"] == 0


def test_reminder_call_when_enabled(client, db):
    b = db.get(Business, "bright-smile-dental")
    b.reminder_call_enabled, b.vapi_phone_number_id = True, "pn_123"
    db.add(Appointment(business_id=b.id, name="Jenny Tutone", phone=CALLER,
                       start_time=utcnow() + timedelta(hours=5), end_time=utcnow() + timedelta(hours=5, minutes=30)))
    db.commit()
    r = client.post("/jobs/reminders", headers={"X-Cron-Secret": "cron"}).json()
    assert r["reminder_calls"] == 1
    call = providers.vapi.calls_created[-1]
    assert call["customer"]["number"] == CALLER and "REMINDER" in call["assistant"]["model"]["messages"][0]["content"]


# ---------------- dashboard API
def test_api_requires_key(client):
    assert client.get("/api/calls", headers={"X-API-Key": "nope"}).status_code == 401


def test_api_calls_stats_csv(client):
    _book(client)
    end_of_call(client)
    calls = client.get("/api/calls").json()
    assert calls["total"] == 1 and calls["items"][0]["outcome"] == "booked"
    detail = client.get("/api/calls/call-1").json()
    assert detail["transcript"] and len(detail["appointments"]) == 1
    stats = client.get("/api/stats?days=7").json()
    assert stats["total_calls"] == 1 and stats["booked"] == 1 and stats["booking_rate"] == 1.0
    assert stats["estimated_revenue"] == 180.0 and len(stats["calls_per_day"]) == 7
    csv = client.get("/api/calls.csv")
    assert csv.status_code == 200 and "call-1" in csv.text
    assert client.get("/api/calls?q=Jenny").json()["total"] == 1
    assert client.get("/api/calls?outcome=message").json()["total"] == 0


def test_api_business_update_hides_secrets(client):
    r = client.patch("/api/businesses/bright-smile-dental",
                     json={"owner_phone": "(646) 867-5309", "google_refresh_token": "secret", "timezone": "America/Chicago"})
    body = r.json()
    assert r.status_code == 200 and body["owner_phone"] == "+16468675309"
    assert "google_refresh_token" not in body and body["google_connected"] is True
    assert client.patch("/api/businesses/bright-smile-dental", json={"timezone": "Mars/Base"}).status_code == 400


def test_api_manual_booking_and_cancel(client):
    d = future_weekday()
    r = client.post("/api/appointments", json={"name": "Walk In", "phone": "4158675309", "start_time": f"{d}T14:00"})
    assert r.status_code == 200
    appt_id = r.json()["id"]
    dup = client.post("/api/appointments", json={"name": "Dup", "phone": "6179823456", "start_time": f"{d}T14:00"})
    assert dup.status_code == 409
    assert client.post(f"/api/appointments/{appt_id}/cancel").json()["status"] == "cancelled"
    assert len(client.get("/api/appointments?status=cancelled").json()) == 1


def test_messages_resolve(client):
    mid = tool(client, "take_message", {"name": "J", "message": "Call me"})["message_id"]
    assert client.post(f"/api/messages/{mid}/resolve").json()["status"] == "resolved"


def test_assistant_preview_and_google_link(client):
    assert client.get("/api/businesses/bright-smile-dental/assistant-preview").json()["model"]["tools"]
    assert "/oauth/google/start?business_id=bright-smile-dental&sig=" in \
        client.get("/api/businesses/bright-smile-dental/google-connect-url").json()["url"]


def test_health(client):
    assert client.get("/health").json() == {"ok": True}
