"""Migration v005: Add registration_invites table for invite-only registration."""

from __future__ import annotations

from sqlalchemy.engine import Engine

from backend.models import RegistrationInvite

VERSION = 5
NAME = "add_registration_invites"


def upgrade(engine: Engine) -> None:
    """Create the registration_invites table and its indexes idempotently."""
    RegistrationInvite.__table__.create(bind=engine, checkfirst=True)
