"""ORM models. Mirrors supabase/schema.sql."""
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return uuid.uuid4().hex


class UTCDateTime(TypeDecorator):
    """Always stores UTC and always returns timezone-aware UTC datetimes (SQLite + Postgres)."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("Naive datetimes are not allowed; attach a timezone first")
        value = value.astimezone(timezone.utc)
        if dialect.name == "sqlite":
            return value.replace(tzinfo=None)
        return value

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


DEFAULT_HOURS = {
    "mon": [["09:00", "17:00"]],
    "tue": [["09:00", "17:00"]],
    "wed": [["09:00", "17:00"]],
    "thu": [["09:00", "17:00"]],
    "fri": [["09:00", "17:00"]],
    "sat": [["09:00", "17:00"]],
    "sun": [],
}


class Business(Base):
    """One row per client (clinic, salon, plumber...). Makes the backend multi-tenant."""

    __tablename__ = "businesses"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    industry: Mapped[str] = mapped_column(String(40), default="dental")  # see prompts.INDUSTRY_PRESETS
    country: Mapped[str] = mapped_column(String(2), default="US")
    timezone: Mapped[str] = mapped_column(String(64), default="America/New_York")
    phone_number: Mapped[str | None] = mapped_column(String(20), unique=True)  # Twilio number (E.164)
    vapi_phone_number_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    sms_from: Mapped[str | None] = mapped_column(String(20))  # defaults to phone_number

    # Contact / routing
    owner_name: Mapped[str | None] = mapped_column(String(120))
    owner_email: Mapped[str | None] = mapped_column(String(200))
    owner_phone: Mapped[str | None] = mapped_column(String(20))
    transfer_number: Mapped[str | None] = mapped_column(String(20))  # front desk / human
    emergency_number: Mapped[str | None] = mapped_column(String(20))  # on-call dentist/plumber
    owner_sms_summaries: Mapped[bool] = mapped_column(Boolean, default=False)

    # Knowledge
    address: Mapped[str | None] = mapped_column(String(300))
    website: Mapped[str | None] = mapped_column(String(200))
    greeting: Mapped[str | None] = mapped_column(Text)
    services: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # [{name, duration_min, price}]
    faqs: Mapped[list[dict[str, str]]] = mapped_column(JSON, default=list)  # [{q, a}]
    custom_instructions: Mapped[str | None] = mapped_column(Text)

    # Scheduling rules
    business_hours: Mapped[dict[str, list[list[str]]]] = mapped_column(JSON, default=lambda: dict(DEFAULT_HOURS))
    holidays: Mapped[list[str]] = mapped_column(JSON, default=list)  # ["2026-12-25"]
    slot_duration_min: Mapped[int] = mapped_column(Integer, default=30)
    slot_interval_min: Mapped[int] = mapped_column(Integer, default=30)
    buffer_min: Mapped[int] = mapped_column(Integer, default=0)
    min_notice_min: Mapped[int] = mapped_column(Integer, default=60)
    max_days_ahead: Mapped[int] = mapped_column(Integer, default=60)

    # Calendar integration
    calendar_provider: Mapped[str] = mapped_column(String(20), default="local")  # local | google | calcom
    google_calendar_id: Mapped[str | None] = mapped_column(String(200), default="primary")
    google_refresh_token: Mapped[str | None] = mapped_column(Text)
    calcom_api_key: Mapped[str | None] = mapped_column(Text)
    calcom_event_type_id: Mapped[int | None] = mapped_column(Integer)

    # Voice / behaviour
    mode: Mapped[str] = mapped_column(String(20), default="always")  # always | after_hours_only
    languages: Mapped[list[str]] = mapped_column(JSON, default=lambda: ["en"])
    voice_id: Mapped[str | None] = mapped_column(String(100))
    record_calls: Mapped[bool] = mapped_column(Boolean, default=True)
    personalize_returning_callers: Mapped[bool] = mapped_column(Boolean, default=True)

    # Reminders (pro add-on)
    reminders_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    reminder_hours_before: Mapped[int] = mapped_column(Integer, default=24)
    reminder_call_enabled: Mapped[bool] = mapped_column(Boolean, default=False)

    # CRM sync (pro add-on)
    crm_webhook_url: Mapped[str | None] = mapped_column(String(500))  # Zapier / Make / n8n / custom
    hubspot_token: Mapped[str | None] = mapped_column(Text)

    # Billing helper for ROI stats
    avg_appointment_value: Mapped[float] = mapped_column(Float, default=150.0)

    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    SECRET_FIELDS = ("google_refresh_token", "calcom_api_key", "hubspot_token")


class Customer(Base):
    """Lightweight CRM: every caller we have seen, per business."""

    __tablename__ = "customers"
    __table_args__ = (UniqueConstraint("business_id", "phone", name="uq_customer_phone"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    phone: Mapped[str] = mapped_column(String(20))
    name: Mapped[str | None] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(200))
    notes: Mapped[str | None] = mapped_column(Text)
    sms_opt_out: Mapped[bool] = mapped_column(Boolean, default=False)
    call_count: Mapped[int] = mapped_column(Integer, default=0)
    first_seen: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Appointment(Base):
    __tablename__ = "appointments"
    __table_args__ = (
        # Last line of defence against double-booking: one active booking per start time per business.
        Index(
            "uq_appointment_active_slot",
            "business_id",
            "start_time",
            unique=True,
            postgresql_where=text("status = 'booked'"),
            sqlite_where=text("status = 'booked'"),
        ),
        Index("ix_appointments_business_start", "business_id", "start_time"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"))
    customer_id: Mapped[str | None] = mapped_column(ForeignKey("customers.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(20), index=True)
    email: Mapped[str | None] = mapped_column(String(200))
    reason: Mapped[str | None] = mapped_column(Text)
    service: Mapped[str | None] = mapped_column(String(120))
    start_time: Mapped[datetime] = mapped_column(UTCDateTime)
    end_time: Mapped[datetime] = mapped_column(UTCDateTime)
    status: Mapped[str] = mapped_column(String(20), default="booked")  # booked | cancelled | completed | no_show
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    calendar_event_id: Mapped[str | None] = mapped_column(String(200))
    source: Mapped[str] = mapped_column(String(20), default="voice")  # voice | sms | dashboard
    call_id: Mapped[str | None] = mapped_column(String(64), index=True)
    reminder_sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    cancelled_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class Call(Base):
    __tablename__ = "calls"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # Vapi call id
    business_id: Mapped[str | None] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    direction: Mapped[str] = mapped_column(String(10), default="inbound")  # inbound | outbound
    customer_phone: Mapped[str | None] = mapped_column(String(20), index=True)
    customer_name: Mapped[str | None] = mapped_column(String(120))
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    duration_seconds: Mapped[float | None] = mapped_column(Float)
    ended_reason: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20), default="in-progress")  # in-progress | ended
    outcome: Mapped[str | None] = mapped_column(String(30))  # booked | rescheduled | cancelled | message | transferred | info | hangup
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)  # events recorded by tools during the call
    after_hours: Mapped[bool] = mapped_column(Boolean, default=False)
    summary: Mapped[str | None] = mapped_column(Text)
    transcript: Mapped[str | None] = mapped_column(Text)
    messages: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    recording_url: Mapped[str | None] = mapped_column(Text)
    cost: Mapped[float | None] = mapped_column(Float)
    structured_data: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    success_evaluation: Mapped[str | None] = mapped_column(String(50))
    sentiment: Mapped[str | None] = mapped_column(String(20))
    owner_notified_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    call_id: Mapped[str | None] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(20))
    message: Mapped[str] = mapped_column(Text)
    urgent: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="new")  # new | resolved
    channel: Mapped[str] = mapped_column(String(10), default="voice")  # voice | sms
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class ToolInvocation(Base):
    """Idempotency log: Vapi may retry a tool call; never book twice for the same toolCallId."""

    __tablename__ = "tool_invocations"

    tool_call_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    call_id: Mapped[str | None] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(60))
    arguments: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    result: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
