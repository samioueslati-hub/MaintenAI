"""Outgoing e-mail. Phase 2.2 ships only the interface and a logging implementation;
a real provider (SMTP / transactional API) plugs in by overriding ``get_mailer``.

Messages are sent from a background task, i.e. only after the transaction that created
the invitation has committed."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

logger = logging.getLogger("maintenai.mailer")


@dataclass(frozen=True, slots=True)
class InvitationMessage:
    to: str
    company_name: str
    role_name: str
    accept_url: str | None
    token: str
    expires_at: datetime


class Mailer(Protocol):
    def send_invitation(self, message: InvitationMessage) -> None: ...


class LoggingMailer:
    """Development stand-in. Never logs the token or the link (logs are not a secure
    channel); the inviter gets the link once in the API response."""

    def send_invitation(self, message: InvitationMessage) -> None:
        logger.info("invitation e-mail not sent (no mail provider configured): company=%s role=%s",
                    message.company_name, message.role_name)


def get_mailer() -> Mailer:
    return LoggingMailer()
