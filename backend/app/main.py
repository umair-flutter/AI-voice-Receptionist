import logging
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


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    logging.basicConfig(level=s.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    init_db()
    if s.seed_demo:
        db = SessionLocal()
        try:
            seed_demo(db)
        finally:
            db.close()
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


@app.get("/health")
def health(db=Depends(get_db)):
    db.execute(text("select 1"))
    return {"ok": True}


@app.post("/jobs/reminders", dependencies=[Depends(verify_cron)], tags=["jobs"])
def reminders_job(db=Depends(get_db)):
    """Call every 5-15 minutes from cron (Render cron, GitHub Actions, Supabase pg_cron + http, etc.)."""
    return run_reminders(db)
