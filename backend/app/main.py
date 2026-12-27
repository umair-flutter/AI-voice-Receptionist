import logging
import os
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from .config import get_settings
from .db import SessionLocal, get_db, init_db
from .jobs import Scheduler, run_reminders
from .routers import api, oauth, twilio_sms, vapi
from .security import verify_cron
from .seed import seed_demo


_prepared = False


def prepare(force: bool = False) -> None:
    """Create tables and the demo business (both idempotent). The lifespan always runs it; the Vercel
    entrypoint (api/index.py) calls it once per cold start because serverless runtimes may skip lifespan."""
    global _prepared
    if _prepared and not force:
        return
    s = get_settings()
    logging.basicConfig(level=s.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    init_db()
    if s.seed_demo:
        db = SessionLocal()
        try:
            seed_demo(db)
        finally:
            db.close()
    _prepared = True


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    prepare(force=True)
    scheduler = None
    if s.enable_scheduler:
        scheduler = Scheduler(s.scheduler_interval_seconds)
        scheduler.start()
    yield
    if scheduler:
        scheduler.stop()


app = FastAPI(title="AI Voice Receptionist", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[get_settings().dashboard_url],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(vapi.router)
app.include_router(api.router)
app.include_router(twilio_sms.router)
app.include_router(oauth.router)


if os.environ.get("VERCEL"):
    prepare()  # serverless runtimes may skip ASGI lifespan: create tables / demo business on cold start


@app.get("/health")
def health(db=Depends(get_db)):
    db.execute(text("select 1"))
    return {"ok": True}


@app.api_route("/jobs/reminders", methods=["GET", "POST"], dependencies=[Depends(verify_cron)], tags=["jobs"])
def reminders_job(db=Depends(get_db)):
    """Call every 5-15 minutes from cron (Render cron, GitHub Actions, Supabase pg_cron + http, etc.).
    GET is accepted for Vercel Cron, which sends `Authorization: Bearer <CRON_SECRET>`."""
    return run_reminders(db)
