"""SQLAlchemy 2.x database engine, session management, and initialization.

Configured for SQLite by default (foreign keys + WAL mode + busy timeout) and
structured so switching `DATABASE_URL` to PostgreSQL works without rewriting
models or application queries.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from backend.config import settings
from backend.migrations.runner import run_migrations


def _is_memory_sqlite(database_url: str) -> bool:
    return database_url.startswith("sqlite") and (
        ":memory:" in database_url or database_url.rstrip("/") == "sqlite:"
    )


def _attach_sqlite_pragmas(engine: Engine, *, enable_wal: bool) -> None:
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            if enable_wal:
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()


def build_engine(database_url: str | None = None, *, echo: bool | None = None) -> Engine:
    url = (database_url or settings.database_url).strip()
    use_echo = settings.db_echo if echo is None else echo

    if url.startswith("sqlite"):
        in_memory = _is_memory_sqlite(url)
        connect_args = {"check_same_thread": False, "timeout": 30}
        eng = create_engine(url, echo=use_echo, future=True, connect_args=connect_args)
        _attach_sqlite_pragmas(eng, enable_wal=not in_memory)
        return eng

    # PostgreSQL / other SQL databases
    return create_engine(
        url,
        echo=use_echo,
        future=True,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
    )


engine: Engine = build_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def init_db(target_engine: Engine | None = None) -> list[int]:
    """Initialize schema and apply any pending migrations idempotently."""
    return run_migrations(target_engine or engine)


def check_db_connection(target_engine: Engine | None = None) -> bool:
    """Verify live database connectivity with a lightweight SELECT 1."""
    eng = target_engine or engine
    with eng.connect() as conn:
        result = conn.execute(text("SELECT 1")).scalar()
        return result == 1


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a database session with safe cleanup."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope(
    session_factory: sessionmaker[Session] | None = None,
) -> Generator[Session, None, None]:
    """Transactional context manager: commits on success, rolls back on error."""
    factory = session_factory or SessionLocal
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
