"""Going live: connect a phone number to Vapi, point Twilio SMS at us, and report what is still missing.

Used by scripts/setup_vapi.py, scripts/go_live.py and GET /api/setup-status.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import httpx
import phonenumbers

from ..config import Settings
from ..models import Business

log = logging.getLogger(__name__)

TWILIO_API = "https://api.twilio.com/2010-04-01"


# ---------------------------------------------------------------- Twilio
def twilio_account_type(s: Settings, http: httpx.Client | None = None) -> str | None:
    """'Trial' or 'Full', or None if the credentials are missing/invalid/unreachable."""
    if not (s.twilio_account_sid and s.twilio_auth_token):
        return None
    http = http or httpx.Client(timeout=8)
    try:
        r = http.get(f"{TWILIO_API}/Accounts/{s.twilio_account_sid}.json",
                     auth=(s.twilio_account_sid, s.twilio_auth_token))
    except httpx.HTTPError:
        return None
    if r.status_code != 200:
        return None
    return r.json().get("type")


def twilio_number_sid(s: Settings, number: str, http: httpx.Client | None = None) -> str | None:
    """The PN... sid of a number owned by this Twilio account, or None."""
    http = http or httpx.Client(timeout=8)
    r = http.get(f"{TWILIO_API}/Accounts/{s.twilio_account_sid}/IncomingPhoneNumbers.json",
                 params={"PhoneNumber": number}, auth=(s.twilio_account_sid, s.twilio_auth_token))
    r.raise_for_status()
    nums = r.json().get("incoming_phone_numbers") or []
    return nums[0]["sid"] if nums else None


def set_twilio_sms_webhook(s: Settings, number: str, http: httpx.Client | None = None) -> bool:
    """Point the number's 'A message comes in' webhook at POST {PUBLIC_BASE_URL}/twilio/sms."""
    http = http or httpx.Client(timeout=8)
    sid = twilio_number_sid(s, number, http)
    if not sid:
        log.warning("Twilio number %s not found in this account; SMS webhook not set", number)
        return False
    r = http.post(f"{TWILIO_API}/Accounts/{s.twilio_account_sid}/IncomingPhoneNumbers/{sid}.json",
                  data={"SmsUrl": f"{s.public_base_url.rstrip('/')}/twilio/sms", "SmsMethod": "POST"},
                  auth=(s.twilio_account_sid, s.twilio_auth_token))
    r.raise_for_status()
    return True


# ---------------------------------------------------------------- Vapi
def vapi_server(s: Settings) -> dict:
    server = {"url": f"{s.public_base_url.rstrip('/')}/vapi/webhook"}
    if s.vapi_webhook_secret:
        server["secret"] = s.vapi_webhook_secret
    return server


def connect_number(s: Settings, vapi, b: Business, *, provider: str = "twilio", number: str | None = None,
                   area_code: str | None = None, assistant_id: str | None = None) -> dict:
    """Create (or update) the Vapi phone number for a business and point it at our webhook.

    provider="twilio": import an existing Twilio number (needs TWILIO_* and `number`).
    provider="vapi":   create a free Vapi number (US only, no SMS); `area_code` optional.
    If the business already has a Vapi phone number, only its server URL / assistant are updated,
    which is what go_live does every time the tunnel URL changes.
    Returns the Vapi phone-number object and updates `b` (caller commits).
    """
    server = vapi_server(s)
    common: dict = {"name": b.name[:40], "server": server}
    if assistant_id:
        common["assistantId"] = assistant_id

    if b.vapi_phone_number_id:
        res = vapi.request("PATCH", f"/phone-number/{b.vapi_phone_number_id}", common)
    elif provider == "vapi":
        body = {"provider": "vapi", **common}
        if area_code:
            body["numberDesiredAreaCode"] = area_code
        res = vapi.request("POST", "/phone-number", body)
    else:
        if not number:
            raise ValueError("A Twilio number is required")
        if not (s.twilio_account_sid and s.twilio_auth_token):
            raise ValueError("Set TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN in .env first")
        res = vapi.request("POST", "/phone-number", {
            "provider": "twilio", "number": number, "twilioAccountSid": s.twilio_account_sid,
            "twilioAuthToken": s.twilio_auth_token, **common})

    b.vapi_phone_number_id = res["id"]
    if res.get("number"):
        b.phone_number = res["number"]
    elif number:
        b.phone_number = number
    return res


# ---------------------------------------------------------------- setup checklist
@dataclass
class Check:
    key: str
    label: str
    status: str  # ok | warn | fail
    detail: str = ""
    fix: str = ""

    def as_dict(self) -> dict:
        return {"key": self.key, "label": self.label, "status": self.status, "detail": self.detail, "fix": self.fix}


@dataclass
class SetupReport:
    checks: list[Check] = field(default_factory=list)

    def add(self, *a, **kw):
        self.checks.append(Check(*a, **kw))

    @property
    def live(self) -> bool:
        must = {"vapi_key", "public_url", "number"}
        return all(c.status == "ok" for c in self.checks if c.key in must)

    def as_dict(self) -> dict:
        return {"live": self.live, "checks": [c.as_dict() for c in self.checks],
                "summary": {k: sum(1 for c in self.checks if c.status == k) for k in ("ok", "warn", "fail")}}


def _region(e164: str | None) -> str | None:
    try:
        return phonenumbers.region_code_for_number(phonenumbers.parse(e164 or "", None))
    except phonenumbers.NumberParseException:
        return None


