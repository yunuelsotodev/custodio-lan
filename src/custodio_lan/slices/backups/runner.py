"""Ejecutor de un respaldo completo inicial, completo de recuperación o diferencial clásico."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from uuid import uuid4

from custodio_lan.shared.clock import Clock
from custodio_lan.shared.file_ops import create_unique_directory, write_new_text
from custodio_lan.shared.time_utils import to_iso, to_utc
from custodio_lan.slices.backups.errors import (
    BackupCancelledError,
    BackupCopyError,
    BackupError,
    ManifestError,
)
from custodio_lan.slices.backups.file_ops import ExclusiveFileCopier, scan_source
from custodio_lan.slices.backups.manifest import load_manifest, write_manifest
from custodio_lan.slices.backups.models import (
    DATA_DIRNAME,
    FAILED_MARKER_FILENAME,
    MANIFEST_FILENAME,
    MANIFEST_SCHEMA_VERSION,
    MANIFEST_STATUS_COMPLETED,
    STAGING_DIRNAME,
    BackupJobSpec,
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
from custodio_lan.slices.backups.planner import plan_files
from custodio_lan.slices.history.api import (
    FileFailure,
    HistoryService,
    RunFinished,
    RunStarted,
    RunStatus,
    RunType,
)

logger = logging.getLogger(__name__)


def _new_run_id(started_at: datetime) -> str:
    return f"{started_at.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}-{uuid4().hex[:8]}"


def _raise_if_cancelled(cancel_check: Callable[[], bool] | None) -> None:
    if cancel_check is not None and cancel_check():
        raise BackupCancelledError("Respaldo detenido por el usuario.")


def _summarize_copy_failures(failures: tuple[FileFailure, ...]) -> str:
    preview = failures[:3]
    detail = "; ".join(
        f"{item.source_path}: {item.error_type}: {item.error_message}"
        for item in preview
    )
    remaining = len(failures) - len(preview)
    suffix = f" (y {remaining} archivo(s) más)" if remaining > 0 else ""
    return f"No se pudieron copiar {len(failures)} archivo(s): {detail}{suffix}"


def _write_failure_marker(
    run_dir: Path,
    job_id: str,
    run_id: str,
    run_type: RunType,
    finished_at: datetime,
    error_type: str,
    error_message: str,
    failed_files: tuple[FileFailure, ...] = (),
) -> None:
    """Deja una marca nueva en la carpeta fallida para identificarla en el NAS."""
    lines = [
        "RESPALDO FALLIDO — ESTA CARPETA NO ES UN RESPALDO VÁLIDO",
        f"Trabajo: {job_id}",
        f"Ejecución: {run_id}",
        f"Tipo: {run_type.value}",
        f"Fecha del fallo: {to_iso(finished_at)}",
        f"Error: {error_type}: {error_message}",
    ]
    if failed_files:
        lines.append("")
        lines.append(f"Archivos que no se pudieron copiar ({len(failed_files)}):")
        for failure in failed_files:
            lines.append(
                f"  - {failure.source_path}: {failure.error_type}: "
                f"{failure.error_message}"
            )
    lines.extend(
        [
            "",
            "Los archivos .partial y las copias sin manifiesto se conservan sin borrar.",
            "No se debe restaurar nada desde esta carpeta.",
            "",
        ]
    )
    write_new_text(run_dir / FAILED_MARKER_FILENAME, "\n".join(lines))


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
        source_paths = tuple(str(source.path) for source in job.sources)

        baseline_ref = self._history.latest_baseline(job.job_id)
        initial_run_type = (
            RunType.DIFERENCIAL if baseline_ref is not None else RunType.COMPLETO
        )
        run_type = initial_run_type
        baseline_manifest: RunManifest | None = None
        recovery_detail: str | None = None
        preflight_error: Exception | None = None
        network_ready = False

        # Preflight: si existe línea base, autenticar primero (cuando hay
        # credenciales del NAS) y comprobar que su manifiesto siga disponible.
        # Si el completo inicial desapareció del NAS, se ejecuta un completo de
        # recuperación que se convierte en la nueva línea base.
        if baseline_ref is not None:
            try:
                if self._network is not None and job.nas_credentials.has_credentials:
                    self._network.ensure_access(job.destination_root, job.nas_credentials)
                    network_ready = True
                try:
                    candidate_manifest = load_manifest(Path(baseline_ref.manifest_path))
                    if (
                        candidate_manifest.run_type is not RunType.COMPLETO
                        or candidate_manifest.job_id != job.job_id
                        or candidate_manifest.status != MANIFEST_STATUS_COMPLETED
                    ):
                        raise ManifestError(
                            "El manifiesto de línea base no es el completo inicial válido del trabajo"
                        )
                    baseline_manifest = candidate_manifest
                except ManifestError as exc:
                    logger.warning(
                        "La línea base de %s no está disponible; se hará un completo de "
                        "recuperación: %s",
                        job.job_id,
                        exc,
                    )
                    recovery_detail = (
                        "Completo de recuperación: no se pudo leer el manifiesto del completo "
                        f"inicial en el NAS ({exc}). Se creará una nueva línea base."
                    )
                    baseline_ref = None
                    baseline_manifest = None
                    run_type = RunType.COMPLETO
            except Exception as exc:
                # Fallo de autenticación/red antes de poder comprobar la línea base.
                preflight_error = exc
                run_type = initial_run_type

        reason_detail = request.reason_detail
        if recovery_detail:
            reason_detail = f"{request.reason_detail} {recovery_detail}".strip()

        self._history.record_started(
            RunStarted(
                run_id=run_id,
                job_id=job.job_id,
                run_type=run_type,
                started_at=started_at,
                start_reason=request.start_reason,
                reason_detail=reason_detail,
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
        failed_files: list[FileFailure] = []
        cancel_check = request.cancel_check

        try:
            _raise_if_cancelled(cancel_check)
            if preflight_error is not None:
                raise preflight_error
            if (
                not network_ready
                and self._network is not None
                and job.nas_credentials.has_credentials
            ):
                self._network.ensure_access(job.destination_root, job.nas_credentials)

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
                try:
                    _raise_if_cancelled(cancel_check)
                    outcome = self._copier.copy_verified(
                        scanned_file.absolute_path,
                        staging_path,
                        final_path,
                        cancel_check=cancel_check,
                    )
                except BackupCancelledError:
                    raise
                except (BackupError, OSError) as exc:
                    detail = str(exc).strip() or type(exc).__name__
                    failed_files.append(
                        FileFailure(
                            source_path=str(scanned_file.absolute_path),
                            relative_path=scanned_file.relative_path,
                            error_type=type(exc).__name__,
                            error_message=detail[:1000],
                        )
                    )
                    logger.warning(
                        "No se pudo copiar %s; se continúa con el siguiente archivo: %s",
                        scanned_file.absolute_path,
                        detail,
                    )
                    continue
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

            _raise_if_cancelled(cancel_check)
            if failed_files:
                raise BackupCopyError(_summarize_copy_failures(tuple(failed_files)))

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
                reason_detail=reason_detail,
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
            failed_tuple = tuple(failed_files)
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
                        failed_tuple,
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
                        files_failed=len(failed_tuple),
                        failed_files=failed_tuple,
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
                reason_detail=reason_detail,
                scheduled_for=request.scheduled_for,
                destination_root=str(job.destination_root),
                source_paths=source_paths,
                error_type=error_type,
                error_message=error_message,
                files_failed=len(failed_tuple),
                failed_files=failed_tuple,
            )
