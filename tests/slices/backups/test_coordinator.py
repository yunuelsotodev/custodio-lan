"""Pruebas del coordinador: cola única, avisos de fallo y recuperación."""

from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests.support import (
    FakeClock,
    FailingCopier,
    RecordingNotifier,
    UTC_ZONE,
)
from custodio_lan.slices.backups.api import (
    BackupCancelledError,
    BackupCoordinator,
    BackupCopyError,
    BackupJobSpec,
    BackupRunner,
    CopyOutcome,
    ExclusiveFileCopier,
    ManualRunStatus,
    SourceSpec,
)
from custodio_lan.slices.history.api import (
    HistoryService,
    JsonlHistoryStore,
    NotificationStatus,
    RunStarted,
    RunStatus,
    RunType,
    StartReason,
)
from custodio_lan.slices.notifications.api import EmailSendError, SmtpConfig
from custodio_lan.slices.scheduling.api import ScheduledTrigger

BASE_MTIME = 1_700_000_000_000_000_000


class BlockingCopier:
    """Retiene la primera copia hasta que el test la libera."""

    def __init__(self) -> None:
        self._delegate = ExclusiveFileCopier()
        self.started = threading.Event()
        self.release = threading.Event()

    def copy_verified(
        self,
        source_path: Path,
        staging_path: Path,
        final_path: Path,
        *,
        cancel_check: object = None,
    ) -> CopyOutcome:
        self.started.set()
        if not self.release.wait(timeout=5.0):
            raise BackupCopyError("Tiempo de espera agotado en el copiador de prueba")
        return self._delegate.copy_verified(
            source_path, staging_path, final_path, cancel_check=cancel_check  # type: ignore[arg-type]
        )


class CancellableWaitCopier:
    """Espera hasta que el coordinador envíe la señal de cancelación."""

    def __init__(self) -> None:
        self.started = threading.Event()
        self._delegate = ExclusiveFileCopier()

    def copy_verified(
        self,
        source_path: Path,
        staging_path: Path,
        final_path: Path,
        *,
        cancel_check: object = None,
    ) -> CopyOutcome:
        self.started.set()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if callable(cancel_check) and cancel_check():
                raise BackupCancelledError("Respaldo detenido por el usuario.")
            time.sleep(0.005)
        raise BackupCopyError("Tiempo de espera agotado en el copiador cancelable")


class CoordinatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.source = self.root / "Documentos"
        self.source.mkdir()
        self.destination = self.root / "NAS" / "Respaldos"
        self.clock = FakeClock(datetime(2027, 1, 4, 19, 0, tzinfo=timezone.utc), UTC_ZONE)
        self.history = HistoryService(
            JsonlHistoryStore(self.root / "app" / "history" / "events.jsonl"),
            self.clock,
        )
        self.job = BackupJobSpec(
            job_id="respaldo-semanal",
            sources=(SourceSpec("src-docs", self.source),),
            destination_root=self.destination,
        )
        self.notifier = RecordingNotifier()
        self.smtp_config: SmtpConfig | None = SmtpConfig(
            host="smtp.ejemplo.com",
            port=587,
            security="starttls",
            username="usuario",
            password="SECRETO-SMTP-999",
            from_address="avisos@ejemplo.com",
            to_address="destino@ejemplo.com",
            timeout_seconds=5,
        )
        self.job_provider = lambda: self.job
        self.email_provider = lambda: self.smtp_config
        self._write(self.source / "a.txt", "contenido A", BASE_MTIME + 10_000_000)
        self._write(self.source / "b.txt", "contenido B", BASE_MTIME + 20_000_000)

    def _write(self, path: Path, content: str, mtime_ns: int) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        os.utime(path, ns=(mtime_ns, mtime_ns))

    def _start(self, copier: object | None = None) -> BackupCoordinator:
        coordinator = BackupCoordinator(
            runner=BackupRunner(self.history, self.clock, copier or ExclusiveFileCopier()),  # type: ignore[arg-type]
            history=self.history,
            notifier=self.notifier,
            job_provider=self.job_provider,
            email_config_provider=self.email_provider,
            clock=self.clock,
        )
        coordinator.start()
        self.addCleanup(coordinator.shutdown, 5.0)
        self.assertTrue(coordinator.wait_until_idle(timeout=2.0))
        return coordinator

    def _history_raw(self) -> str:
        return (self.root / "app" / "history" / "events.jsonl").read_text(encoding="utf-8")

    # ------------------------------------------------------------------
    # Manuales
    # ------------------------------------------------------------------
    def test_manual_success_does_not_send_email(self) -> None:
        coordinator = self._start()
        results = []
        coordinator.add_listener(results.append)
        self.assertEqual(coordinator.submit_manual(), ManualRunStatus.ACEPTADO)
        self.assertTrue(coordinator.wait_until_idle(timeout=5.0))
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0].succeeded)
        self.assertEqual(results[0].run_type, RunType.COMPLETO)
        self.assertEqual(self.notifier.sent, [])
        runs = self.history.list_runs()
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].start_reason, StartReason.MANUAL)
        self.assertEqual(runs[0].reason_detail, "Ejecución manual solicitada por el usuario.")
        self.assertIsNone(runs[0].scheduled_for)
        self.assertIsNone(runs[0].notification_status)

    def test_cancel_current_stops_running_backup_without_email(self) -> None:
        copier = CancellableWaitCopier()
        coordinator = self._start(copier)
        results = []
        coordinator.add_listener(results.append)
        self.assertFalse(coordinator.cancel_current())
        self.assertEqual(coordinator.submit_manual(), ManualRunStatus.ACEPTADO)
        self.assertTrue(copier.started.wait(timeout=3.0))
        self.assertTrue(coordinator.is_running)
        self.assertTrue(coordinator.cancel_current())
        self.assertTrue(coordinator.wait_until_idle(timeout=5.0))
        self.assertFalse(coordinator.is_running)
        self.assertFalse(coordinator.cancel_current())

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].status, RunStatus.FALLO)
        self.assertEqual(results[0].error_type, "BackupCancelledError")
        # Una cancelación manual no envía correo de fallo.
        self.assertEqual(self.notifier.sent, [])
        record = self.history.list_runs()[0]
        self.assertEqual(record.status, RunStatus.FALLO)
        self.assertEqual(record.error_type, "BackupCancelledError")
        self.assertIn("detenido por el usuario", record.error_message or "")
        self.assertIsNone(record.notification_status)
        assert record.run_dir is not None
        self.assertTrue((Path(record.run_dir) / "FALLO.txt").is_file())
        self.assertFalse((Path(record.run_dir) / "manifest.json").exists())
        self.assertIsNone(self.history.latest_baseline("respaldo-semanal"))

    def test_manual_failure_sends_email_and_records_notification(self) -> None:
        coordinator = self._start(FailingCopier("b.txt"))
        self.assertEqual(coordinator.submit_manual(), ManualRunStatus.ACEPTADO)
        self.assertTrue(coordinator.wait_until_idle(timeout=5.0))
        self.assertEqual(len(self.notifier.sent), 1)
        config, report = self.notifier.sent[0]
        self.assertEqual(config, self.smtp_config)
        self.assertEqual(report.job_id, "respaldo-semanal")
        self.assertEqual(report.run_type, "completo")
        self.assertEqual(report.error_type, "BackupCopyError")
        self.assertIn("Fallo simulado", report.error_message)
        self.assertEqual([item.relative_path for item in report.failed_files], ["b.txt"])
        self.assertEqual(report.sources, (str(self.source),))
        self.assertEqual(report.destination_root, str(self.destination))
        self.assertIn("Ejecución manual", report.reason_detail)
        self.assertIsNotNone(report.run_dir)
        runs = self.history.list_runs()
        self.assertEqual(runs[0].status, RunStatus.FALLO)
        self.assertEqual(runs[0].notification_status, NotificationStatus.ENVIADO)
        self.assertIsNone(runs[0].notification_error)
        self.assertNotIn("SECRETO-SMTP-999", self._history_raw())

    def test_email_failure_is_recorded_without_altering_backup_failure(self) -> None:
        self.notifier.fail_with = EmailSendError("SMTP caído")
        coordinator = self._start(FailingCopier("b.txt"))
        coordinator.submit_manual()
        self.assertTrue(coordinator.wait_until_idle(timeout=5.0))
        record = self.history.list_runs()[0]
        self.assertEqual(record.status, RunStatus.FALLO)
        self.assertEqual(record.error_type, "BackupCopyError")
        self.assertEqual(record.notification_status, NotificationStatus.FALLIDO)
        self.assertIn("SMTP caído", record.notification_error or "")
        self.assertNotIn("SECRETO-SMTP-999", self._history_raw())

    def test_missing_email_config_marks_notification_skipped(self) -> None:
        self.smtp_config = None
        coordinator = self._start(FailingCopier("b.txt"))
        coordinator.submit_manual()
        self.assertTrue(coordinator.wait_until_idle(timeout=5.0))
        record = self.history.list_runs()[0]
        self.assertEqual(record.status, RunStatus.FALLO)
        self.assertEqual(record.notification_status, NotificationStatus.OMITIDO)
        self.assertIn("SMTP", record.notification_error or "")
        self.assertEqual(self.notifier.sent, [])

    def test_email_config_provider_error_is_recorded(self) -> None:
        def broken_provider() -> SmtpConfig | None:
            raise RuntimeError("DPAPI no disponible")

        self.email_provider = broken_provider
        coordinator = self._start(FailingCopier("b.txt"))
        coordinator.submit_manual()
        self.assertTrue(coordinator.wait_until_idle(timeout=5.0))
        record = self.history.list_runs()[0]
        self.assertEqual(record.status, RunStatus.FALLO)
        self.assertEqual(record.notification_status, NotificationStatus.FALLIDO)
        self.assertIn("DPAPI no disponible", record.notification_error or "")
        self.assertEqual(self.notifier.sent, [])

    def test_only_one_backup_at_a_time(self) -> None:
        copier = BlockingCopier()
        self.addCleanup(copier.release.set)
        coordinator = self._start(copier)
        first = coordinator.submit_manual()
        self.assertEqual(first, ManualRunStatus.ACEPTADO)
        self.assertTrue(copier.started.wait(timeout=2.0))
        self.assertTrue(coordinator.is_busy)
        second = coordinator.submit_manual()
        self.assertEqual(second, ManualRunStatus.OCUPADO)
        copier.release.set()
        self.assertTrue(coordinator.wait_until_idle(timeout=5.0))
        self.assertEqual(len(self.history.list_runs()), 1)
        self.assertEqual(self.notifier.sent, [])

    def test_manual_without_config_is_rejected(self) -> None:
        self.job_provider = lambda: None
        coordinator = self._start()
        self.assertEqual(coordinator.submit_manual(), ManualRunStatus.SIN_CONFIGURAR)
        self.assertEqual(self.history.list_runs(), [])

    # ------------------------------------------------------------------
    # Programadas y recuperadas
    # ------------------------------------------------------------------
    def test_overdue_trigger_records_recovery_reason_and_original_schedule(self) -> None:
        coordinator = self._start()
        scheduled_for = datetime(2027, 1, 4, 20, 0, tzinfo=timezone(timedelta(hours=1)))
        now_utc = datetime(2027, 1, 4, 21, 0, tzinfo=timezone.utc)
        self.clock.set(now_utc)
        trigger = ScheduledTrigger(
            job_id="respaldo-semanal",
            scheduled_for=scheduled_for,
            detected_at=now_utc,
            overdue=True,
            missed_reason="La aplicación no estaba en ejecución a la hora programada.",
        )
        coordinator.submit_scheduled(trigger)
        self.assertTrue(coordinator.wait_until_idle(timeout=5.0))
        record = self.history.list_runs()[0]
        self.assertEqual(record.status, RunStatus.EXITO)
        self.assertEqual(record.start_reason, StartReason.RECUPERADA_POR_OMISION)
        self.assertEqual(record.reason_detail, "La aplicación no estaba en ejecución a la hora programada.")
        self.assertEqual(record.scheduled_for, scheduled_for)
        self.assertEqual(self.notifier.sent, [])

    def test_on_time_trigger_records_scheduled_reason(self) -> None:
        coordinator = self._start()
        scheduled_for = self.clock.now_local()
        trigger = ScheduledTrigger(
            job_id="respaldo-semanal",
            scheduled_for=scheduled_for,
            detected_at=self.clock.now_utc(),
            overdue=False,
            missed_reason=None,
        )
        coordinator.submit_scheduled(trigger)
        self.assertTrue(coordinator.wait_until_idle(timeout=5.0))
        record = self.history.list_runs()[0]
        self.assertEqual(record.status, RunStatus.EXITO)
        self.assertEqual(record.start_reason, StartReason.PROGRAMADA)
        self.assertEqual(record.reason_detail, "Ejecución en la hora programada.")
        self.assertEqual(record.scheduled_for, scheduled_for)

    def test_scheduled_run_delayed_by_manual_gets_queue_reason(self) -> None:
        copier = BlockingCopier()
        self.addCleanup(copier.release.set)
        coordinator = self._start(copier)
        coordinator.submit_manual()
        self.assertTrue(copier.started.wait(timeout=2.0))
        scheduled_for = self.clock.now_local()
        trigger = ScheduledTrigger(
            job_id="respaldo-semanal",
            scheduled_for=scheduled_for,
            detected_at=self.clock.now_utc(),
            overdue=False,
            missed_reason=None,
        )
        coordinator.submit_scheduled(trigger)
        self.clock.advance(120)
        copier.release.set()
        self.assertTrue(coordinator.wait_until_idle(timeout=5.0))
        runs = self.history.list_runs()
        self.assertEqual(len(runs), 2)
        scheduled_record = next(run for run in runs if run.start_reason is not StartReason.MANUAL)
        self.assertEqual(scheduled_record.start_reason, StartReason.RECUPERADA_POR_OMISION)
        self.assertEqual(
            scheduled_record.reason_detail,
            "El respaldo se retrasó porque había otra ejecución en curso.",
        )
        self.assertEqual(scheduled_record.scheduled_for, scheduled_for)

    # ------------------------------------------------------------------
    # Recuperación de ejecuciones interrumpidas
    # ------------------------------------------------------------------
    def test_interrupted_run_is_marked_failed_and_emailed_on_start(self) -> None:
        self.history.record_started(
            RunStarted(
                run_id="run-interrumpido",
                job_id="respaldo-semanal",
                run_type=RunType.COMPLETO,
                started_at=self.clock.now_utc() - timedelta(hours=1),
                start_reason=StartReason.PROGRAMADA,
                reason_detail="Ejecución en la hora programada.",
                scheduled_for=None,
                destination_root=str(self.destination),
                source_paths=(str(self.source),),
            )
        )
        self.clock.advance(3600)
        coordinator = self._start()
        self.assertEqual(len(self.notifier.sent), 1)
        _, report = self.notifier.sent[0]
        self.assertEqual(report.error_type, "EjecucionInterrumpida")
        self.assertEqual(report.job_id, "respaldo-semanal")
        record = self.history.list_runs()[0]
        self.assertEqual(record.run_id, "run-interrumpido")
        self.assertEqual(record.status, RunStatus.FALLO)
        self.assertTrue(record.recovered)
        self.assertEqual(record.notification_status, NotificationStatus.ENVIADO)
        # No se duplica la recuperación ni el correo.
        coordinator.submit_manual()
        self.assertTrue(coordinator.wait_until_idle(timeout=5.0))
        self.assertEqual(len(self.notifier.sent), 1)
        self.assertEqual(len(self.history.list_runs()), 2)

    # ------------------------------------------------------------------
    # Apagado
    # ------------------------------------------------------------------
    def test_shutdown_finishes_worker(self) -> None:
        coordinator = self._start()
        coordinator.shutdown(timeout=5.0)
        self.assertFalse(coordinator.is_busy)


if __name__ == "__main__":
    unittest.main()
