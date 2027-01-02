"""Safe, idempotent schema migration runner backed by `schema_migrations`."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from backend.migrations import (
    v001_initial_schema,
    v002_refresh_tokens,
    v003_registration_rate_limits,
    v004_login_rate_limits,
    v005_registration_invites,
)
from backend.models import SchemaMigration


@dataclass(frozen=True)
class MigrationSpec:
    version: int
    name: str
    upgrade: Callable[[Engine], None]


MIGRATIONS: tuple[MigrationSpec, ...] = (
    MigrationSpec(
        version=v001_initial_schema.VERSION,
        name=v001_initial_schema.NAME,
        upgrade=v001_initial_schema.upgrade,
    ),
    MigrationSpec(
        version=v002_refresh_tokens.VERSION,
        name=v002_refresh_tokens.NAME,
        upgrade=v002_refresh_tokens.upgrade,
    ),
    MigrationSpec(
        version=v003_registration_rate_limits.VERSION,
        name=v003_registration_rate_limits.NAME,
        upgrade=v003_registration_rate_limits.upgrade,
    ),
    MigrationSpec(
        version=v004_login_rate_limits.VERSION,
        name=v004_login_rate_limits.NAME,
        upgrade=v004_login_rate_limits.upgrade,
    ),
    MigrationSpec(
        version=v005_registration_invites.VERSION,
        name=v005_registration_invites.NAME,
        upgrade=v005_registration_invites.upgrade,
    ),
)


def run_migrations(engine: Engine) -> list[int]:
    """Apply any unapplied migrations in ascending version order.

    Returns the list of migration versions newly applied during this call.
    Safe to run multiple times on startup.
    """
    # Ensure schema_migrations table exists before querying applied versions.
    SchemaMigration.__table__.create(bind=engine, checkfirst=True)

    with Session(bind=engine) as session:
        applied = set(session.scalars(select(SchemaMigration.version)).all())

    newly_applied: list[int] = []
    for spec in sorted(MIGRATIONS, key=lambda m: m.version):
        if spec.version in applied:
            continue
        spec.upgrade(engine)
        with Session(bind=engine) as session:
            session.add(SchemaMigration(version=spec.version, name=spec.name))
            session.commit()
        newly_applied.append(spec.version)

    return newly_applied
