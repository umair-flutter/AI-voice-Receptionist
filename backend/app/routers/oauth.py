"""Google Calendar OAuth onboarding: send the client the link from
GET /api/businesses/{id}/google-connect-url; they sign in once and we store a refresh token.

Google Cloud console: OAuth client type "Web application", authorised redirect URI:
  {PUBLIC_BASE_URL}/oauth/google/callback
"""
from __future__ import annotations

import html
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import Business
from ..security import check_signature, sign

router = APIRouter(prefix="/oauth/google", tags=["oauth"])
SCOPE = "https://www.googleapis.com/auth/calendar.events https://www.googleapis.com/auth/calendar.readonly"


def _redirect_uri() -> str:
    return f"{get_settings().public_base_url.rstrip('/')}/oauth/google/callback"


@router.get("/start")
def start(business_id: str, sig: str, db: Session = Depends(get_db)):
    if not check_signature(business_id, sig):
        raise HTTPException(403, "Invalid link")
    if not db.get(Business, business_id):
        raise HTTPException(404, "Unknown business")
    s = get_settings()
    if not s.google_client_id:
        raise HTTPException(500, "GOOGLE_CLIENT_ID is not configured")
    state = f"{business_id}.{sign(business_id + ':state')}"
    q = urlencode({
        "client_id": s.google_client_id,
        "redirect_uri": _redirect_uri(),
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",  # guarantees a refresh_token
        "include_granted_scopes": "true",
        "state": state,
    })
    return RedirectResponse(f"https://accounts.google.com/o/oauth2/v2/auth?{q}")


@router.get("/callback", response_class=HTMLResponse)
def callback(code: str | None = None, state: str = "", error: str | None = None, db: Session = Depends(get_db)):
    if error:
        return HTMLResponse(f"<h2>Google connection cancelled</h2><p>{html.escape(error)}</p>", status_code=400)
    business_id, _, sig = state.rpartition(".")
    if not business_id or not check_signature(business_id + ":state", sig):
        raise HTTPException(403, "Invalid state")
    b = db.get(Business, business_id)
    if not b or not code:
        raise HTTPException(400, "Bad request")
    s = get_settings()
    r = httpx.post("https://oauth2.googleapis.com/token", data={
        "code": code,
        "client_id": s.google_client_id,
        "client_secret": s.google_client_secret,
        "redirect_uri": _redirect_uri(),
        "grant_type": "authorization_code",
    }, timeout=15)
    if r.status_code != 200:
        return HTMLResponse(f"<h2>Google connection failed</h2><pre>{html.escape(r.text[:500])}</pre>", status_code=400)
    token = r.json().get("refresh_token")
    if not token:
        return HTMLResponse("<h2>No refresh token returned</h2><p>Remove the app at myaccount.google.com/permissions and try again.</p>", status_code=400)
    b.google_refresh_token = token
    b.calendar_provider = "google"
    db.commit()
    return HTMLResponse(f"<h2>Google Calendar connected for {html.escape(b.name)}</h2><p>You can close this window.</p>")
