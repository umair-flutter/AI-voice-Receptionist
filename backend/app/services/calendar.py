"""Calendar providers: Google Calendar, Cal.com, and a local (DB-only) provider for demos.

Every provider implements the same small interface so availability/booking logic is shared.
Our own `appointments` table is always checked as well, so even the local provider never double-books.
"""
from __future__ import annotations

import logging
import threading
import time as _time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Protocol

import httpx

from .timeutil import parse_iso_utc

log = logging.getLogger(__name__)


class CalendarError(Exception):
    pass


@dataclass
class EventDraft:
    summary: str
    description: str
    start: datetime  # aware
    end: datetime  # aware
    timezone: str
    attendee_name: str
    attendee_phone: str
    attendee_email: str | None = None
    appointment_id: str | None = None


class CalendarProvider(Protocol):
    name: str

    def busy(self, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]: ...

    def available_starts(self, start: datetime, end: datetime, duration_min: int) -> set[datetime] | None:
        """Providers with their own slot engine (Cal.com) return allowed starts; others return None."""
        ...

    def create_event(self, draft: EventDraft) -> str | None: ...

    def update_event(self, event_id: str, draft: EventDraft) -> str | None:
        """Move an event. Returns the (possibly new) event id."""
        ...

    def delete_event(self, event_id: str, reason: str | None = None) -> None: ...


class LocalCalendar:
    """No external calendar: the appointments table is the calendar."""

    name = "local"

    def busy(self, start, end):
        return []

    def available_starts(self, start, end, duration_min):
        return None

    def create_event(self, draft):
        return None

    def update_event(self, event_id, draft):
        return event_id

    def delete_event(self, event_id, reason=None):
        return None


class GoogleCalendar:
    name = "google"
    TOKEN_URL = "https://oauth2.googleapis.com/token"
    API = "https://www.googleapis.com/calendar/v3"
    _token_cache: dict[str, tuple[str, float]] = {}
    _lock = threading.Lock()

    def __init__(self, client_id: str, client_secret: str, refresh_token: str, calendar_id: str = "primary",
                 http: httpx.Client | None = None):
        if not (client_id and client_secret and refresh_token):
            raise CalendarError("Google Calendar is not connected for this business")
        self.client_id = client_id
        self.client_secret = client_secret
        self.refresh_token = refresh_token
        self.calendar_id = calendar_id or "primary"
        self.http = http or httpx.Client(timeout=10)

    def _access_token(self) -> str:
        with self._lock:
            cached = self._token_cache.get(self.refresh_token)
            if cached and cached[1] > _time.time() + 60:
                return cached[0]
            r = self.http.post(self.TOKEN_URL, data={
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "refresh_token": self.refresh_token,
                "grant_type": "refresh_token",
            })
            if r.status_code != 200:
                raise CalendarError(f"Google token refresh failed: {r.status_code} {r.text[:200]}")
            data = r.json()
            self._token_cache[self.refresh_token] = (data["access_token"], _time.time() + data.get("expires_in", 3600))
            return data["access_token"]

    def _headers(self):
        return {"Authorization": f"Bearer {self._access_token()}"}

    def _cal_url(self, suffix: str = "") -> str:
        from urllib.parse import quote

        return f"{self.API}/calendars/{quote(self.calendar_id, safe='')}{suffix}"

    def busy(self, start, end):
        r = self.http.post(f"{self.API}/freeBusy", headers=self._headers(), json={
            "timeMin": start.astimezone(timezone.utc).isoformat(),
            "timeMax": end.astimezone(timezone.utc).isoformat(),
            "items": [{"id": self.calendar_id}],
        })
        if r.status_code != 200:
            raise CalendarError(f"Google freeBusy failed: {r.status_code} {r.text[:200]}")
        cal = r.json().get("calendars", {}).get(self.calendar_id, {})
        if cal.get("errors"):
            raise CalendarError(f"Google freeBusy error: {cal['errors']}")
        out = []
        for b in cal.get("busy", []):
            s, e = parse_iso_utc(b["start"]), parse_iso_utc(b["end"])
            if s and e:
                out.append((s, e))
        return out

    def available_starts(self, start, end, duration_min):
        return None

    def _event_body(self, d: EventDraft) -> dict:
        return {
            "summary": d.summary,
            "description": d.description,
            "start": {"dateTime": d.start.isoformat(), "timeZone": d.timezone},
            "end": {"dateTime": d.end.isoformat(), "timeZone": d.timezone},
            "extendedProperties": {"private": {"appointment_id": d.appointment_id or "", "source": "ai-receptionist"}},
            "reminders": {"useDefault": True},
        }

    def create_event(self, draft):
        r = self.http.post(self._cal_url("/events"), headers=self._headers(), json=self._event_body(draft))
        if r.status_code not in (200, 201):
            raise CalendarError(f"Google create event failed: {r.status_code} {r.text[:200]}")
        return r.json()["id"]

    def update_event(self, event_id, draft):
        r = self.http.patch(self._cal_url(f"/events/{event_id}"), headers=self._headers(), json=self._event_body(draft))
        if r.status_code != 200:
            raise CalendarError(f"Google update event failed: {r.status_code} {r.text[:200]}")
        return event_id

    def delete_event(self, event_id, reason=None):
        r = self.http.delete(self._cal_url(f"/events/{event_id}"), headers=self._headers())
        if r.status_code not in (200, 204, 404, 410):
            raise CalendarError(f"Google delete event failed: {r.status_code} {r.text[:200]}")


