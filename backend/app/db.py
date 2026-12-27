"""Database engine/session management (SQLAlchemy 2.0).

Production: point DATABASE_URL at Supabase Postgres
  postgresql+psycopg://postgres.<ref>:<password>@aws-0-<region>.pooler.supabase.com:5432/postgres
Local dev / tests: SQLite.
"""
import os
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import NullPool, StaticPool

from .config import get_settings


class Base(DeclarativeBase):
    pass


_engine: Engine | None = None
_SessionLocal: sessionmaker | None = None


def configure_database(url: str) -> Engine:
    """(Re)configure the global engine. Used at startup and by tests."""
    global _engine, _SessionLocal
    kwargs: dict = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if ":memory:" in url or url in ("sqlite://", "sqlite:///"):
            kwargs["poolclass"] = StaticPool
    if url.startswith("postgres://"):  # Supabase/Heroku style URL
        url = "postgresql+psycopg://" + url[len("postgres://"):]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    if url.startswith("postgresql"):
        if os.environ.get("VERCEL"):
            # Serverless: no long-lived pool per instance; Supabase's pooler does the pooling.
            kwargs["poolclass"] = NullPool
        if ":6543/" in url:
            # Supabase transaction pooler (port 6543) does not support prepared statements.
            kwargs["connect_args"] = {"prepare_threshold": None}
    _engine = create_engine(url, **kwargs)
    _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False, autoflush=False)
    return _engine


def get_engine() -> Engine:
    if _engine is None:
        configure_database(get_settings().database_url)
    assert _engine is not None
    return _engine


def SessionLocal() -> Session:  # noqa: N802 - factory with class-like name
    get_engine()
    assert _SessionLocal is not None
    return _SessionLocal()


def init_db() -> None:
    from . import models  # noqa: F401 - register models

    Base.metadata.create_all(get_engine())


def get_db() -> Iterator[Session]:
    """FastAPI dependency."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
