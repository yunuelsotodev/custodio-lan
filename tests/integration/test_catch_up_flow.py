"""Integración: planificador -> coordinador -> respaldo con recuperación por omisión."""

from __future__ import annotations

import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests.support import FakeClock, RecordingNotifier, UTC_ZONE
from gestor_backups.slices.backups.api import (
    BackupCoordinator,
    BackupJobSpec,
    BackupRunner,
    ExclusiveFileCopier,
    SourceSpec,
)
from gestor_backups.slices.history.api import (
    HistoryService,
    JsonlHistoryStore,
    RunStatus,
    RunType,
    StartReason,
)
from gestor_backups.slices.scheduling.api import (
    MISSED_APP_NOT_RUNNING_REASON,
    SchedulerJob,
    SchedulerService,
    ScheduleStateStore,
)


class CatchUpFlowTests(unittest.TestCase):
    def test_missed_weekly_run_is_recovered_with_reason_in_history(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "Datos"
            source.mkdir()
            (source / "a.txt").write_text("hola", encoding="utf-8")
            destination = root / "NAS" / "Respaldos"

            # Miércoles 2027-01-06 10:00 UTC; la ocurrencia del lunes 4 a las 20:00 se perdió.
            clock = FakeClock(datetime(2027, 1, 6, 10, 0, tzinfo=timezone.utc), UTC_ZONE)
            history = HistoryService(
                JsonlHistoryStore(root / "app" / "history" / "events.jsonl"), clock
            )
            notifier = RecordingNotifier()
            job = BackupJobSpec(
                "respaldo-semanal",
                (SourceSpec("src-docs", source),),
                destination,
            )
            coordinator = BackupCoordinator(
                runner=BackupRunner(history, clock, ExclusiveFileCopier()),
                history=history,
                notifier=notifier,
                job_provider=lambda: job,
                email_config_provider=lambda: None,
                clock=clock,
            )
            finished = threading.Event()
            coordinator.add_listener(lambda _result: finished.set())

            scheduler_job = SchedulerJob(
                job_id="respaldo-semanal",
                weekday=0,  # lunes
                at_time=datetime(2027, 1, 4, 20, 0).time(),
                activated_at=datetime(2027, 1, 1, 0, 0, tzinfo=timezone.utc),
            )
            state_store = ScheduleStateStore(root / "app" / "scheduling" / "state.jsonl")
            scheduler = SchedulerService(
                schedule_provider=lambda: scheduler_job,
                state_store=state_store,
                clock=clock,
                on_due=coordinator.submit_scheduled,
            )
            coordinator.start()
            try:
                self.assertTrue(coordinator.wait_until_idle(timeout=2.0))
                scheduler.start()
                self.assertTrue(finished.wait(timeout=5.0), "El respaldo recuperado no se ejecutó")
                self.assertTrue(coordinator.wait_until_idle(timeout=5.0))
            finally:
                scheduler.stop()
                coordinator.shutdown(timeout=5.0)

            runs = history.list_runs()
            self.assertEqual(len(runs), 1)
            record = runs[0]
            self.assertEqual(record.status, RunStatus.EXITO)
            self.assertEqual(record.run_type, RunType.COMPLETO)
            self.assertEqual(record.start_reason, StartReason.RECUPERADA_POR_OMISION)
            self.assertEqual(record.reason_detail, MISSED_APP_NOT_RUNNING_REASON)
            expected_schedule = datetime(2027, 1, 4, 20, 0, tzinfo=timezone.utc)
            self.assertEqual(record.scheduled_for, expected_schedule)
            self.assertEqual(record.started_at, clock.now_utc())
            self.assertEqual(
                state_store.last_handled_utc("respaldo-semanal"), expected_schedule
            )
            self.assertEqual(state_store.last_handled("respaldo-semanal").trigger_reason, "recuperada_por_omision")
            self.assertEqual(notifier.sent, [])
            self.assertIsNotNone(history.latest_baseline("respaldo-semanal"))
            # Solo una recuperación: no debe dispararse de nuevo la misma ocurrencia.
            time.sleep(0.1)
            self.assertEqual(len(history.list_runs()), 1)


if __name__ == "__main__":
    unittest.main()
