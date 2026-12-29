"""Coordinador de ejecuciones: cola única, recuperación y aviso de fallos."""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from custodio_lan.shared.clock import Clock
from custodio_lan.shared.time_utils import to_utc
from custodio_lan.slices.backups.models import (
    BackupJobSpec,
    BackupRequest,
    RunResult,
)
from custodio_lan.slices.backups.runner import BackupRunner
from custodio_lan.slices.history.api import (
    HistoryService,
    NotificationStatus,
    RunRecord,
    RunStatus,
    StartReason,
)
from custodio_lan.slices.notifications.api import (
    FailureReport,
    SmtpConfig,
)
from custodio_lan.slices.scheduling.api import (
    ON_TIME_TOLERANCE_SECONDS,
    ScheduledTrigger,
)

logger = logging.getLogger(__name__)

JobProvider = Callable[[], BackupJobSpec | None]
EmailConfigProvider = Callable[[], SmtpConfig | None]
RunListener = Callable[[RunResult], None]


class FailureNotifier(Protocol):
    """Puerto de envío de correo de fallo."""

    def send_failure(self, config: SmtpConfig, report: FailureReport) -> None:
        """Envía el aviso o lanza una excepción."""


class ManualRunStatus(StrEnum):
    ACEPTADO = "aceptado"
    OCUPADO = "ocupado"
    SIN_CONFIGURAR = "sin_configurar"


@dataclass(frozen=True)
class _QueuedRun:
    job: BackupJobSpec
    trigger: ScheduledTrigger | None = None


