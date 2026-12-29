"""Modelos públicos del historial."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from custodio_lan.shared.errors import AppError


class HistoryError(AppError):
    """Error al leer o registrar el historial."""


class RunType(StrEnum):
    COMPLETO = "completo"
    DIFERENCIAL = "diferencial"


class StartReason(StrEnum):
    PROGRAMADA = "programada"
    RECUPERADA_POR_OMISION = "recuperada_por_omision"
    MANUAL = "manual"


class RunStatus(StrEnum):
    EN_CURSO = "en_curso"
    EXITO = "exito"
    FALLO = "fallo"


class NotificationStatus(StrEnum):
    ENVIADO = "enviado"
    FALLIDO = "fallido"
    OMITIDO = "omitido"


@dataclass(frozen=True)
class FileFailure:
    """Error al copiar un archivo concreto durante una ejecución."""

    source_path: str
    relative_path: str
    error_type: str
    error_message: str


@dataclass(frozen=True)
class RunStarted:
    run_id: str
    job_id: str
    run_type: RunType
    started_at: datetime
    start_reason: StartReason
    reason_detail: str
    scheduled_for: datetime | None
    destination_root: str
    source_paths: tuple[str, ...]


@dataclass(frozen=True)
class RunFinished:
    run_id: str
    finished_at: datetime
    status: RunStatus
    duration_seconds: float
    files_copied: int
    files_unchanged: int
    bytes_copied: int
    run_dir: str | None
    manifest_path: str | None
    error_type: str | None = None
    error_message: str | None = None
    recovered: bool = False
    files_failed: int = 0
    failed_files: tuple[FileFailure, ...] = ()


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    job_id: str
    run_type: RunType
    started_at: datetime
    finished_at: datetime | None
    status: RunStatus
    start_reason: StartReason
    reason_detail: str
    scheduled_for: datetime | None
    destination_root: str
    source_paths: tuple[str, ...]
    files_copied: int = 0
    files_unchanged: int = 0
    bytes_copied: int = 0
    run_dir: str | None = None
    manifest_path: str | None = None
    error_type: str | None = None
    error_message: str | None = None
    notification_status: NotificationStatus | None = None
    notification_error: str | None = None
    recovered: bool = False
    files_failed: int = 0
    failed_files: tuple[FileFailure, ...] = ()


@dataclass(frozen=True)
class BaselineReference:
    run_id: str
    manifest_path: str
    run_dir: str
    finished_at: datetime | None
