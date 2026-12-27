import hashlib
import hmac
import logging

from fastapi import Header, HTTPException, Request

from .config import get_settings

log = logging.getLogger(__name__)


def verify_vapi(request: Request, x_vapi_secret: str | None = Header(default=None),
                authorization: str | None = Header(default=None)) -> None:
    secret = get_settings().vapi_webhook_secret
    if not secret:
        if get_settings().is_production:
            raise HTTPException(500, "VAPI_WEBHOOK_SECRET must be set in production")
        return
    supplied = x_vapi_secret or (authorization[7:] if authorization and authorization.lower().startswith("bearer ") else None)
    if not supplied or not hmac.compare_digest(supplied, secret):
        raise HTTPException(401, "Invalid Vapi secret")


def verify_api_key(x_api_key: str | None = Header(default=None)) -> None:
    key = get_settings().dashboard_api_key
    if not key:
        if get_settings().is_production:
            raise HTTPException(500, "DASHBOARD_API_KEY must be set in production")
        return
    if not x_api_key or not hmac.compare_digest(x_api_key, key):
        raise HTTPException(401, "Invalid API key")


def verify_cron(x_cron_secret: str | None = Header(default=None), authorization: str | None = Header(default=None)) -> None:
    secret = get_settings().cron_secret
    if not secret:
        if get_settings().is_production:
            raise HTTPException(500, "CRON_SECRET must be set in production")
        return
    # X-Cron-Secret header, or `Authorization: Bearer <secret>` (what Vercel Cron sends).
    supplied = x_cron_secret or (authorization[7:] if authorization and authorization.lower().startswith("bearer ") else None)
    if not supplied or not hmac.compare_digest(supplied, secret):
        raise HTTPException(401, "Invalid cron secret")


def sign(value: str) -> str:
    return hmac.new(get_settings().signing_secret.encode(), value.encode(), hashlib.sha256).hexdigest()[:32]


def check_signature(value: str, sig: str) -> bool:
    return hmac.compare_digest(sign(value), sig or "")
