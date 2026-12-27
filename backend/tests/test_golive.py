"""Go-live features: country emergency numbers, language rule, number connection, Twilio SMS webhook,
setup checklist, and the go_live .env helpers."""
import httpx

from app.config import Settings
from app.models import Business, utcnow
from app.prompts import build_system_prompt, emergency_number
from app.services import golive


def biz(db) -> Business:
    return db.get(Business, "bright-smile-dental")


# ---------------------------------------------------------------- prompt: country + language
def test_emergency_number_per_country():
    assert emergency_number("US") == "911"
    assert emergency_number("pk") == "1122"
    assert emergency_number("GB") == "999"
    assert emergency_number("IN") == "112"
    # Unknown country must never get another country's number.
    assert emergency_number("ZZ") == "your local emergency number"
    assert emergency_number(None) == "your local emergency number"


def test_pakistan_business_prompt_uses_1122_not_911(db):
    b = biz(db)
    b.country, b.timezone = "PK", "Asia/Karachi"
    prompt = build_system_prompt(b, utcnow())
    assert "dial 1122" in prompt and "911" not in prompt
    assert "Asia/Karachi" in prompt


def test_single_non_english_language_rule(db):
    b = biz(db)
    b.languages = ["ur"]
    assert "- Speak Urdu." in build_system_prompt(b, utcnow())
    b.languages = ["en", "ur"]
    assert "Supported: English, Urdu." in build_system_prompt(b, utcnow())


# ---------------------------------------------------------------- connect_number
class FakeVapi:
    def __init__(self):
        self.calls = []

    def request(self, method, path, json=None):
        self.calls.append((method, path, json))
        if method == "POST" and json.get("provider") == "vapi":
            return {"id": "pn-vapi", "provider": "vapi", "number": "+14155550100"}
        return {"id": "pn-1", "provider": json.get("provider", "twilio")}


def settings(**kw) -> Settings:
    base = dict(public_base_url="https://abc.trycloudflare.com", vapi_webhook_secret="sek", vapi_api_key="k",
                twilio_account_sid="AC123", twilio_auth_token="tok")
    return Settings(**{**base, **kw})


def test_connect_twilio_number(db):
    b, v = biz(db), FakeVapi()
    golive.connect_number(settings(), v, b, provider="twilio", number="+15551234567")
    method, path, body = v.calls[0]
    assert (method, path) == ("POST", "/phone-number")
    assert body["provider"] == "twilio" and body["number"] == "+15551234567"
    assert body["server"] == {"url": "https://abc.trycloudflare.com/vapi/webhook", "secret": "sek"}
    assert b.vapi_phone_number_id == "pn-1" and b.phone_number == "+15551234567"


def test_connect_free_vapi_number(db):
    b, v = biz(db), FakeVapi()
    golive.connect_number(settings(twilio_account_sid="", twilio_auth_token=""), v, b, provider="vapi", area_code="415")
    body = v.calls[0][2]
    assert body["provider"] == "vapi" and body["numberDesiredAreaCode"] == "415" and "twilioAuthToken" not in body
    assert b.vapi_phone_number_id == "pn-vapi" and b.phone_number == "+14155550100"


def test_reconnect_only_patches_server_url(db):
    """go_live re-runs this after every tunnel restart: it must update, never create a second number."""
    b, v = biz(db), FakeVapi()
    b.vapi_phone_number_id, b.phone_number = "pn-1", "+15551234567"
    golive.connect_number(settings(public_base_url="https://new.trycloudflare.com"), v, b)
    method, path, body = v.calls[0]
    assert (method, path) == ("PATCH", "/phone-number/pn-1")
    assert body["server"]["url"] == "https://new.trycloudflare.com/vapi/webhook"
    assert "number" not in body and "twilioAuthToken" not in body


def test_twilio_number_required_without_credentials(db):
    import pytest
    with pytest.raises(ValueError):
        golive.connect_number(settings(twilio_account_sid=""), FakeVapi(), biz(db), number="+15551234567")


# ---------------------------------------------------------------- Twilio API
def twilio_mock(account_type="Trial", owns_number=True):
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        if req.url.path.endswith("/Accounts/AC123.json"):
            return httpx.Response(200, json={"type": account_type})
        if req.url.path.endswith("/IncomingPhoneNumbers.json"):
            return httpx.Response(200, json={"incoming_phone_numbers": [{"sid": "PN9"}] if owns_number else []})
        if req.url.path.endswith("/IncomingPhoneNumbers/PN9.json"):
            return httpx.Response(200, json={"sid": "PN9"})
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def test_set_twilio_sms_webhook():
    http, seen = twilio_mock()
    assert golive.set_twilio_sms_webhook(settings(), "+15551234567", http) is True
    update = seen[-1]
    assert update.method == "POST" and b"SmsUrl=https%3A%2F%2Fabc.trycloudflare.com%2Ftwilio%2Fsms" in update.content


def test_set_twilio_sms_webhook_number_not_owned():
    http, _ = twilio_mock(owns_number=False)
    assert golive.set_twilio_sms_webhook(settings(), "+15551234567", http) is False


