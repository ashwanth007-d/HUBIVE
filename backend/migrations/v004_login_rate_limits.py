"""Migration v004: Add persistent login_attempts table for failed-login rate limiting."""

from __future__ import annotations

from sqlalchemy.engine import Engine

from backend.models import LoginAttempt

VERSION = 4
NAME = "add_login_attempts"


def upgrade(engine: Engine) -> None:
    """Create the login_attempts table and its indexes idempotently."""
    LoginAttempt.__table__.create(bind=engine, checkfirst=True)
