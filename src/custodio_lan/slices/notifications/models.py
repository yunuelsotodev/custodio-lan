"""Modelos del slice de notificaciones."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from custodio_lan.shared.errors import AppError
from custodio_lan.slices.history.api import FileFailure


class EmailSendError(AppError):
    """No se pudo construir o enviar el correo de fallo."""


@dataclass(frozen=True)
class SmtpConfig:
    """Configuración resuelta para enviar correo (incluye secreto en memoria)."""

    host: str
    port: int
    security: str  # "starttls", "ssl" o "none"
    username: str
    password: str | None = field(repr=False)
    from_address: str
    to_address: str
    timeout_seconds: int = 30


@dataclass(frozen=True)
class FailureReport:
    """Datos de una ejecución fallida para el correo de aviso."""

    job_id: str
    run_type: str
    started_at: datetime
    finished_at: datetime | None
    scheduled_for: datetime | None
    reason_detail: str
    destination_root: str
    sources: tuple[str, ...]
    error_type: str
    error_message: str
    run_dir: str | None = None
    failed_files: tuple[FileFailure, ...] = ()
