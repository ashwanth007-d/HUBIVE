"""Migration v001: Initial HUBIVE relational schema (SQLite & PostgreSQL)."""

from __future__ import annotations

from sqlalchemy.engine import Engine

from backend.models import Base

VERSION = 1
NAME = "initial_schema"


def upgrade(engine: Engine) -> None:
    """Create all initial HUBIVE tables, constraints, and indexes idempotently."""
    Base.metadata.create_all(bind=engine, checkfirst=True)
