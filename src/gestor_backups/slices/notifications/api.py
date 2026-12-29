"""Superficie pública del slice de notificaciones."""

from gestor_backups.slices.notifications.email_notifier import (
    EmailTransport,
    SmtpFailureNotifier,
    SmtplibTransport,
    build_failure_email,
)
from gestor_backups.slices.notifications.models import (
    EmailSendError,
    FailureReport,
    SmtpConfig,
)

__all__ = [
    "EmailSendError",
    "EmailTransport",
    "FailureReport",
    "SmtpConfig",
    "SmtpFailureNotifier",
    "SmtplibTransport",
    "build_failure_email",
]
