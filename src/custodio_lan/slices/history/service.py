"""Servicio de historial: añade eventos y reconstruye ejecuciones."""

from __future__ import annotations

import logging
import threading
from dataclasses import replace
from datetime import datetime
from typing import Any

from custodio_lan.shared.clock import Clock
from custodio_lan.shared.time_utils import parse_iso, to_iso, to_utc
from custodio_lan.slices.history.models import (
    BaselineReference,
    FileFailure,
    HistoryError,
    NotificationStatus,
    RunFinished,
    RunRecord,
    RunStarted,
    RunStatus,
    RunType,
    StartReason,
)
from custodio_lan.slices.history.store import JsonlHistoryStore

logger = logging.getLogger(__name__)
_EVENT_SCHEMA_VERSION = 1
_INTERRUPTED_MESSAGE = (
    "La aplicación se cerró o el equipo se apagó antes de terminar el respaldo."
)


def _optional_iso(moment: datetime | None) -> str | None:
    return to_iso(moment) if moment is not None else None


class HistoryService:
    """Superficie pública del historial append-only."""

    def __init__(self, store: JsonlHistoryStore, clock: Clock) -> None:
        self._store = store
        self._clock = clock
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # Registro de eventos
    # ------------------------------------------------------------------
    def record_started(self, started: RunStarted) -> None:
        event = {
            "event": "run_started",
            "schema_version": _EVENT_SCHEMA_VERSION,
            "run_id": started.run_id,
            "job_id": started.job_id,
            "run_type": started.run_type.value,
            "started_at": to_iso(started.started_at),
            "start_reason": started.start_reason.value,
            "reason_detail": started.reason_detail,
            "scheduled_for": _optional_iso(started.scheduled_for),
            "destination_root": started.destination_root,
            "source_paths": list(started.source_paths),
        }
        with self._lock:
            self._store.append(event)

    def record_finished(self, finished: RunFinished) -> None:
        if finished.status not in (RunStatus.EXITO, RunStatus.FALLO):
            raise HistoryError("Un resultado final solo puede ser éxito o fallo")
        if finished.status is RunStatus.EXITO and (
            finished.files_failed > 0 or finished.failed_files
        ):
            raise HistoryError(
                "Una ejecución con archivos que no se pudieron copiar no puede ser éxito"
            )
        event = self._finished_event(finished)
        with self._lock:
            self._store.append(event)

    def record_notification(
        self,
        run_id: str,
        status: NotificationStatus,
        error: str | None = None,
    ) -> None:
        event = {
            "event": "notification_finished",
            "schema_version": _EVENT_SCHEMA_VERSION,
            "run_id": run_id,
            "status": status.value,
            "attempted_at": to_iso(self._clock.now_utc()),
            "error": error,
        }
        with self._lock:
            self._store.append(event)

    @staticmethod
    def _finished_event(finished: RunFinished) -> dict[str, Any]:
        return {
            "event": "run_finished",
            "schema_version": _EVENT_SCHEMA_VERSION,
            "run_id": finished.run_id,
            "finished_at": to_iso(finished.finished_at),
            "status": finished.status.value,
            "duration_seconds": finished.duration_seconds,
            "files_copied": finished.files_copied,
            "files_unchanged": finished.files_unchanged,
            "bytes_copied": finished.bytes_copied,
            "run_dir": finished.run_dir,
            "manifest_path": finished.manifest_path,
            "error_type": finished.error_type,
            "error_message": finished.error_message,
            "recovered": finished.recovered,
            "files_failed": finished.files_failed,
            "failed_files": [
                {
                    "source_path": failure.source_path,
                    "relative_path": failure.relative_path,
                    "error_type": failure.error_type,
                    "error_message": failure.error_message,
                }
                for failure in finished.failed_files
            ],
        }

    # ------------------------------------------------------------------
    # Consultas
    # ------------------------------------------------------------------
    def list_runs(self) -> list[RunRecord]:
        """Devuelve todas las ejecuciones, de la más reciente a la más antigua."""
        with self._lock:
            events = list(self._store.read_events())
        records: dict[str, RunRecord] = {}
        order: dict[str, int] = {}
        for index, event in enumerate(events):
            kind = event.get("event")
            try:
                if kind == "run_started":
                    started_record = self._record_from_started(event)
                    records[started_record.run_id] = started_record
                    order[started_record.run_id] = index
                elif kind == "run_finished":
                    finished = self._finished_from_event(event)
                    existing = records.get(finished.run_id)
                    if existing is None:
                        logger.warning("Evento run_finished sin run_started: %s", finished.run_id)
                        continue
                    records[finished.run_id] = replace(
                        existing,
                        finished_at=finished.finished_at,
                        status=finished.status,
                        files_copied=finished.files_copied,
                        files_unchanged=finished.files_unchanged,
                        bytes_copied=finished.bytes_copied,
                        run_dir=finished.run_dir,
                        manifest_path=finished.manifest_path,
                        error_type=finished.error_type,
                        error_message=finished.error_message,
                        recovered=finished.recovered,
                        files_failed=finished.files_failed,
                        failed_files=finished.failed_files,
                    )
                elif kind == "notification_finished":
                    run_id = event.get("run_id")
                    existing = records.get(run_id) if isinstance(run_id, str) else None
                    if existing is None:
                        continue
                    status = NotificationStatus(event["status"])
                    error = event.get("error")
                    records[run_id] = replace(
                        existing,
                        notification_status=status,
                        notification_error=error if isinstance(error, str) else None,
                    )
            except (KeyError, TypeError, ValueError) as exc:
                logger.warning("Evento de historial inválido (%s): %s", kind, exc)
                continue
        return sorted(
            records.values(),
            key=lambda record: (record.started_at, order.get(record.run_id, 0)),
            reverse=True,
        )

    def get_run(self, run_id: str) -> RunRecord | None:
        for record in self.list_runs():
            if record.run_id == run_id:
                return record
        return None

    def latest_baseline(self, job_id: str) -> BaselineReference | None:
        """Devuelve el completo inicial exitoso del trabajo, si existe."""
        for record in self.list_runs():
            if (
                record.job_id == job_id
                and record.run_type is RunType.COMPLETO
                and record.status is RunStatus.EXITO
            ):
                if not record.manifest_path:
                    raise HistoryError(
                        f"El respaldo completo {record.run_id} no tiene manifiesto registrado"
                    )
                return BaselineReference(
                    run_id=record.run_id,
                    manifest_path=record.manifest_path,
                    run_dir=record.run_dir or "",
                    finished_at=record.finished_at,
                )
        return None

    def recover_interrupted(self, now_utc: datetime | None = None) -> list[RunRecord]:
        """Marca como fallidas las ejecuciones que quedaron en curso.

        Devuelve solo las ejecuciones recuperadas en esta llamada para que el
        coordinador pueda enviar el correo de fallo una única vez.
        """
        with self._lock:
            moment = to_utc(now_utc) if now_utc is not None else self._clock.now_utc()
            recovered_records: list[RunRecord] = []
            for record in self.list_runs():
                if record.status is not RunStatus.EN_CURSO:
                    continue
                duration = max(0.0, (moment - record.started_at).total_seconds())
                finished = RunFinished(
                    run_id=record.run_id,
                    finished_at=moment,
                    status=RunStatus.FALLO,
                    duration_seconds=duration,
                    files_copied=0,
                    files_unchanged=0,
                    bytes_copied=0,
                    run_dir=record.run_dir,
                    manifest_path=None,
                    error_type="EjecucionInterrumpida",
                    error_message=_INTERRUPTED_MESSAGE,
                    recovered=True,
                )
                self._store.append(self._finished_event(finished))
                recovered_records.append(
                    replace(
                        record,
                        finished_at=moment,
                        status=RunStatus.FALLO,
                        files_copied=0,
                        files_unchanged=0,
                        bytes_copied=0,
                        manifest_path=None,
                        error_type=finished.error_type,
                        error_message=finished.error_message,
                        recovered=True,
                    )
                )
            return recovered_records

    # ------------------------------------------------------------------
    # Parseo defensivo
    # ------------------------------------------------------------------
    @staticmethod
    def _record_from_started(event: dict[str, Any]) -> RunRecord:
        if event.get("schema_version") != _EVENT_SCHEMA_VERSION:
            raise ValueError("versión de evento no soportada")
        scheduled_raw = event.get("scheduled_for")
        scheduled_for = parse_iso(scheduled_raw) if isinstance(scheduled_raw, str) else None
        source_paths_raw = event.get("source_paths", [])
        if not isinstance(source_paths_raw, list) or not all(
            isinstance(item, str) for item in source_paths_raw
        ):
            raise ValueError("source_paths inválido")
        destination_root = event.get("destination_root", "")
        if not isinstance(destination_root, str):
            raise ValueError("destination_root inválido")
        return RunRecord(
            run_id=_require_str(event, "run_id"),
            job_id=_require_str(event, "job_id"),
            run_type=RunType(_require_str(event, "run_type")),
            started_at=to_utc(parse_iso(_require_str(event, "started_at"))),
            finished_at=None,
            status=RunStatus.EN_CURSO,
            start_reason=StartReason(_require_str(event, "start_reason")),
            reason_detail=str(event.get("reason_detail", "")),
            scheduled_for=scheduled_for,
            destination_root=destination_root,
            source_paths=tuple(source_paths_raw),
        )

    @staticmethod
    def _finished_from_event(event: dict[str, Any]) -> RunFinished:
        if event.get("schema_version") != _EVENT_SCHEMA_VERSION:
            raise ValueError("versión de evento no soportada")
        status = RunStatus(_require_str(event, "status"))
        if status not in (RunStatus.EXITO, RunStatus.FALLO):
            raise ValueError("estado final inválido")
        failed_files = _parse_failed_files(event.get("failed_files", []))
        return RunFinished(
            run_id=_require_str(event, "run_id"),
            finished_at=to_utc(parse_iso(_require_str(event, "finished_at"))),
            status=status,
            duration_seconds=float(event.get("duration_seconds", 0.0)),
            files_copied=int(event.get("files_copied", 0)),
            files_unchanged=int(event.get("files_unchanged", 0)),
            bytes_copied=int(event.get("bytes_copied", 0)),
            run_dir=_optional_str(event.get("run_dir")),
            manifest_path=_optional_str(event.get("manifest_path")),
            error_type=_optional_str(event.get("error_type")),
            error_message=_optional_str(event.get("error_message")),
            recovered=bool(event.get("recovered", False)),
            files_failed=int(event.get("files_failed", len(failed_files))),
            failed_files=failed_files,
        )


def _require_str(event: dict[str, Any], key: str) -> str:
    value = event.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"campo {key} inválido")
    return value


def _optional_str(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _parse_failed_files(raw: Any) -> tuple[FileFailure, ...]:
    if not isinstance(raw, list):
        raise ValueError("failed_files inválido")
    failures: list[FileFailure] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("failed_files inválido")
        values = [
            item.get(key)
            for key in ("source_path", "relative_path", "error_type", "error_message")
        ]
        if not all(isinstance(value, str) for value in values):
            raise ValueError("failed_files inválido")
        failures.append(
            FileFailure(
                source_path=values[0],
                relative_path=values[1],
                error_type=values[2],
                error_message=values[3],
            )
        )
    return tuple(failures)
