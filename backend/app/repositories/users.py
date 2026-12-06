"""User data access. Writes go through the database's SECURITY DEFINER functions or the
self-update RLS policy; nothing here bypasses RLS."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from app.models import User


@dataclass(frozen=True, slots=True)
class LoginRecord:
    user_id: uuid.UUID
    password_hash: str
    is_active: bool


def register(db: Session, *, email: str, password_hash: str, full_name: str,
             preferred_language: str | None) -> uuid.UUID:
    return db.execute(
        text("SELECT app.register_user(:email, :hash, :name, :lang)"),
        {"email": email, "hash": password_hash, "name": full_name, "lang": preferred_language},
    ).scalar_one()


def get_login_record(db: Session, email: str) -> LoginRecord | None:
    row = db.execute(
        text("SELECT user_id, password_hash, is_active FROM app.get_login_user(:email)"),
        {"email": email},
    ).one_or_none()
    return LoginRecord(row.user_id, row.password_hash, row.is_active) if row else None


def get(db: Session, user_id: uuid.UUID) -> User | None:
    """Requires a user or tenant context (RLS: self or member of the current company)."""
    return db.scalar(select(User).where(User.id == user_id))


def get_password_hash(db: Session, user_id: uuid.UUID) -> str | None:
    return db.scalar(select(User.password_hash).where(User.id == user_id))


def record_login(db: Session, user_id: uuid.UUID, new_password_hash: str | None = None) -> None:
    values: dict = {"last_login_at": func.now()}
    if new_password_hash:
        values["password_hash"] = new_password_hash
    db.execute(update(User).where(User.id == user_id).values(**values))


def set_password_hash(db: Session, user_id: uuid.UUID, password_hash: str) -> None:
    db.execute(update(User).where(User.id == user_id).values(password_hash=password_hash))