class BackupCoordinator:
    """Ejecuta un respaldo a la vez en un hilo trabajador de baja carga."""

    def __init__(
        self,
        runner: BackupRunner,
        history: HistoryService,
        notifier: FailureNotifier,
        job_provider: JobProvider,
        email_config_provider: EmailConfigProvider,
        clock: Clock,
    ) -> None:
        self._runner = runner
        self._history = history
        self._notifier = notifier
        self._job_provider = job_provider
        self._email_config_provider = email_config_provider
        self._clock = clock

        self._queue: queue.Queue[_QueuedRun | None] = queue.Queue()
        self._condition = threading.Condition()
        self._pending = 0
        self._recovering = False
        self._worker: threading.Thread | None = None
        self._cancel_event: threading.Event | None = None
        self._listeners: list[RunListener] = []
        self._listeners_lock = threading.Lock()

    # ------------------------------------------------------------------
    # Ciclo de vida
    # ------------------------------------------------------------------
    def start(self) -> None:
        with self._condition:
            if self._worker is not None and self._worker.is_alive():
                return
            self._recovering = True
            worker = threading.Thread(
                target=self._worker_loop, name="trabajador-respaldos", daemon=True
            )
            self._worker = worker
        worker.start()

    def shutdown(self, timeout: float = 5.0) -> None:
        worker = self._worker
        if worker is not None and worker.is_alive():
            self._queue.put(None)
            worker.join(timeout=timeout)

    def add_listener(self, listener: RunListener) -> None:
        with self._listeners_lock:
            self._listeners.append(listener)

    @property
    def is_busy(self) -> bool:
        with self._condition:
            return self._pending > 0 or self._recovering

    @property
    def is_running(self) -> bool:
        """Indica si hay un respaldo ejecutándose ahora mismo."""
        with self._condition:
            return self._cancel_event is not None

    def cancel_current(self) -> bool:
        """Pide detener la ejecución en curso; devuelve True si la señaló."""
        with self._condition:
            event = self._cancel_event
            if event is None:
                return False
            event.set()
            return True

    def wait_until_idle(self, timeout: float | None = None) -> bool:
        """Espera a que no haya ejecuciones pendientes (útil en pruebas)."""

        def _idle() -> bool:
            return self._pending == 0 and not self._recovering

        with self._condition:
            if timeout is None:
                while not _idle():
                    self._condition.wait()
                return True
            return self._condition.wait_for(_idle, timeout=timeout)

    # ------------------------------------------------------------------
    # Entradas
    # ------------------------------------------------------------------
    def submit_manual(self) -> ManualRunStatus:
        try:
            job = self._job_provider()
        except Exception:
            logger.exception("No se pudo leer la configuración para el respaldo manual")
            return ManualRunStatus.SIN_CONFIGURAR
        if job is None:
            return ManualRunStatus.SIN_CONFIGURAR
        with self._condition:
            if self._pending > 0 or self._recovering:
                return ManualRunStatus.OCUPADO
            self._pending += 1
            self._queue.put(_QueuedRun(job=job))
        return ManualRunStatus.ACEPTADO

    def submit_scheduled(self, trigger: ScheduledTrigger) -> None:
        try:
            job = self._job_provider()
        except Exception:
            logger.exception("No se pudo leer la configuración para el respaldo programado")
            return
        if job is None:
            logger.error(
                "El planificador disparó %s pero no hay configuración de respaldo válida",
                trigger.job_id,
            )
            return
        with self._condition:
            self._pending += 1
            self._queue.put(_QueuedRun(job=job, trigger=trigger))

    # ------------------------------------------------------------------
    # Hilo trabajador
    # ------------------------------------------------------------------
    def _worker_loop(self) -> None:
        try:
            self._recover_interrupted_runs()
        finally:
            with self._condition:
                self._recovering = False
                self._condition.notify_all()

        while True:
            item = self._queue.get()
            try:
                if item is None:
                    return
                self._process_queued(item)
            except Exception:
                logger.exception("Error inesperado al procesar un respaldo")
            finally:
                self._queue.task_done()
                if item is not None:
                    with self._condition:
                        self._pending = max(0, self._pending - 1)
                        self._condition.notify_all()

    def _recover_interrupted_runs(self) -> None:
        try:
            recovered = self._history.recover_interrupted(self._clock.now_utc())
        except Exception:
            logger.exception("No se pudieron recuperar ejecuciones interrumpidas")
            return
        for record in recovered:
            logger.warning("Ejecución interrumpida detectada y marcada como fallida: %s", record.run_id)
            self._notify_failure(record.run_id, self._report_from_record(record))

    def _process_queued(self, item: _QueuedRun) -> None:
        cancel_event = threading.Event()
        with self._condition:
            self._cancel_event = cancel_event
        try:
            request = self._build_request(item, cancel_event.is_set)
            result = self._runner.run(request)
        finally:
            with self._condition:
                self._cancel_event = None
                self._condition.notify_all()
        if (
            result.status is RunStatus.FALLO
            and result.error_type != "BackupCancelledError"
        ):
            self._notify_failure(result.run_id, self._report_from_result(result))
        self._emit_result(result)

    def _build_request(
        self,
        item: _QueuedRun,
        cancel_check: Callable[[], bool] | None = None,
    ) -> BackupRequest:
        if item.trigger is None:
            return BackupRequest(
                job=item.job,
                start_reason=StartReason.MANUAL,
                reason_detail="Ejecución manual solicitada por el usuario.",
                scheduled_for=None,
                cancel_check=cancel_check,
            )
        trigger = item.trigger
        scheduled_for = trigger.scheduled_for
        now_utc = to_utc(self._clock.now_utc())
        delay_seconds = (now_utc - to_utc(scheduled_for)).total_seconds()
        if delay_seconds <= ON_TIME_TOLERANCE_SECONDS:
            return BackupRequest(
                job=item.job,
                start_reason=StartReason.PROGRAMADA,
                reason_detail="Ejecución en la hora programada.",
                scheduled_for=scheduled_for,
                cancel_check=cancel_check,
            )
        if trigger.overdue and trigger.missed_reason:
            detail = trigger.missed_reason
        else:
            detail = "El respaldo se retrasó porque había otra ejecución en curso."
        return BackupRequest(
            job=item.job,
            start_reason=StartReason.RECUPERADA_POR_OMISION,
            reason_detail=detail,
            scheduled_for=scheduled_for,
            cancel_check=cancel_check,
        )

    # ------------------------------------------------------------------
    # Notificaciones y suscriptores
    # ------------------------------------------------------------------
    def _report_from_result(self, result: RunResult) -> FailureReport:
        zone = self._clock.local_zone
        return FailureReport(
            job_id=result.job_id,
            run_type=result.run_type.value,
            started_at=zone.to_local(result.started_at),
            finished_at=zone.to_local(result.finished_at),
            scheduled_for=result.scheduled_for,
            reason_detail=result.reason_detail,
            destination_root=result.destination_root,
            sources=result.source_paths,
            error_type=result.error_type or "Error",
            error_message=result.error_message or "Fallo desconocido",
            run_dir=result.run_dir,
            failed_files=result.failed_files,
        )

    def _report_from_record(self, record: RunRecord) -> FailureReport:
        zone = self._clock.local_zone
        return FailureReport(
            job_id=record.job_id,
            run_type=record.run_type.value,
            started_at=zone.to_local(record.started_at),
            finished_at=(
                zone.to_local(record.finished_at) if record.finished_at is not None else None
            ),
            scheduled_for=record.scheduled_for,
            reason_detail=record.reason_detail,
            destination_root=record.destination_root,
            sources=record.source_paths,
            error_type=record.error_type or "EjecucionInterrumpida",
            error_message=record.error_message or "La ejecución se interrumpió.",
            run_dir=record.run_dir,
            failed_files=record.failed_files,
        )

    def _notify_failure(self, run_id: str, report: FailureReport) -> None:
        try:
            config = self._email_config_provider()
        except Exception as exc:
            logger.exception("No se pudo preparar la configuración SMTP del aviso de fallo")
            message = f"No se pudo preparar la configuración SMTP: {type(exc).__name__}: {exc}"
            self._safe_record_notification(run_id, NotificationStatus.FALLIDO, message[:500])
            return
        if config is None:
            self._safe_record_notification(
                run_id, NotificationStatus.OMITIDO, "No hay configuración SMTP disponible."
            )
            return
        try:
            self._notifier.send_failure(config, report)
        except Exception as exc:
            message = (str(exc).strip() or type(exc).__name__)[:500]
            logger.error("No se pudo enviar el correo de fallo de %s: %s", run_id, message)
            self._safe_record_notification(run_id, NotificationStatus.FALLIDO, message)
        else:
            self._safe_record_notification(run_id, NotificationStatus.ENVIADO, None)

    def _safe_record_notification(
        self,
        run_id: str,
        status: NotificationStatus,
        error: str | None,
    ) -> None:
        try:
            self._history.record_notification(run_id, status, error)
        except Exception:
            logger.exception("No se pudo registrar el resultado de la notificación de %s", run_id)

    def _emit_result(self, result: RunResult) -> None:
        with self._listeners_lock:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(result)
            except Exception:
                logger.exception("Error en un suscriptor de resultado de respaldo")
