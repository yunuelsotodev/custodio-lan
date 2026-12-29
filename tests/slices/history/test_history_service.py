"""Pruebas del historial append-only."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests.support import FakeClock
from custodio_lan.slices.history.api import (
    FileFailure,
    HistoryError,
    HistoryService,
    JsonlHistoryStore,
    NotificationStatus,
    RunFinished,
    RunStarted,
    RunStatus,
    RunType,
    StartReason,
)


class HistoryServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.path = Path(self._temp.name) / "history" / "events.jsonl"
        self.clock = FakeClock(datetime(2026, 12, 29, 20, 0, tzinfo=timezone.utc))
        self.history = HistoryService(JsonlHistoryStore(self.path), self.clock)
        self.t0 = datetime(2026, 12, 29, 19, 0, tzinfo=timezone.utc)

    def _started(
        self,
        run_id: str = "run-1",
        run_type: RunType = RunType.COMPLETO,
        started_at: datetime | None = None,
        start_reason: StartReason = StartReason.PROGRAMADA,
        job_id: str = "respaldo-semanal",
    ) -> RunStarted:
        return RunStarted(
            run_id=run_id,
            job_id=job_id,
            run_type=run_type,
            started_at=started_at or self.t0,
            start_reason=start_reason,
            reason_detail="detalle de prueba",
            scheduled_for=None,
            destination_root="\\\\NAS\\Respaldos",
            source_paths=("C:\\Datos",),
        )

    def _finished(
        self,
        run_id: str = "run-1",
        status: RunStatus = RunStatus.EXITO,
        finished_at: datetime | None = None,
        manifest_path: str | None = "\\\\NAS\\Respaldos\\run\\manifest.json",
    ) -> RunFinished:
        return RunFinished(
            run_id=run_id,
            finished_at=finished_at or (self.t0 + timedelta(minutes=1)),
            status=status,
            duration_seconds=60.0,
            files_copied=2,
            files_unchanged=3,
            bytes_copied=2048,
            run_dir="\\\\NAS\\Respaldos\\run",
            manifest_path=manifest_path if status is RunStatus.EXITO else None,
            error_type=None if status is RunStatus.EXITO else "BackupCopyError",
            error_message=None if status is RunStatus.EXITO else "fallo simulado",
        )

    def test_success_and_failure_are_reconstructed(self) -> None:
        self.history.record_started(self._started("run-full"))
        self.history.record_finished(self._finished("run-full"))
        later = self.t0 + timedelta(days=7)
        self.history.record_started(
            self._started("run-diff", RunType.DIFERENCIAL, started_at=later, start_reason=StartReason.MANUAL)
        )
        self.history.record_finished(
            self._finished("run-diff", RunStatus.FALLO, finished_at=later + timedelta(minutes=3))
        )
        self.history.record_notification("run-diff", NotificationStatus.ENVIADO, None)

        runs = self.history.list_runs()
        self.assertEqual([run.run_id for run in runs], ["run-diff", "run-full"])
        diff = runs[0]
        self.assertEqual(diff.run_type, RunType.DIFERENCIAL)
        self.assertEqual(diff.status, RunStatus.FALLO)
        self.assertEqual(diff.start_reason, StartReason.MANUAL)
        self.assertEqual(diff.error_type, "BackupCopyError")
        self.assertEqual(diff.error_message, "fallo simulado")
        self.assertEqual(diff.notification_status, NotificationStatus.ENVIADO)
        self.assertEqual(runs[1].status, RunStatus.EXITO)
        self.assertEqual(runs[1].files_copied, 2)
        self.assertEqual(runs[1].manifest_path, "\\\\NAS\\Respaldos\\run\\manifest.json")

    def test_failed_files_are_persisted_and_reconstructed(self) -> None:
        failures = (
            FileFailure(
                source_path="C:\\Datos\\secreto.xlsx",
                relative_path="secreto.xlsx",
                error_type="BackupCopyError",
                error_message="No se pudo acceder al archivo: [Errno 13] Permiso denegado",
            ),
            FileFailure(
                source_path="C:\\Datos\\bloqueado.txt",
                relative_path="bloqueado.txt",
                error_type="BackupCopyError",
                error_message="Error al copiar: [Errno 22] Invalid argument",
            ),
        )
        self.history.record_started(self._started("run-fail"))
        self.history.record_finished(
            RunFinished(
                run_id="run-fail",
                finished_at=self.t0 + timedelta(minutes=2),
                status=RunStatus.FALLO,
                duration_seconds=120.0,
                files_copied=5,
                files_unchanged=0,
                bytes_copied=1024,
                run_dir="\\\\NAS\\Respaldos\\run-fail",
                manifest_path=None,
                error_type="BackupCopyError",
                error_message="No se pudieron copiar 2 archivo(s)",
                files_failed=2,
                failed_files=failures,
            )
        )
        reloaded = HistoryService(JsonlHistoryStore(self.path), self.clock)
        record = reloaded.list_runs()[0]
        self.assertEqual(record.status, RunStatus.FALLO)
        self.assertEqual(record.files_copied, 5)
        self.assertEqual(record.files_failed, 2)
        self.assertEqual(record.failed_files, failures)

    def test_success_with_failed_files_is_rejected(self) -> None:
        self.history.record_started(self._started())
        failure = FileFailure(
            source_path="C:\\Datos\\a.txt",
            relative_path="a.txt",
            error_type="BackupCopyError",
            error_message="Acceso denegado",
        )
        with self.assertRaises(HistoryError):
            self.history.record_finished(
                RunFinished(
                    run_id="run-1",
                    finished_at=self.t0 + timedelta(minutes=1),
                    status=RunStatus.EXITO,
                    duration_seconds=60.0,
                    files_copied=1,
                    files_unchanged=0,
                    bytes_copied=10,
                    run_dir="\\\\NAS\\Respaldos\\run",
                    manifest_path="\\\\NAS\\Respaldos\\run\\manifest.json",
                    files_failed=1,
                    failed_files=(failure,),
                )
            )

    def test_history_is_append_only(self) -> None:
        self.history.record_started(self._started())
        content_after_start = self.path.read_text(encoding="utf-8")
        self.history.record_finished(self._finished())
        content_after_finish = self.path.read_text(encoding="utf-8")
        self.assertTrue(content_after_finish.startswith(content_after_start))
        self.history.record_notification("run-1", NotificationStatus.FALLIDO, "smtp caido")
        self.assertTrue(self.path.read_text(encoding="utf-8").startswith(content_after_finish))
        self.assertEqual(len(self.path.read_text(encoding="utf-8").splitlines()), 3)

    def test_latest_baseline_is_successful_full_only(self) -> None:
        self.assertIsNone(self.history.latest_baseline("respaldo-semanal"))
        self.history.record_started(self._started("run-fail-full"))
        self.history.record_finished(self._finished("run-fail-full", RunStatus.FALLO, manifest_path=None))
        self.assertIsNone(self.history.latest_baseline("respaldo-semanal"))
        self.history.record_started(self._started("run-good-full"))
        self.history.record_finished(self._finished("run-good-full"))
        baseline = self.history.latest_baseline("respaldo-semanal")
        self.assertIsNotNone(baseline)
        assert baseline is not None
        self.assertEqual(baseline.run_id, "run-good-full")
        self.assertEqual(baseline.manifest_path, "\\\\NAS\\Respaldos\\run\\manifest.json")
        self.assertIsNone(self.history.latest_baseline("otro-trabajo"))

    def test_recover_interrupted_marks_failed_once(self) -> None:
        self.history.record_started(self._started("run-crashed"))
        self.history.record_started(self._started("run-ok", started_at=self.t0 + timedelta(hours=1)))
        self.history.record_finished(
            self._finished("run-ok", finished_at=self.t0 + timedelta(hours=1, minutes=1))
        )
        now = datetime(2026, 12, 30, 8, 0, tzinfo=timezone.utc)
        recovered = self.history.recover_interrupted(now)
        self.assertEqual([record.run_id for record in recovered], ["run-crashed"])
        record = recovered[0]
        self.assertEqual(record.status, RunStatus.FALLO)
        self.assertTrue(record.recovered)
        self.assertEqual(record.error_type, "EjecucionInterrumpida")
        self.assertEqual(record.finished_at, now)
        self.assertEqual(self.history.recover_interrupted(now), [])
        baseline = self.history.latest_baseline("respaldo-semanal")
        self.assertIsNotNone(baseline)
        assert baseline is not None
        self.assertEqual(baseline.run_id, "run-ok")

    def test_malformed_trailing_line_is_ignored(self) -> None:
        self.history.record_started(self._started())
        self.history.record_finished(self._finished())
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write('{"event": "run_started", "roto": ')
        runs = self.history.list_runs()
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].status, RunStatus.EXITO)

    def test_unknown_event_and_missing_run_are_ignored(self) -> None:
        self.history.record_started(self._started())
        self.history.record_finished(self._finished())
        self.history.record_notification("run-inexistente", NotificationStatus.ENVIADO, None)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write('{"event":"evento_futuro","dato":1}\n')
        runs = self.history.list_runs()
        self.assertEqual(len(runs), 1)
        self.assertIsNone(runs[0].notification_status)


if __name__ == "__main__":
    unittest.main()
