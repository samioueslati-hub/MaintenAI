"""Login throttling counters (migration 0010 functions). Keys are HMAC digests."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session


def blocked_until(db: Session, keys: list[tuple[str, str]]) -> datetime | None:
    if not keys:
        return None
    scopes, hashes = zip(*keys, strict=True)
    return db.execute(
        text("SELECT app.auth_throttle_blocked_until(CAST(:scopes AS text[]), CAST(:keys AS text[]))"),
        {"scopes": list(scopes), "keys": list(hashes)},
    ).scalar()


def hit(db: Session, *, scope: str, key: str, window: timedelta, threshold: int,
        base_block: timedelta, max_block: timedelta) -> datetime | None:
    return db.execute(
        text("SELECT app.auth_throttle_hit(:scope, :key, :window, :threshold, :base, :max)"),
        {"scope": scope, "key": key, "window": window, "threshold": threshold,
         "base": base_block, "max": max_block},
    ).scalar()


def reset(db: Session, *, scope: str, key: str) -> None:
    db.execute(text("SELECT app.auth_throttle_reset(:scope, :key)"), {"scope": scope, "key": key})
