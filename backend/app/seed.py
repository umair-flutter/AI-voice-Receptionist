"""Demo tenant: Bright Smile Dental. Edit freely or create more via POST /api/businesses."""
from sqlalchemy.orm import Session

from .models import Business

DEMO = dict(
    id="bright-smile-dental",
    name="Bright Smile Dental",
    industry="dental",
    country="US",
    timezone="America/New_York",
    phone_number=None,  # set to your Twilio number, e.g. +15551234567
    owner_name="Dr. Sarah Lee",
    owner_email="owner@example.com",
    owner_phone=None,
    transfer_number=None,  # front desk, e.g. +15551230000
    emergency_number=None,  # on-call dentist (the +1XXXXXXXXXX in the spec)
    address="123 Main Street, Suite 200, Springfield",
    website="brightsmiledental.example",
    services=[
        {"name": "New patient exam and cleaning", "duration_min": 60, "price": "$150, or covered by most insurance"},
        {"name": "Cleaning", "duration_min": 30, "price": "$95"},
        {"name": "Teeth whitening", "duration_min": 60, "price": "$299"},
        {"name": "Filling", "duration_min": 60},
        {"name": "Emergency visit", "duration_min": 30, "price": "$120 exam fee"},
        {"name": "Consultation", "duration_min": 30, "price": "Free"},
    ],
    faqs=[
        {"q": "Do you take insurance?", "a": "Yes, we accept most PPO plans including Delta Dental, Cigna, Aetna and MetLife. We do not accept HMO or Medicaid."},
        {"q": "Is there parking?", "a": "Yes, free parking behind the building."},
        {"q": "Do you see children?", "a": "Yes, patients aged 3 and up."},
        {"q": "Payment plans?", "a": "Yes, we offer CareCredit and in-house payment plans for treatments over $500."},
        {"q": "Cancellation policy?", "a": "Please give at least 24 hours notice to avoid a $50 late cancellation fee."},
    ],
    business_hours={
        "mon": [["09:00", "17:00"]], "tue": [["09:00", "17:00"]], "wed": [["09:00", "17:00"]],
        "thu": [["09:00", "17:00"]], "fri": [["09:00", "17:00"]], "sat": [["09:00", "17:00"]], "sun": [],
    },
    holidays=["2026-12-25", "2027-01-01"],
    slot_duration_min=30,
    slot_interval_min=30,
    min_notice_min=60,
    calendar_provider="local",
    mode="always",
    languages=["en", "es"],
    avg_appointment_value=180.0,
)


def seed_demo(db: Session) -> None:
    if db.get(Business, DEMO["id"]):
        return
    db.add(Business(**DEMO))
    db.commit()
