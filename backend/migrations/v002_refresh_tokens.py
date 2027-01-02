"""Migration v002: Add hashed refresh_tokens table for rotation & revocation."""

from __future__ import annotations

from sqlalchemy.engine import Engine

from backend.models import RefreshToken

VERSION = 2
NAME = "add_refresh_tokens"


def upgrade(engine: Engine) -> None:
    """Create the refresh_tokens table and its indexes idempotently."""
    RefreshToken.__table__.create(bind=engine, checkfirst=True)