class CalCom:
    """Cal.com API v2. Cal.com owns availability rules (event type), so we ask it for slots."""

    name = "calcom"

    def __init__(self, api_key: str, event_type_id: int, base_url: str, placeholder_domain: str,
                 tz: str, http: httpx.Client | None = None):
        if not (api_key and event_type_id):
            raise CalendarError("Cal.com is not configured for this business")
        self.api_key = api_key
        self.event_type_id = event_type_id
        self.base = base_url.rstrip("/")
        self.placeholder_domain = placeholder_domain
        self.tz = tz
        self.http = http or httpx.Client(timeout=10)

    def _h(self, version: str) -> dict:
        return {"Authorization": f"Bearer {self.api_key}", "cal-api-version": version}

    def busy(self, start, end):
        return []

    def available_starts(self, start, end, duration_min):
        r = self.http.get(f"{self.base}/slots", headers=self._h("2024-09-04"), params={
            "eventTypeId": self.event_type_id,
            "start": start.astimezone(timezone.utc).isoformat(),
            "end": end.astimezone(timezone.utc).isoformat(),
            "timeZone": self.tz,
        })
        if r.status_code != 200:
            raise CalendarError(f"Cal.com slots failed: {r.status_code} {r.text[:200]}")
        out: set[datetime] = set()
        for _day, slots in (r.json().get("data") or {}).items():
            for s in slots:
                dt = parse_iso_utc(s.get("start") if isinstance(s, dict) else s)
                if dt:
                    out.add(dt.astimezone(timezone.utc))
        return out

    def _email(self, d: EventDraft) -> str:
        if d.attendee_email:
            return d.attendee_email
        digits = "".join(c for c in d.attendee_phone if c.isdigit())
        return f"caller{digits}@{self.placeholder_domain}"

    def create_event(self, draft):
        body = {
            "start": draft.start.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
            "eventTypeId": self.event_type_id,
            "attendee": {
                "name": draft.attendee_name,
                "email": self._email(draft),
                "timeZone": draft.timezone,
                "phoneNumber": draft.attendee_phone,
            },
            "metadata": {"appointment_id": draft.appointment_id or "", "source": "ai-receptionist"},
            "bookingFieldsResponses": {"notes": draft.description[:500]},
        }
        r = self.http.post(f"{self.base}/bookings", headers=self._h("2024-08-13"), json=body)
        if r.status_code not in (200, 201):
            raise CalendarError(f"Cal.com booking failed: {r.status_code} {r.text[:200]}")
        data = r.json().get("data") or {}
        return data.get("uid") or str(data.get("id"))

    def update_event(self, event_id, draft):
        r = self.http.post(f"{self.base}/bookings/{event_id}/reschedule", headers=self._h("2024-08-13"), json={
            "start": draft.start.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
            "reschedulingReason": "Rescheduled by caller via AI receptionist",
        })
        if r.status_code not in (200, 201):
            raise CalendarError(f"Cal.com reschedule failed: {r.status_code} {r.text[:200]}")
        data = r.json().get("data") or {}
        return data.get("uid") or event_id

    def delete_event(self, event_id, reason=None):
        r = self.http.post(f"{self.base}/bookings/{event_id}/cancel", headers=self._h("2024-08-13"),
                           json={"cancellationReason": reason or "Cancelled by caller"})
        if r.status_code not in (200, 201, 404):
            raise CalendarError(f"Cal.com cancel failed: {r.status_code} {r.text[:200]}")


def window(start: datetime, minutes: int) -> tuple[datetime, datetime]:
    return start, start + timedelta(minutes=minutes)
