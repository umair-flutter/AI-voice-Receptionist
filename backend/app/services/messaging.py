"""Outbound SMS (Twilio) and email (Resend / SMTP). Both fall back to logging when not configured,
so the whole system runs locally without any accounts."""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import smtplib
from collections import deque
from email.message import EmailMessage

import httpx

log = logging.getLogger(__name__)


class SmsSender:
    def __init__(self, account_sid: str, auth_token: str, http: httpx.Client | None = None):
        self.sid = account_sid
        self.token = auth_token
        self.http = http or httpx.Client(timeout=10)
        self.sent: deque[dict] = deque(maxlen=200)  # recent sends, handy in dev/tests

    @property
    def configured(self) -> bool:
        return bool(self.sid and self.token)

    def send(self, to: str, body: str, from_: str | None) -> str | None:
        self.sent.append({"to": to, "from": from_, "body": body})
        if not self.configured or not from_:
            log.info("[SMS dev-mode] to=%s from=%s body=%s", to, from_, body)
            return "dev-mode"
        r = self.http.post(
            f"https://api.twilio.com/2010-04-01/Accounts/{self.sid}/Messages.json",
            data={"To": to, "From": from_, "Body": body},
            auth=(self.sid, self.token),
        )
        if r.status_code >= 300:
            log.error("Twilio SMS failed %s: %s", r.status_code, r.text[:300])
            return None
        return r.json().get("sid")


def validate_twilio_signature(auth_token: str, url: str, params: dict[str, str], signature: str) -> bool:
    """https://www.twilio.com/docs/usage/security#validating-requests"""
    payload = url + "".join(k + params[k] for k in sorted(params))
    digest = hmac.new(auth_token.encode(), payload.encode(), hashlib.sha1).digest()
    expected = base64.b64encode(digest).decode()
    return hmac.compare_digest(expected, signature or "")


class EmailSender:
    def __init__(self, sender: str, resend_api_key: str = "", smtp_host: str = "", smtp_port: int = 587,
                 smtp_user: str = "", smtp_password: str = "", http: httpx.Client | None = None):
        self.sender = sender
        self.resend_api_key = resend_api_key
        self.smtp_host = smtp_host
        self.smtp_port = smtp_port
        self.smtp_user = smtp_user
        self.smtp_password = smtp_password
        self.http = http or httpx.Client(timeout=10)
        self.sent: deque[dict] = deque(maxlen=200)

    def send(self, to: str, subject: str, html: str, text: str | None = None) -> bool:
        self.sent.append({"to": to, "subject": subject, "html": html})
        if not to:
            return False
        try:
            if self.resend_api_key:
                r = self.http.post(
                    "https://api.resend.com/emails",
                    headers={"Authorization": f"Bearer {self.resend_api_key}"},
                    json={"from": self.sender, "to": [to], "subject": subject, "html": html, "text": text or ""},
                )
                if r.status_code >= 300:
                    log.error("Resend failed %s: %s", r.status_code, r.text[:300])
                    return False
                return True
            if self.smtp_host:
                msg = EmailMessage()
                msg["From"], msg["To"], msg["Subject"] = self.sender, to, subject
                msg.set_content(text or "See HTML version.")
                msg.add_alternative(html, subtype="html")
                with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=15) as s:
                    s.starttls()
                    if self.smtp_user:
                        s.login(self.smtp_user, self.smtp_password)
                    s.send_message(msg)
                return True
        except Exception:  # never let email break a call flow
            log.exception("Email send failed")
            return False
        log.info("[EMAIL dev-mode] to=%s subject=%s", to, subject)
        return True


class VapiClient:
    def __init__(self, api_key: str, base_url: str = "https://api.vapi.ai", http: httpx.Client | None = None):
        self.api_key = api_key
        self.base = base_url.rstrip("/")
        self.http = http or httpx.Client(timeout=20)
        self.calls_created: deque[dict] = deque(maxlen=200)

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def _h(self):
        return {"Authorization": f"Bearer {self.api_key}"}

    def create_call(self, phone_number_id: str, customer_number: str, assistant: dict, metadata: dict | None = None) -> dict | None:
        body = {"phoneNumberId": phone_number_id, "customer": {"number": customer_number}, "assistant": assistant}
        if metadata:
            body["metadata"] = metadata
        self.calls_created.append(body)
        if not self.configured:
            log.info("[VAPI dev-mode] outbound call to %s", customer_number)
            return None
        r = self.http.post(f"{self.base}/call", headers=self._h(), json=body)
        if r.status_code >= 300:
            log.error("Vapi create call failed %s: %s", r.status_code, r.text[:300])
            return None
        return r.json()

    def request(self, method: str, path: str, json: dict | None = None) -> dict:
        r = self.http.request(method, f"{self.base}{path}", headers=self._h(), json=json)
        r.raise_for_status()
        return r.json() if r.content else {}
