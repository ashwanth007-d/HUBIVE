"""Migration v003: Add persistent registration_attempts table for abuse protection."""

from __future__ import annotations

from sqlalchemy.engine import Engine

from backend.models import RegistrationAttempt

VERSION = 3
NAME = "add_registration_attempts"


def upgrade(engine: Engine) -> None:
    """Create the registration_attempts table and its indexes idempotently."""
    RegistrationAttempt.__table__.create(bind=engine, checkfirst=True)
