"""Engine + session factory (lazy, so importing the app never needs a live database)."""
from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    s = get_settings()
    return create_engine(
        s.database_url,
        pool_size=s.db_pool_size,
        max_overflow=s.db_max_overflow,
        pool_timeout=s.db_pool_timeout_s,   # never wait forever for a connection
        pool_pre_ping=True,                  # drop dead connections (e.g. after a Postgres restart)
        connect_args={
            "connect_timeout": 5,
            # Server-side cap on any single statement: a runaway query cannot hold a connection forever.
            "options": f"-c statement_timeout={s.db_statement_timeout_ms}",
        },
    )


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request. Services commit explicitly; anything
    uncommitted is rolled back when the session closes, so errors never leave partial writes."""
    with get_sessionmaker()() as session:
        yield session