def test_twilio_account_type():
    http, _ = twilio_mock("Trial")
    assert golive.twilio_account_type(settings(), http) == "Trial"
    assert golive.twilio_account_type(settings(twilio_auth_token=""), http) is None


# ---------------------------------------------------------------- setup checklist
def statuses(rep):
    return {c.key: c.status for c in rep.checks}


def test_setup_report_nothing_configured(db):
    s = Settings(public_base_url="http://localhost:8000", vapi_api_key="", vapi_webhook_secret="",
                 twilio_account_sid="", twilio_auth_token="")
    rep = golive.setup_report(s, biz(db), online=False)
    st = statuses(rep)
    assert st["vapi_key"] == "fail" and st["public_url"] == "fail" and st["number"] == "fail"
    assert st["twilio"] == "warn" and st["secret"] == "warn"
    assert rep.live is False
    assert all(c.fix for c in rep.checks if c.status == "fail")


def test_setup_report_live(db):
    b = biz(db)
    b.vapi_phone_number_id, b.phone_number = "pn-1", "+15551234567"
    b.transfer_number = "+923001234567"  # Pakistan mobile behind a US number -> geo-permission warning
    rep = golive.setup_report(settings(), b, online=False)
    st = statuses(rep)
    assert rep.live is True
    assert st["transfer"] == "warn" and "Geo permissions" in next(c.detail for c in rep.checks if c.key == "transfer")


def test_setup_status_endpoint(client):
    r = client.get("/api/businesses/bright-smile-dental/setup-status", params={"online": "false"})
    assert r.status_code == 200
    data = r.json()
    assert data["live"] is False and {c["key"] for c in data["checks"]} >= {"vapi_key", "public_url", "number"}
    assert client.get("/api/businesses/bright-smile-dental/setup-status", headers={"X-API-Key": "bad"}).status_code == 401


# ---------------------------------------------------------------- go_live .env helpers
def test_go_live_env_helpers(tmp_path, monkeypatch):
    from scripts import go_live

    env, dash = tmp_path / ".env", tmp_path / ".env.local"
    env.write_text("# comment\nVAPI_API_KEY=abc\nVAPI_WEBHOOK_SECRET=\nSIGNING_SECRET=change-me\n", encoding="utf-8")
    dash.write_text("BACKEND_URL=http://localhost:8000\nBACKEND_API_KEY=\n", encoding="utf-8")
    monkeypatch.setattr(go_live, "ENV", env)
    monkeypatch.setattr(go_live, "DASH_ENV", dash)

    created = go_live.ensure_secrets()
    vals = go_live.read_env(env)
    assert {"VAPI_WEBHOOK_SECRET", "DASHBOARD_API_KEY", "CRON_SECRET", "SIGNING_SECRET"} <= set(created)
    assert vals["VAPI_API_KEY"] == "abc" and len(vals["VAPI_WEBHOOK_SECRET"]) > 30 and vals["SIGNING_SECRET"] != "change-me"
    assert go_live.read_env(dash)["BACKEND_API_KEY"] == vals["DASHBOARD_API_KEY"]
    assert env.read_text(encoding="utf-8").startswith("# comment\n")

    # Second run keeps existing secrets.
    assert go_live.ensure_secrets() == []
    assert go_live.read_env(env)["VAPI_WEBHOOK_SECRET"] == vals["VAPI_WEBHOOK_SECRET"]

    go_live.set_env(env, {"PUBLIC_BASE_URL": "https://x.trycloudflare.com"})
    assert go_live.read_env(env)["PUBLIC_BASE_URL"] == "https://x.trycloudflare.com"
    assert go_live.TUNNEL_RE.search("INF |  https://quiet-river-12ab.trycloudflare.com  |").group(0) \
        == "https://quiet-river-12ab.trycloudflare.com"


# ---------------------------------------------------------------- Vercel deployment
def test_reminders_job_accepts_vercel_cron_bearer(client):
    assert client.get("/jobs/reminders", headers={"Authorization": "Bearer cron"}).status_code == 200
    assert client.post("/jobs/reminders", headers={"X-Cron-Secret": "cron"}).status_code == 200
    assert client.get("/jobs/reminders", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/jobs/reminders").status_code == 401


def test_postgres_engine_options_for_serverless(monkeypatch):
    from sqlalchemy.pool import NullPool
    from app import db as dbmod

    captured = {}
    monkeypatch.setattr(dbmod, "create_engine", lambda url, **kw: captured.update(url=url, **kw) or object())
    monkeypatch.setattr(dbmod, "sessionmaker", lambda **kw: None)
    monkeypatch.setenv("VERCEL", "1")
    dbmod.configure_database("postgresql://u:p@aws-0-x.pooler.supabase.com:6543/postgres")
    assert captured["url"].startswith("postgresql+psycopg://")
    assert captured["poolclass"] is NullPool and captured["connect_args"] == {"prepare_threshold": None}
    dbmod.configure_database("sqlite://")  # restore for other tests
