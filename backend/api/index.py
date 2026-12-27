"""Vercel serverless entrypoint (Vercel also auto-detects FastAPI; app.main prepares itself on Vercel)."""
from app.main import app

__all__ = ["app"]
