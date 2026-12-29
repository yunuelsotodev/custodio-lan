"""Planificador semanal en segundo plano, dirigido por eventos."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from gestor_backups.shared.clock import Clock
from gestor_backups.shared.time_utils import to_utc
from gestor_backups.slices.scheduling.calendar import (
    MISSED_APP_NOT_RUNNING_REASON,
    MISSED_DELAYED_REASON,
    ON_TIME_TOLERANCE_SECONDS,
    latest_due_occurrence,
    next_occurrence,
)
from gestor_backups.slices.scheduling.models import (
    ScheduledTrigger,
    SchedulerJob,
)
from gestor_backups.slices.scheduling.state_store import ScheduleStateStore

logger = logging.getLogger(__name__)

ScheduleProvider = Callable[[], SchedulerJob | None]
DueCallback = Callable[[ScheduledTrigger], None]


class SchedulerService:
    """Hilo que espera hasta la próxima ocurrencia semanal y avisa al coordinador.

    En reposo no hay sondeo: el hilo duerme en un `threading.Event` con timeout
    hasta la próxima ejecución o hasta que la configuración cambie.
    """

    def __init__(
        self,
        schedule_provider: ScheduleProvider,
        state_store: ScheduleStateStore,
        clock: Clock,
        on_due: DueCallback,
    ) -> None:
        self._schedule_provider = schedule_provider
        self._state_store = state_store
        self._clock = clock
        self._on_due = on_due
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="planificador", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

    def notify(self) -> None:
        """Despierta al planificador para releer la configuración."""
        self._wake.set()

    def _wait(self, timeout: float | None) -> None:
        self._wake.wait(timeout=timeout)
        self._wake.clear()

    def _run(self) -> None:
        zone = self._clock.local_zone
        first_iteration = True
        while not self._stop.is_set():
            try:
                job = self._schedule_provider()
                if job is None:
                    self._wait(None)
                    first_iteration = False
                    continue
                now_utc = to_utc(self._clock.now_utc())
                last_handled = self._state_store.last_handled_utc(job.job_id)
                due = latest_due_occurrence(job, now_utc, last_handled, zone)
                if due is not None:
                    due_utc = to_utc(due)
                    delay_seconds = (now_utc - due_utc).total_seconds()
                    overdue = delay_seconds > ON_TIME_TOLERANCE_SECONDS
                    missed_reason: str | None = None
                    if overdue:
                        missed_reason = (
                            MISSED_APP_NOT_RUNNING_REASON
                            if first_iteration
                            else MISSED_DELAYED_REASON
                        )
                    trigger = ScheduledTrigger(
                        job_id=job.job_id,
                        scheduled_for=due,
                        detected_at=now_utc,
                        overdue=overdue,
                        missed_reason=missed_reason,
                    )
                    self._on_due(trigger)
                    self._state_store.record_handled(
                        job.job_id,
                        due,
                        "recuperada_por_omision" if overdue else "programada",
                        now_utc,
                    )
                    first_iteration = False
                    continue
                next_local = next_occurrence(job.weekly_schedule(), now_utc, zone)
                wait_seconds = max(0.05, (to_utc(next_local) - now_utc).total_seconds())
                self._wait(wait_seconds)
            except Exception:
                logger.exception("Error en el planificador; se reintentará en 30 segundos")
                self._wait(30.0)
            first_iteration = False
