"""One-command Vapi setup for a business.

Connects a phone number to Vapi and points it at our webhook, so every call triggers `assistant-request`
and gets a fresh, tenant-specific assistant (hours, after-hours mode, caller name...). For Twilio numbers it
also points the number's SMS webhook at /twilio/sms, so caller replies (C / CANCEL / STOP) work.

Usage (from backend/):
  python -m scripts.setup_vapi --number +15551234567                 # your Twilio number
  python -m scripts.setup_vapi --provider vapi [--area-code 415]     # free Vapi number (US only, no SMS)
  python -m scripts.setup_vapi --static-assistant                    # optional: saved assistant instead
  python -m scripts.setup_vapi --dry-run
Run it again any time PUBLIC_BASE_URL changes: it updates the existing number instead of creating another.
"""
import argparse
import json
import sys

from app.assistant import build_assistant
from app.config import get_settings
from app.db import SessionLocal, init_db
from app.models import Business, utcnow
from app.services.golive import connect_number, set_twilio_sms_webhook, vapi_server
from app.services.messaging import VapiClient
from app.services.phone import normalize_phone


def run(business_id: str, provider: str = "twilio", number: str | None = None, area_code: str | None = None,
        static_assistant: bool = False, dry_run: bool = False, quiet: bool = False) -> int:
    s = get_settings()
    say = (lambda *_: None) if quiet else print
    init_db()
    db = SessionLocal()
    try:
        b = db.get(Business, business_id)
        if not b:
            print(f"Business {business_id} not found")
            return 1
        norm = None
        if provider == "twilio" and not b.vapi_phone_number_id:
            norm = normalize_phone(number or b.phone_number, b.country)
            if not norm:
                print("Provide your Twilio number with --number +1XXXXXXXXXX (or use --provider vapi for a free number)")
                return 1
        if not s.public_base_url.startswith("https://"):
            print("WARNING: PUBLIC_BASE_URL is not a public https URL; Vapi cannot reach it. "
                  "Use `python -m scripts.go_live` or your deployed URL.")

        vapi = VapiClient(s.vapi_api_key, s.vapi_api_base)
        assistant_id = None
        if static_assistant:
            assistant = build_assistant(b, utcnow())
            if dry_run:
                print(json.dumps(assistant, indent=2))
            else:
                assistant_id = vapi.request("POST", "/assistant", assistant)["id"]
                say("Created assistant", assistant_id)

        if dry_run:
            print(json.dumps({"provider": provider, "number": norm, "existing": b.vapi_phone_number_id,
                              "server": {**vapi_server(s), "secret": "***" if s.vapi_webhook_secret else None}}, indent=2))
            return 0
        if not s.vapi_api_key:
            print("Set VAPI_API_KEY in backend/.env first (dashboard.vapi.ai > API Keys > Private key)")
            return 1

        try:
            res = connect_number(s, vapi, b, provider=provider, number=norm, area_code=area_code, assistant_id=assistant_id)
        except Exception as e:  # show Vapi's error message, not a traceback
            detail = getattr(getattr(e, "response", None), "text", "") or str(e)
            print("Vapi setup failed:", detail[:500])
            return 1
        db.commit()
        say(f"Done. {b.phone_number or '(number pending)'} -> Vapi phone number {res['id']} -> {vapi_server(s)['url']}")

        if (res.get("provider") or provider) == "twilio" and s.twilio_account_sid and b.phone_number:
            try:
                ok = set_twilio_sms_webhook(s, b.phone_number)
                say("Twilio SMS webhook ->", f"{s.public_base_url.rstrip('/')}/twilio/sms" if ok else "NOT set (number not in this Twilio account)")
            except Exception as e:
                say("Could not set the Twilio SMS webhook automatically:", e)
        say("Call", b.phone_number or "the number", "to talk to your AI receptionist.")
        return 0
    finally:
        db.close()


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--business", default=get_settings().default_business_id)
    p.add_argument("--provider", choices=["twilio", "vapi"], default="twilio",
                   help="twilio: import your Twilio number. vapi: create a free Vapi number (US only, no SMS).")
    p.add_argument("--number", help="Twilio number in E.164 (+15551234567). Defaults to the business phone_number.")
    p.add_argument("--area-code", help="Preferred US area code for a free Vapi number, e.g. 415")
    p.add_argument("--static-assistant", action="store_true", help="Create a saved Vapi assistant and attach it to the number")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    return run(a.business, a.provider, a.number, a.area_code, a.static_assistant, a.dry_run)


if __name__ == "__main__":
    sys.exit(main())