def _vapi_key_works(s: Settings, http: httpx.Client) -> bool | None:
    try:
        r = http.get(f"{s.vapi_api_base.rstrip('/')}/phone-number", headers={"Authorization": f"Bearer {s.vapi_api_key}"},
                     params={"limit": 1})
    except httpx.HTTPError:
        return None
    return r.status_code == 200


def _public_url_reachable(s: Settings, http: httpx.Client) -> bool:
    try:
        return http.get(f"{s.public_base_url.rstrip('/')}/health").status_code == 200
    except httpx.HTTPError:
        return False


def setup_report(s: Settings, b: Business, *, online: bool = True, http: httpx.Client | None = None) -> SetupReport:
    """What is configured, what is missing, and how to fix it. `online=False` skips network checks (tests)."""
    http = http or httpx.Client(timeout=6)
    rep = SetupReport()

    # Vapi (the voice AI) is the only hard requirement.
    if not s.vapi_api_key:
        rep.add("vapi_key", "Vapi API key", "fail", "Not set: the AI cannot answer calls.",
                "Sign up at vapi.ai, copy the Private key from API Keys, and set VAPI_API_KEY in backend/.env.")
    else:
        works = _vapi_key_works(s, http) if online else True
        if works is False:
            rep.add("vapi_key", "Vapi API key", "fail", "Vapi rejected the key.",
                    "Use the PRIVATE key (not the public one) from dashboard.vapi.ai → API Keys.")
        elif works is None:
            rep.add("vapi_key", "Vapi API key", "warn", "Set, but Vapi could not be reached to verify it.")
        else:
            rep.add("vapi_key", "Vapi API key", "ok", "Set and accepted by Vapi.")

    # Public URL that Vapi/Twilio can call.
    url = s.public_base_url
    if url.startswith("http://localhost") or url.startswith("http://127.") or not url.startswith("https://"):
        rep.add("public_url", "Public backend URL", "fail", f"PUBLIC_BASE_URL is {url}; Vapi cannot reach it.",
                "Run `python -m scripts.go_live` (starts a free tunnel and fills this in), or deploy and set the https URL.")
    elif online and not _public_url_reachable(s, http):
        rep.add("public_url", "Public backend URL", "fail", f"{url}/health does not answer.",
                "The tunnel or server is not running. Start `python -m scripts.go_live` again.")
    else:
        rep.add("public_url", "Public backend URL", "ok", url)

    # Webhook secret.
    if s.vapi_webhook_secret:
        rep.add("secret", "Webhook security", "ok", "Vapi requests are verified with a secret.")
    else:
        rep.add("secret", "Webhook security", "warn", "VAPI_WEBHOOK_SECRET is empty: anyone with the URL could call your webhooks.",
                "`python -m scripts.go_live` generates one automatically.")

    # Phone number connected to Vapi.
    if b.vapi_phone_number_id and b.phone_number:
        rep.add("number", "AI phone number", "ok", f"{b.phone_number} is connected to Vapi.")
    else:
        rep.add("number", "AI phone number", "fail", "No phone number is connected to the AI yet.",
                "Twilio: `python -m scripts.setup_vapi --number +1XXXXXXXXXX`. "
                "Free Vapi number (US, no SMS): `python -m scripts.setup_vapi --provider vapi`.")

    # Twilio (SMS). Optional.
    if not (s.twilio_account_sid and s.twilio_auth_token):
        rep.add("twilio", "Twilio (text messages)", "warn", "Not set: SMS confirmations and owner texts are only logged.",
                "Optional. Set TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN in backend/.env to send real texts.")
    else:
        kind = twilio_account_type(s, http) if online else "Unknown"
        if online and kind is None:
            rep.add("twilio", "Twilio (text messages)", "fail", "Twilio rejected the Account SID / Auth Token.",
                    "Copy both again from console.twilio.com → Account Info. The SID starts with AC.")
        elif kind == "Trial":
            rep.add("twilio", "Twilio (text messages)", "warn",
                    "Trial account: callers hear a trial notice, and calls/texts only reach VERIFIED numbers.",
                    "Verify the owner/transfer numbers in Twilio → Phone Numbers → Verified Caller IDs, or upgrade.")
        else:
            rep.add("twilio", "Twilio (text messages)", "ok", f"Connected ({kind} account).")

    # People the AI hands off to.
    if b.transfer_number:
        intl = bool(b.phone_number) and _region(b.phone_number) != _region(b.transfer_number)
        rep.add("transfer", "Transfer to a human", "warn" if intl else "ok", f"Transfers go to {b.transfer_number}."
                + (" This is an international number: enable that country in Twilio → Voice → Geo permissions."
                   if intl else ""))
    else:
        rep.add("transfer", "Transfer to a human", "warn", "No transfer number: callers who ask for a person get a message taken instead.",
                "Set 'Transfer to human' in Settings.")
    if b.owner_email or b.owner_phone:
        rep.add("owner", "Owner alerts", "ok", "Call summaries go to " + ", ".join(x for x in (b.owner_email, b.owner_phone) if x) + ".")
    else:
        rep.add("owner", "Owner alerts", "warn", "No owner email or phone: nobody is told about calls.", "Set them in Settings.")

    # Calendar.
    if b.calendar_provider == "local":
        rep.add("calendar", "Calendar", "warn", "Using the built-in calendar (bookings show in this dashboard only).",
                "Optional: connect Google Calendar from Settings.")
    else:
        rep.add("calendar", "Calendar", "ok", f"Using {b.calendar_provider}.")
    return rep
