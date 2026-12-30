"""Modelos del slice de respaldos."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol

from custodio_lan.slices.history.api import FileFailure, RunStatus, RunType, StartReason

MANIFEST_SCHEMA_VERSION = 1
MANIFEST_FILENAME = "manifest.json"
FAILED_MARKER_FILENAME = "FALLO.txt"
DATA_DIRNAME = "data"
STAGING_DIRNAME = ".staging"
MANIFEST_STATUS_COMPLETED = "completado"


def _slugify(value: str, max_length: int = 48) -> str:
    normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", normalized).strip("._-")
    return cleaned[:max_length]


@dataclass(frozen=True)
class SourceSpec:
    """Carpeta de origen con identificador estable."""

    source_id: str
    path: Path

    def destination_folder(self) -> str:
        raw_name = self.path.name or self.path.drive.replace(":", "") or "origen"
        readable = _slugify(raw_name) or "origen"
        suffix = _slugify(self.source_id) or "origen"
        return f"{readable}__{suffix}"


@dataclass(frozen=True)
class NasCredentials:
    """Credenciales opcionales para acceder a una ruta UNC del NAS.

    Si `username` está vacío se usa la sesión de Windows (sin autenticación
    explícita). La contraseña nunca se incluye en `repr`.
    """

    username: str = ""
    password: str | None = field(default=None, repr=False)

    @property
    def has_credentials(self) -> bool:
        return bool(self.username) or self.password is not None


@dataclass(frozen=True)
class BackupJobSpec:
    """Trabajo de respaldo resuelto desde la configuración."""

    job_id: str
    sources: tuple[SourceSpec, ...]
    destination_root: Path
    nas_credentials: NasCredentials = field(default_factory=NasCredentials)


@dataclass(frozen=True)
class ScannedFile:
    """Archivo regular encontrado en una carpeta de origen."""

    source_id: str
    origin_path: str
    relative_path: str  # relativa al origen, separada por "/"
    absolute_path: Path
    size: int
    mtime_ns: int


@dataclass(frozen=True)
class ScanResult:
    files: tuple[ScannedFile, ...]
    skipped_links: int
    skipped_ignored: int = 0


@dataclass(frozen=True)
class CopyOutcome:
    """Resultado verificado de copiar un archivo."""

    sha256: str
    size: int
    mtime_ns: int


@dataclass(frozen=True)
class FilePlan:
    """Archivos que se copiarán en la ejecución y conteos asociados."""

    to_copy: tuple[ScannedFile, ...]
    new_files: int
    modified_files: int
    unchanged_files: int


@dataclass(frozen=True)
class ManifestSource:
    source_id: str
    origin_path: str
    destination_folder: str


@dataclass(frozen=True)
class ManifestEntry:
    source_id: str
    origin_path: str
    relative_path: str
    size: int
    mtime_ns: int
    sha256: str
    destination_path: str  # relativa a la carpeta de la ejecución, separada por "/"


@dataclass(frozen=True)
class ManifestSummary:
    copied_files: int
    copied_bytes: int
    unchanged_files: int
    new_files: int
    modified_files: int
    skipped_links: int


@dataclass(frozen=True)
class RunManifest:
    """Manifiesto inmutable de una ejecución finalizada."""

    schema_version: int
    job_id: str
    run_id: str
    run_type: RunType
    status: str
    started_at: datetime
    finished_at: datetime
    sources: tuple[ManifestSource, ...]
    baseline_run_id: str | None
    baseline_manifest_path: str | None
    entries: tuple[ManifestEntry, ...]
    summary: ManifestSummary


@dataclass(frozen=True)
class BackupRequest:
    """Petición concreta para ejecutar un respaldo."""

    job: BackupJobSpec
    start_reason: StartReason
    reason_detail: str
    scheduled_for: datetime | None = None
    cancel_check: Callable[[], bool] | None = None


@dataclass(frozen=True)
class RunResult:
    """Resultado completo de una ejecución."""

    run_id: str
    job_id: str
    run_type: RunType
    status: RunStatus
    started_at: datetime
    finished_at: datetime
    duration_seconds: float
    files_copied: int
    files_unchanged: int
    bytes_copied: int
    run_dir: str | None
    manifest_path: str | None
    start_reason: StartReason
    reason_detail: str
    scheduled_for: datetime | None
    destination_root: str
    source_paths: tuple[str, ...]
    error_type: str | None = None
    error_message: str | None = None
    files_failed: int = 0
    failed_files: tuple[FileFailure, ...] = ()

    @property
    def succeeded(self) -> bool:
        return self.status is RunStatus.EXITO


class FileCopier(Protocol):
    """Puerto de copia verificada y sin sobrescritura."""

    def copy_verified(
        self,
        source_path: Path,
        staging_path: Path,
        final_path: Path,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> CopyOutcome:
        """Copia, verifica y finaliza un archivo; lanza BackupError si falla."""


class NetworkAuthenticator(Protocol):
    """Puerto de autenticación opcional contra el recurso compartido del NAS."""

    def ensure_access(self, destination: Path, credentials: NasCredentials) -> None:
        """Garantiza acceso al destino o lanza NetworkAccessError."""
