"""SQLite-backed media candidate cache compatible with `engines/media_providers.py`.

Implements `.get(key)`, `.setex(key, ttl_seconds, value)`, and `.delete(key)`
against the Phase 3 `media_cache` table so Coverr/Pixabay/Pexels caching works
locally with zero Redis dependency.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import delete
from sqlalchemy.orm import Session, sessionmaker

from backend.db import SessionLocal
from backend.models import MediaCache, utc_now


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class SQLiteMediaCache:
    """Drop-in cache client backed by the `media_cache` SQLAlchemy table."""

    def __init__(self, session_factory: sessionmaker[Session] | None = None) -> None:
        self.session_factory = session_factory or SessionLocal

    def get(self, key: str) -> Optional[str]:
        if not key:
            return None
        try:
            with self.session_factory() as session:
                row = session.get(MediaCache, key[:255])
                if row is None:
                    return None
                if _ensure_utc(row.expires_at) <= utc_now():
                    session.delete(row)
                    session.commit()
                    return None
                return row.payload_json
        except Exception:
            return None

    def setex(self, key: str, ttl_seconds: int, value: str) -> bool:
        if not key or value is None:
            return False
        ttl = max(1, int(ttl_seconds))
        expires_at = utc_now() + timedelta(seconds=ttl)
        try:
            with self.session_factory() as session:
                row = session.get(MediaCache, key[:255])
                if row is None:
                    session.add(
                        MediaCache(
                            cache_key=key[:255],
                            payload_json=str(value),
                            expires_at=expires_at,
                        )
                    )
                else:
                    row.payload_json = str(value)
                    row.expires_at = expires_at
                session.commit()
                return True
        except Exception:
            return False

    def delete(self, key: str) -> int:
        if not key:
            return 0
        try:
            with self.session_factory() as session:
                res = session.execute(delete(MediaCache).where(MediaCache.cache_key == key[:255]))
                session.commit()
                return int(res.rowcount or 0)
        except Exception:
            return 0

    def purge_expired(self) -> int:
        """Delete expired cache entries and return the count removed."""
        try:
            now = utc_now()
            with self.session_factory() as session:
                res = session.execute(delete(MediaCache).where(MediaCache.expires_at <= now))
                session.commit()
                return int(res.rowcount or 0)
        except Exception:
            return 0
