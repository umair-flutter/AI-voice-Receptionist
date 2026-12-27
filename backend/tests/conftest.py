import os
import sys
from pathlib import Path

os.environ.update({
    "DATABASE_URL": "sqlite://",
    "SEED_DEMO": "true",
    "VAPI_WEBHOOK_SECRET": "test-secret",
    "DASHBOARD_API_KEY": "test-key",
    "CRON_SECRET": "cron",
    "TWILIO_ACCOUNT_SID": "",
    "TWILIO_AUTH_TOKEN": "",
    "VAPI_API_KEY": "",
    "RESEND_API_KEY": "",
    "SMTP_HOST": "",
})
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db as dbmod  # noqa: E402
from app.services.calendar import LocalCalendar  # noqa: E402
from app.services.providers import providers  # noqa: E402


class FakeCalendar(LocalCalendar):
    """External calendar with a configurable list of busy blocks."""

    name = "fake"

    def __init__(self):
        self.busy_blocks = []
        self.created = []
        self.deleted = []

    def busy(self, start, end):
        return [(s, e) for s, e in self.busy_blocks if s < end and start < e]

    def create_event(self, draft):
        self.created.append(draft)
        return f"evt-{len(self.created)}"

    def delete_event(self, event_id, reason=None):
        self.deleted.append(event_id)


@pytest.fixture()
def calendar():
    return FakeCalendar()


@pytest.fixture()
def client(calendar):
    dbmod.configure_database("sqlite://")
    providers.calendar_factory = lambda b: calendar
    providers.sms.sent.clear()
    providers.email.sent.clear()
    providers.vapi.calls_created.clear()
    from app.main import app

    with TestClient(app) as c:
        c.headers.update({"X-Vapi-Secret": "test-secret", "X-API-Key": "test-key"})
        yield c
    providers.calendar_factory = None


@pytest.fixture()
def db(client):
    s = dbmod.SessionLocal()
    yield s
    s.close()
