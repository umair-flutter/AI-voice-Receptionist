"""CRM sync (pro add-on). Generic JSON webhook works with Zapier, Make, n8n, GoHighLevel, etc.
Optional native HubSpot contact upsert."""
from __future__ import annotations

import logging

from ..models import Business, Call
from .providers import providers

log = logging.getLogger(__name__)


def sync_call(business: Business, call: Call, appointment: dict | None = None) -> None:
    payload = {
        "event": "call.completed",
        "business_id": business.id,
        "call_id": call.id,
        "caller_phone": call.customer_phone,
        "caller_name": call.customer_name,
        "outcome": call.outcome,
        "summary": call.summary,
        "duration_seconds": call.duration_seconds,
        "recording_url": call.recording_url,
        "structured_data": call.structured_data,
        "appointment": appointment,
    }
    if business.crm_webhook_url:
        try:
            providers.http.post(business.crm_webhook_url, json=payload, timeout=8)
        except Exception:
            log.exception("CRM webhook failed for %s", business.id)
    if business.hubspot_token and call.customer_phone:
        _hubspot_upsert(business, call)


def _hubspot_upsert(business: Business, call: Call) -> None:
    first, _, last = (call.customer_name or "").partition(" ")
    props = {"phone": call.customer_phone, "hs_lead_status": "NEW"}
    if first:
        props["firstname"] = first
    if last:
        props["lastname"] = last
    try:
        r = providers.http.post(
            "https://api.hubapi.com/crm/v3/objects/contacts",
            headers={"Authorization": f"Bearer {business.hubspot_token}"},
            json={"properties": props},
            timeout=8,
        )
        if r.status_code not in (200, 201, 409):  # 409 = contact already exists
            log.warning("HubSpot upsert %s: %s", r.status_code, r.text[:200])
    except Exception:
        log.exception("HubSpot sync failed")
