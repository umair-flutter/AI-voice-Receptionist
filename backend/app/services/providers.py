"""Single place that builds external clients. Tests swap attributes on `providers`."""
from __future__ import annotations

from collections.abc import Callable

import httpx

from ..config import get_settings
from ..models import Business
from .calendar import CalCom, CalendarProvider, GoogleCalendar, LocalCalendar
from .messaging import EmailSender, SmsSender, VapiClient


class Providers:
    def __init__(self):
        s = get_settings()
        self.http = httpx.Client(timeout=10)
        self.sms = SmsSender(s.twilio_account_sid, s.twilio_auth_token, self.http)
        self.email = EmailSender(s.email_from, s.resend_api_key, s.smtp_host, s.smtp_port, s.smtp_user,
                                 s.smtp_password, self.http)
        self.vapi = VapiClient(s.vapi_api_key, s.vapi_api_base)
        # Override hook for tests: fn(business) -> CalendarProvider
        self.calendar_factory: Callable[[Business], CalendarProvider] | None = None

    def calendar_for(self, business: Business) -> CalendarProvider:
        if self.calendar_factory:
            return self.calendar_factory(business)
        s = get_settings()
        if business.calendar_provider == "google" and business.google_refresh_token:
            return GoogleCalendar(s.google_client_id, s.google_client_secret, business.google_refresh_token,
                                  business.google_calendar_id or "primary", self.http)
        if business.calendar_provider == "calcom" and business.calcom_api_key and business.calcom_event_type_id:
            return CalCom(business.calcom_api_key, business.calcom_event_type_id, s.calcom_api_base,
                          s.calcom_placeholder_email_domain, business.timezone, self.http)
        return LocalCalendar()


providers = Providers()
