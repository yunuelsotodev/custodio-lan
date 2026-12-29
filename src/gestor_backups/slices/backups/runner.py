"""Ejecutor de un respaldo completo inicial o diferencial clásico."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from uuid import uuid4

from gestor_backups.shared.clock import Clock
from gestor_backups.shared.file_ops import create_unique_directory, write_new_text
from gestor_backups.shared.time_utils import to_iso, to_utc
from gestor_backups.slices.backups.errors import BackupError, ManifestError
from gestor_backups.slices.backups.file_ops import ExclusiveFileCopier, scan_source
from gestor_backups.slices.backups.manifest import load_manifest, write_manifest
from gestor_backups.slices.backups.models import (
    DATA_DIRNAME,
    FAILED_MARKER_FILENAME,
    MANIFEST_FILENAME,
    MANIFEST_SCHEMA_VERSION,
    MANIFEST_STATUS_COMPLETED,
    STAGING_DIRNAME,
    BackupJobSpec,
    NetworkAuthenticator,
    BackupRequest,
    FileCopier,
    ManifestEntry,
    ManifestSource,
    ManifestSummary,
    NetworkAuthenticator,
    RunManifest,
    RunResult,
    ScannedFile,
)
from gestor_backups.slices.backups.planner import plan_files
from gestor_backups.slices.history.api import (
    HistoryService,
    RunFinished,
    RunStarted,
    RunStatus,
    RunType,
)

logger = logging.getLogger(__name__)


def _new_run_id(started_at: datetime) -> str:
    return f"{started_at.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}-{uuid4().hex[:8]}"


def _write_failure_marker(
    run_dir: Path,
    job_id: str,
    run_id: str,
    run_type: RunType,
    finished_at: datetime,
    error_type: str,
    error_message: str,
) -> None:
    """Deja una marca nueva en la carpeta fallida para identificarla en el NAS."""
    marker_text = "\n".join(
        [
            "RESPALDO FALLIDO — ESTA CARPETA NO ES UN RESPALDO VÁLIDO",
            f"Trabajo: {job_id}",
            f"Ejecución: {run_id}",
            f"Tipo: {run_type.value}",
            f"Fecha del fallo: {to_iso(finished_at)}",
            f"Error: {error_type}: {error_message}",
            "",
            "Los archivos .partial y las copias sin manifiesto se conservan sin borrar.",
            "No se debe restaurar nada desde esta carpeta.",
            "",
        ]
    )
    write_new_text(run_dir / FAILED_MARKER_FILENAME, marker_text)


class BackupRunner:
    """Orquesta una ejecución completa: línea base, escaneo, copia, manifiesto e historial."""

    def __init__(
        self,
        history: HistoryService,
        clock: Clock,
        copier: FileCopier | None = None,
        network: NetworkAuthenticator | None = None,
    ) -> None:
        self._history = history
        self._clock = clock
        self._copier = copier or ExclusiveFileCopier()
        self._network = network

    def run(self, request: BackupRequest) -> RunResult:
        job: BackupJobSpec = request.job
        started_at = to_utc(self._clock.now_utc())
        run_id = _new_run_id(started_at)
        baseline_ref = self._history.latest_baseline(job.job_id)
        run_type = RunType.DIFERENCIAL if baseline_ref is not None else RunType.COMPLETO
        source_paths = tuple(str(source.path) for source in job.sources)

        self._history.record_started(
            RunStarted(
                run_id=run_id,
                job_id=job.job_id,
                run_type=run_type,
                started_at=started_at,
                start_reason=request.start_reason,
                reason_detail=request.reason_detail,
                scheduled_for=request.scheduled_for,
                destination_root=str(job.destination_root),
                source_paths=source_paths,
            )
        )

        run_dir: Path | None = None
        manifest_path: Path | None = None
        files_copied = 0
        files_unchanged = 0
        bytes_copied = 0

        try:
            if self._network is not None and job.nas_credentials.has_credentials:
                self._network.ensure_access(job.destination_root, job.nas_credentials)

            baseline_manifest: RunManifest | None = None
            if baseline_ref is not None:
                baseline_manifest = load_manifest(Path(baseline_ref.manifest_path))
                if (
                    baseline_manifest.run_type is not RunType.COMPLETO
                    or baseline_manifest.job_id != job.job_id
                    or baseline_manifest.status != MANIFEST_STATUS_COMPLETED
                ):
                    raise ManifestError(
                        "El manifiesto de línea base no es el completo inicial válido del trabajo"
                    )

            scanned: list[ScannedFile] = []
            skipped_links = 0
            for source in job.sources:
                scan_result = scan_source(source)
                scanned.extend(scan_result.files)
                skipped_links += scan_result.skipped_links

            plan = plan_files(scanned, baseline_manifest)
            files_unchanged = plan.unchanged_files

            started_local = self._clock.local_zone.to_local(started_at)
            base_name = f"{started_local:%Y%m%d_%H%M%S}_{run_type.value}"
            run_dir = create_unique_directory(job.destination_root, base_name)
            manifest_path = run_dir / MANIFEST_FILENAME

            sources_by_id = {source.source_id: source for source in job.sources}
            entries: list[ManifestEntry] = []
            for scanned_file in plan.to_copy:
                source = sources_by_id[scanned_file.source_id]
                relative = PurePosixPath(scanned_file.relative_path)
                if relative.is_absolute() or any(part in ("..", "", ".") for part in relative.parts):
                    raise BackupError(
                        f"Ruta relativa inválida detectada en el origen: {scanned_file.relative_path}"
                    )
                staging_path = run_dir / STAGING_DIRNAME / f"{uuid4().hex}.partial"
                final_path = (
                    run_dir
                    / DATA_DIRNAME
                    / source.destination_folder()
                    / Path(*relative.parts)
                )
                outcome = self._copier.copy_verified(
                    scanned_file.absolute_path, staging_path, final_path
                )
                entries.append(
                    ManifestEntry(
                        source_id=scanned_file.source_id,
                        origin_path=scanned_file.origin_path,
                        relative_path=scanned_file.relative_path,
                        size=outcome.size,
                        mtime_ns=outcome.mtime_ns,
                        sha256=outcome.sha256,
                        destination_path=final_path.relative_to(run_dir).as_posix(),
                    )
                )
                files_copied += 1
                bytes_copied += outcome.size

            finished_at = to_utc(self._clock.now_utc())
            manifest = RunManifest(
                schema_version=MANIFEST_SCHEMA_VERSION,
                job_id=job.job_id,
                run_id=run_id,
                run_type=run_type,
                status=MANIFEST_STATUS_COMPLETED,
                started_at=started_at,
                finished_at=finished_at,
                sources=tuple(
                    ManifestSource(
                        source_id=source.source_id,
                        origin_path=str(source.path),
                        destination_folder=source.destination_folder(),
                    )
                    for source in job.sources
                ),
                baseline_run_id=baseline_ref.run_id if baseline_ref is not None else None,
                baseline_manifest_path=(
                    baseline_ref.manifest_path if baseline_ref is not None else None
                ),
                entries=tuple(entries),
                summary=ManifestSummary(
                    copied_files=files_copied,
                    copied_bytes=bytes_copied,
                    unchanged_files=plan.unchanged_files,
                    new_files=plan.new_files,
                    modified_files=plan.modified_files,
                    skipped_links=skipped_links,
                ),
            )
            write_manifest(manifest_path, manifest)
            duration = max(0.0, (finished_at - started_at).total_seconds())
            self._history.record_finished(
                RunFinished(
                    run_id=run_id,
                    finished_at=finished_at,
                    status=RunStatus.EXITO,
                    duration_seconds=duration,
                    files_copied=files_copied,
                    files_unchanged=files_unchanged,
                    bytes_copied=bytes_copied,
                    run_dir=str(run_dir),
                    manifest_path=str(manifest_path),
                    error_type=None,
                    error_message=None,
                )
            )
            return RunResult(
                run_id=run_id,
                job_id=job.job_id,
                run_type=run_type,
                status=RunStatus.EXITO,
                started_at=started_at,
                finished_at=finished_at,
                duration_seconds=duration,
                files_copied=files_copied,
                files_unchanged=files_unchanged,
                bytes_copied=bytes_copied,
                run_dir=str(run_dir),
                manifest_path=str(manifest_path),
                start_reason=request.start_reason,
                reason_detail=request.reason_detail,
                scheduled_for=request.scheduled_for,
                destination_root=str(job.destination_root),
                source_paths=source_paths,
            )
        except Exception as exc:  # Frontera de la ejecución: todo fallo se registra y se devuelve.
            finished_at = to_utc(self._clock.now_utc())
            duration = max(0.0, (finished_at - started_at).total_seconds())
            error_type = type(exc).__name__
            error_message = str(exc).strip() or error_type
            if len(error_message) > 2000:
                error_message = error_message[:1997] + "..."
            logger.exception(
                "Falló el respaldo %s (%s): %s", job.job_id, run_type.value, error_message
            )
            if run_dir is not None and run_dir.is_dir():
                try:
                    _write_failure_marker(
                        run_dir,
                        job.job_id,
                        run_id,
                        run_type,
                        finished_at,
                        error_type,
                        error_message[:1000],
                    )
                except Exception:
                    logger.exception(
                        "No se pudo escribir %s en la carpeta fallida %s",
                        FAILED_MARKER_FILENAME,
                        run_dir,
                    )
            try:
                self._history.record_finished(
                    RunFinished(
                        run_id=run_id,
                        finished_at=finished_at,
                        status=RunStatus.FALLO,
                        duration_seconds=duration,
                        files_copied=files_copied,
                        files_unchanged=files_unchanged,
                        bytes_copied=bytes_copied,
                        run_dir=str(run_dir) if run_dir is not None else None,
                        manifest_path=None,
                        error_type=error_type,
                        error_message=error_message,
                    )
                )
            except Exception:
                logger.exception("No se pudo registrar el fallo de la ejecución %s", run_id)
            return RunResult(
                run_id=run_id,
                job_id=job.job_id,
                run_type=run_type,
                status=RunStatus.FALLO,
                started_at=started_at,
                finished_at=finished_at,
                duration_seconds=duration,
                files_copied=files_copied,
                files_unchanged=files_unchanged,
                bytes_copied=bytes_copied,
                run_dir=str(run_dir) if run_dir is not None else None,
                manifest_path=None,
                start_reason=request.start_reason,
                reason_detail=request.reason_detail,
                scheduled_for=request.scheduled_for,
                destination_root=str(job.destination_root),
                source_paths=source_paths,
                error_type=error_type,
                error_message=error_message,
            )
