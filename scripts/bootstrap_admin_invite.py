"""Local-only CLI to generate ONE email-bound bootstrap invitation for ADMIN_EMAILS.

Security guarantees:
- Requires an email address that matches server-side `ADMIN_EMAILS`.
- Never creates an account automatically and never bypasses normal registration.
- Refuses to run migrations automatically (migration v005 must already be applied).
- Stores ONLY SHA-256 hashes (`token_hash` and `allowed_email_hash`) in SQLite.
- Refuses to create a bootstrap invite if the admin account already exists OR if an
  active (unused, unrevoked, unexpired) bootstrap / email-bound invite already exists.
- Uses SQLite `BEGIN IMMEDIATE` so concurrent invocations cannot mint duplicates.
- Never echoes the email address, token hash, or email hash to stdout/stderr.
- Delivers the raw invitation code exactly once to stdout (never logged or saved).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional

from sqlalchemy import inspect, or_, select, text
from sqlalchemy.orm import Session

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.auth import (  # noqa: E402
    _ensure_utc,
    create_registration_invite,
    hash_invite_email,
    validate_email,
)
from backend.config import settings  # noqa: E402
from backend.db import SessionLocal, engine as default_engine  # noqa: E402
from backend.models import RegistrationInvite, User, utc_now  # noqa: E402

BOOTSTRAP_NOTE = "admin_bootstrap"
DEFAULT_EXPIRES_HOURS = 24
MIN_EXPIRES_HOURS = 1
MAX_EXPIRES_HOURS = 72


def issue_bootstrap_invite(
    db: Session,
    *,
    admin_email: str,
    expires_in_hours: int = DEFAULT_EXPIRES_HOURS,
    allowed_admin_emails: Optional[tuple[str, ...]] = None,
    dry_run: bool = False,
) -> tuple[Optional[str], Optional[dict]]:
    """Validate prerequisites and atomically create a single admin bootstrap invite.

    Returns `(raw_token, metadata)` on creation, or `(None, metadata)` on `--dry-run`.
    Raises `RuntimeError` with a non-PII message on any refusal condition.
    """
    configured_admins = (
        allowed_admin_emails if allowed_admin_emails is not None else settings.admin_emails
    )
    if not configured_admins:
        raise RuntimeError("ADMIN_EMAILS is not configured. Refusing to issue bootstrap invite.")

    try:
        target_email = validate_email(admin_email)
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc

    if target_email not in configured_admins:
        raise RuntimeError("Provided email does not match configured ADMIN_EMAILS.")

    if not (MIN_EXPIRES_HOURS <= int(expires_in_hours) <= MAX_EXPIRES_HOURS):
        raise RuntimeError(
            f"expires_in_hours must be between {MIN_EXPIRES_HOURS} and {MAX_EXPIRES_HOURS}."
        )

    bind = db.get_bind()
    if bind is None or not inspect(bind).has_table(RegistrationInvite.__tablename__):
        raise RuntimeError(
            "Database migration v005 (registration_invites) is not applied yet. "
            "Restart the backend safely first so v005 runs cleanly."
        )

    email_hash = hash_invite_email(target_email)
    is_sqlite = bind.dialect.name == "sqlite"
    now = utc_now()

    if is_sqlite and not dry_run:
        if db.in_transaction():
            db.rollback()
        db.execute(text("BEGIN IMMEDIATE"))

    try:
        existing_user = db.scalar(select(User).where(User.email == target_email))
        if existing_user is not None:
            raise RuntimeError(
                "An account for the configured admin email already exists. "
                "No bootstrap invitation is needed."
            )

        candidates = db.scalars(
            select(RegistrationInvite).where(
                RegistrationInvite.used_at.is_(None),
                RegistrationInvite.revoked_at.is_(None),
                or_(
                    RegistrationInvite.allowed_email_hash == email_hash,
                    RegistrationInvite.note == BOOTSTRAP_NOTE,
                ),
            )
        ).all()
        active_existing = [r for r in candidates if _ensure_utc(r.expires_at) > now]
        if active_existing:
            raise RuntimeError(
                "An active, valid bootstrap invitation already exists. "
                "Use or revoke it before creating a new one."
            )

        if dry_run:
            return None, {
                "dry_run": True,
                "eligible": True,
                "expires_in_hours": int(expires_in_hours),
                "email_restricted": True,
            }

        raw_token, row = create_registration_invite(
            db,
            created_by_user_id=None,
            expires_in_hours=int(expires_in_hours),
            note=BOOTSTRAP_NOTE,
            allowed_email=target_email,
            commit=False,
        )
        db.commit()
        db.refresh(row)
        return raw_token, {
            "invite_id": row.id,
            "note": row.note,
            "expires_at": _ensure_utc(row.expires_at).isoformat(),
            "email_restricted": bool(row.allowed_email_hash),
        }
    except Exception:
        db.rollback()
        raise


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Issue a single-use, email-bound bootstrap invitation for ADMIN_EMAILS.",
    )
    parser.add_argument(
        "--email",
        help="Configured ADMIN_EMAILS address (prompted interactively if omitted).",
    )
    parser.add_argument(
        "--expires-hours",
        type=int,
        default=DEFAULT_EXPIRES_HOURS,
        help=f"Expiration window in hours ({MIN_EXPIRES_HOURS}-{MAX_EXPIRES_HOURS}, default {DEFAULT_EXPIRES_HOURS}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate prerequisites without writing any database record or generating a code.",
    )
    args = parser.parse_args(argv)

    email_value = args.email
    if not email_value:
        if not sys.stdin.isatty():
            print("ERROR: --email is required in non-interactive mode.", file=sys.stderr)
            return 2
        email_value = input("Enter configured ADMIN_EMAILS address: ").strip()

    # Check table existence read-only before opening a write session.
    if not inspect(default_engine).has_table(RegistrationInvite.__tablename__):
        print(
            "REFUSED: Database migration v005 (registration_invites) is not applied yet. "
            "Restart the backend safely first so v005 runs cleanly.",
            file=sys.stderr,
        )
        return 1

    with SessionLocal() as db:
        try:
            raw_token, meta = issue_bootstrap_invite(
                db,
                admin_email=email_value,
                expires_in_hours=args.expires_hours,
                dry_run=args.dry_run,
            )
        except RuntimeError as exc:
            print(f"REFUSED: {exc}", file=sys.stderr)
            return 1

    if args.dry_run:
        print(
            "DRY_RUN_OK: Eligible to issue one email-bound admin bootstrap invitation "
            f"(expires_in_hours={meta['expires_in_hours']}, email_restricted=True)."
        )
        return 0

    print("BOOTSTRAP_INVITE_CREATED")
    print(f"invite_id: {meta['invite_id']}")
    print(f"expires_at: {meta['expires_at']}")
    print("email_restricted: true")
    print("WARNING: Copy the invitation code below now. It is shown ONCE and never stored in plaintext.")
    print(raw_token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
