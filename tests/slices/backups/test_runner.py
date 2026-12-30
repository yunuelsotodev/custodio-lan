"""Pruebas de ejecución de respaldos completos iniciales y diferenciales clásicos."""

from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests.support import FailingCopier, FakeClock, UTC_ZONE
from custodio_lan.slices.backups.api import (
    BackupCopyError,
    BackupJobSpec,
    BackupRequest,
    BackupRunner,
    ExclusiveFileCopier,
    NasCredentials,
    NetworkAccessError,
    SourceSpec,
    load_manifest,
)
from custodio_lan.slices.history.api import (
    HistoryService,
    JsonlHistoryStore,
    RunStatus,
    RunType,
    StartReason,
)

BASE_MTIME = 1_700_000_000_000_000_000


class BackupRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.source_docs = self.root / "Documentos"
        self.source_photos = self.root / "Fotos"
        self.source_docs.mkdir()
        self.source_photos.mkdir()
        self.destination = self.root / "NAS" / "Respaldos"
        self.clock = FakeClock(datetime(2027, 1, 4, 19, 0, tzinfo=timezone.utc), UTC_ZONE)
        self.history = HistoryService(
            JsonlHistoryStore(self.root / "app" / "history" / "events.jsonl"),
            self.clock,
        )
        self.job = BackupJobSpec(
            job_id="respaldo-semanal",
            sources=(
                SourceSpec("src-docs", self.source_docs),
                SourceSpec("src-fotos", self.source_photos),
            ),
            destination_root=self.destination,
        )
        self._write(self.source_docs / "a.txt", "contenido A v1", BASE_MTIME + 10_000_000)
        self._write(self.source_docs / "sub" / "b.txt", "contenido B v1", BASE_MTIME + 20_000_000)
        self._write(self.source_photos / "c.txt", "foto C v1", BASE_MTIME + 30_000_000)

    def _write(self, path: Path, content: str, mtime_ns: int) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        os.utime(path, ns=(mtime_ns, mtime_ns))

    def _runner(
        self, copier: object | None = None, copy_workers: int = 1
    ) -> BackupRunner:
        return BackupRunner(
            self.history,
            self.clock,
            copier or ExclusiveFileCopier(),  # type: ignore[arg-type]
            copy_workers=copy_workers,
        )

    def _run(self, runner: BackupRunner, **request_overrides: object):
        request = BackupRequest(
            job=self.job,
            start_reason=StartReason.MANUAL,
            reason_detail="Ejecución manual solicitada por el usuario.",
            scheduled_for=None,
        )
        if request_overrides:
            from dataclasses import replace

            request = replace(request, **request_overrides)
        return runner.run(request)

    # ------------------------------------------------------------------
    # Completo inicial
    # ------------------------------------------------------------------
    def test_initial_full_copies_everything_and_creates_baseline_manifest(self) -> None:
        self.destination.mkdir(parents=True)
        sentinel = self.destination / "centinela.txt"
        sentinel.write_text("no tocar", encoding="utf-8")

        result = self._run(self._runner())

        self.assertTrue(result.succeeded)
        self.assertEqual(result.run_type, RunType.COMPLETO)
        self.assertEqual(result.files_copied, 3)
        self.assertEqual(result.files_unchanged, 0)
        expected_bytes = len("contenido A v1") + len("contenido B v1") + len("foto C v1")
        self.assertEqual(result.bytes_copied, expected_bytes)
        assert result.run_dir is not None and result.manifest_path is not None
        run_dir = Path(result.run_dir)
        self.assertEqual(run_dir.name, "20270104_190000_completo")
        self.assertEqual(run_dir.parent, self.destination)
        manifest_path = Path(result.manifest_path)
        self.assertEqual(manifest_path, run_dir / "manifest.json")
        self.assertTrue(manifest_path.is_file())
        self.assertFalse(any(run_dir.rglob("*.partial")))

        manifest = load_manifest(manifest_path)
        self.assertEqual(manifest.run_type, RunType.COMPLETO)
        self.assertEqual(manifest.job_id, "respaldo-semanal")
        self.assertEqual(manifest.status, "completado")
        self.assertIsNone(manifest.baseline_run_id)
        self.assertEqual(len(manifest.entries), 3)
        entries = {entry.relative_path: entry for entry in manifest.entries}
        self.assertEqual(
            set(entries),
            {"a.txt", "sub/b.txt", "c.txt"},
        )
        entry_a = entries["a.txt"]
        self.assertEqual(entry_a.source_id, "src-docs")
        self.assertEqual(entry_a.origin_path, str(self.source_docs))
        self.assertEqual(entry_a.destination_path, "data/Documentos__src-docs/a.txt")
        self.assertEqual(entry_a.size, len("contenido A v1"))
        self.assertEqual(entry_a.sha256, hashlib.sha256(b"contenido A v1").hexdigest())
        self.assertEqual(
            (run_dir / entry_a.destination_path).read_text(encoding="utf-8"),
            "contenido A v1",
        )
        self.assertEqual(entries["sub/b.txt"].destination_path, "data/Documentos__src-docs/sub/b.txt")
        self.assertEqual(entries["c.txt"].destination_path, "data/Fotos__src-fotos/c.txt")
        self.assertEqual(manifest.summary.new_files, 3)
        self.assertEqual(manifest.summary.copied_files, 3)

        # Origen y centinela intactos.
        self.assertEqual((self.source_docs / "a.txt").read_text(encoding="utf-8"), "contenido A v1")
        self.assertEqual((self.source_docs / "a.txt").stat().st_mtime_ns, BASE_MTIME + 10_000_000)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "no tocar")

        runs = self.history.list_runs()
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].status, RunStatus.EXITO)
        self.assertEqual(runs[0].run_type, RunType.COMPLETO)
        self.assertEqual(runs[0].start_reason, StartReason.MANUAL)
        self.assertEqual(runs[0].files_copied, 3)
        self.assertEqual(runs[0].manifest_path, str(manifest_path))
        baseline = self.history.latest_baseline("respaldo-semanal")
        self.assertIsNotNone(baseline)
        assert baseline is not None
        self.assertEqual(baseline.run_id, result.run_id)

    # ------------------------------------------------------------------
    # Diferencial clásico
    # ------------------------------------------------------------------
    def test_differential_copies_only_changes_since_initial_full(self) -> None:
        full = self._run(self._runner())
        assert full.run_dir is not None
        full_dir = Path(full.run_dir)
        self.assertTrue(full.succeeded)

        self.clock.advance(7 * 24 * 3600)
        self._write(self.source_docs / "a.txt", "contenido A v2", BASE_MTIME + 1_000_000_000)
        self._write(self.source_docs / "nuevo.txt", "archivo nuevo", BASE_MTIME + 1_010_000_000)
        # Simula que el usuario borra un archivo en su equipo: el NAS no debe tocarse.
        (self.source_photos / "c.txt").unlink()

        second = self._run(self._runner())

        self.assertTrue(second.succeeded)
        self.assertEqual(second.run_type, RunType.DIFERENCIAL)
        self.assertEqual(second.files_copied, 2)
        self.assertEqual(second.files_unchanged, 1)  # solo b.txt (c.txt fue borrado en origen)
        assert second.run_dir is not None and second.manifest_path is not None
        diff_dir = Path(second.run_dir)
        self.assertEqual(diff_dir.name, "20270111_190000_diferencial")
        manifest = load_manifest(Path(second.manifest_path))
        self.assertEqual(manifest.run_type, RunType.DIFERENCIAL)
        self.assertEqual(manifest.baseline_run_id, full.run_id)
        self.assertEqual(manifest.baseline_manifest_path, full.manifest_path)
        self.assertEqual(
            {entry.relative_path for entry in manifest.entries},
            {"a.txt", "nuevo.txt"},
        )
        self.assertEqual(manifest.summary.new_files, 1)
        self.assertEqual(manifest.summary.modified_files, 1)
        self.assertEqual(manifest.summary.unchanged_files, 1)
        self.assertEqual((diff_dir / "data/Documentos__src-docs/a.txt").read_text(encoding="utf-8"), "contenido A v2")
        self.assertEqual((diff_dir / "data/Documentos__src-docs/nuevo.txt").read_text(encoding="utf-8"), "archivo nuevo")
        self.assertFalse((diff_dir / "data/Fotos__src-fotos/c.txt").exists())

        # La ejecución anterior es inmutable y el archivo borrado sigue en el NAS.
        self.assertEqual((full_dir / "data/Documentos__src-docs/a.txt").read_text(encoding="utf-8"), "contenido A v1")
        self.assertEqual((full_dir / "data/Fotos__src-fotos/c.txt").read_text(encoding="utf-8"), "foto C v1")

        # La línea base sigue siendo el completo inicial, no el diferencial anterior.
        baseline = self.history.latest_baseline("respaldo-semanal")
        assert baseline is not None
        self.assertEqual(baseline.run_id, full.run_id)
        self.assertEqual(self.history.list_runs()[0].run_type, RunType.DIFERENCIAL)

    def test_differential_uses_initial_full_as_reference_not_previous_differential(self) -> None:
        full = self._run(self._runner())
        self.clock.advance(7 * 24 * 3600)
        self._write(self.source_docs / "a.txt", "contenido A v2", BASE_MTIME + 1_000_000_000)
        self._write(self.source_docs / "nuevo.txt", "archivo nuevo", BASE_MTIME + 1_010_000_000)
        second = self._run(self._runner())
        self.assertTrue(second.succeeded)
        self.assertEqual(second.files_copied, 2)

        self.clock.advance(7 * 24 * 3600)
        self._write(self.source_docs / "a.txt", "contenido A v3", BASE_MTIME + 2_000_000_000)
        third = self._run(self._runner())

        self.assertTrue(third.succeeded)
        self.assertEqual(third.run_type, RunType.DIFERENCIAL)
        # "nuevo.txt" no existe en el completo inicial: sigue siendo nuevo respecto a la línea base.
        self.assertEqual(third.files_copied, 2)
        self.assertEqual(third.files_unchanged, 2)  # b.txt y c.txt siguen sin cambios
        assert third.manifest_path is not None
        manifest = load_manifest(Path(third.manifest_path))
        self.assertEqual(manifest.baseline_run_id, full.run_id)
        self.assertEqual(
            {entry.relative_path for entry in manifest.entries},
            {"a.txt", "nuevo.txt"},
        )

    def test_differential_without_changes_is_success_with_empty_manifest(self) -> None:
        full = self._run(self._runner())
        self.clock.advance(7 * 24 * 3600)
        second = self._run(self._runner())

        self.assertTrue(second.succeeded)
        self.assertEqual(second.run_type, RunType.DIFERENCIAL)
        self.assertEqual(second.files_copied, 0)
        self.assertEqual(second.files_unchanged, 3)
        self.assertEqual(second.bytes_copied, 0)
        assert second.manifest_path is not None and second.run_dir is not None
        manifest = load_manifest(Path(second.manifest_path))
        self.assertEqual(manifest.entries, ())
        self.assertEqual(manifest.baseline_run_id, full.run_id)
        self.assertTrue(Path(second.run_dir).is_dir())
        self.assertEqual(len(self.history.list_runs()), 2)

    def test_differential_reports_reason_and_scheduled_for_in_history(self) -> None:
        self._run(self._runner())
        scheduled = datetime(2027, 1, 11, 20, 0, tzinfo=timezone(timedelta(hours=1)))
        self.clock.set(datetime(2027, 1, 12, 9, 0, tzinfo=timezone.utc))
        result = self._run(
            self._runner(),
            start_reason=StartReason.RECUPERADA_POR_OMISION,
            reason_detail="La aplicación no estaba en ejecución a la hora programada.",
            scheduled_for=scheduled,
        )
        self.assertTrue(result.succeeded)
        record = self.history.list_runs()[0]
        self.assertEqual(record.start_reason, StartReason.RECUPERADA_POR_OMISION)
        self.assertEqual(record.reason_detail, "La aplicación no estaba en ejecución a la hora programada.")
        self.assertEqual(record.scheduled_for, scheduled)

    # ------------------------------------------------------------------
    # Fallos, inmutabilidad y reintentos
    # ------------------------------------------------------------------
    def test_failed_initial_full_does_not_create_baseline_and_next_attempt_is_full(self) -> None:
        self.destination.mkdir(parents=True)
        sentinel = self.destination / "centinela.txt"
        sentinel.write_text("no tocar", encoding="utf-8")

        failed = self._run(self._runner(FailingCopier("b.txt")))
        self.assertFalse(failed.succeeded)
        self.assertEqual(failed.status, RunStatus.FALLO)
        self.assertEqual(failed.run_type, RunType.COMPLETO)
        # a.txt y c.txt se copian; b.txt falla y se salta al siguiente archivo.
        self.assertEqual(failed.files_copied, 2)
        self.assertEqual(failed.files_failed, 1)
        self.assertEqual(failed.failed_files[0].relative_path, "sub/b.txt")
        self.assertEqual(failed.error_type, "BackupCopyError")
        self.assertIn("Fallo simulado", failed.error_message or "")
        self.assertIn("No se pudieron copiar 1 archivo(s)", failed.error_message or "")
        assert failed.run_dir is not None
        failed_dir = Path(failed.run_dir)
        self.assertEqual(failed_dir.name, "20270104_190000_completo")
        self.assertFalse((failed_dir / "manifest.json").exists())
        marker = failed_dir / "FALLO.txt"
        self.assertTrue(marker.is_file())
        marker_text = marker.read_text(encoding="utf-8")
        self.assertIn("RESPALDO FALLIDO", marker_text)
        self.assertIn("BackupCopyError", marker_text)
        self.assertIn("Archivos que no se pudieron copiar (1):", marker_text)
        self.assertIn("b.txt", marker_text)
        self.assertTrue((failed_dir / "data/Documentos__src-docs/a.txt").is_file())
        self.assertTrue((failed_dir / "data/Fotos__src-fotos/c.txt").is_file())
        self.assertFalse((failed_dir / "data/Documentos__src-docs/sub/b.txt").exists())
        partials = list((failed_dir / ".staging").glob("*.partial"))
        self.assertEqual(len(partials), 1)
        self.assertEqual(partials[0].read_text(encoding="utf-8"), "contenido B v1")
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "no tocar")
        self.assertIsNone(self.history.latest_baseline("respaldo-semanal"))
        record = self.history.list_runs()[0]
        self.assertEqual(record.status, RunStatus.FALLO)
        self.assertEqual(record.files_copied, 2)
        self.assertEqual(record.files_failed, 1)
        self.assertEqual(
            record.failed_files[0].source_path,
            str(self.source_docs / "sub" / "b.txt"),
        )
        self.assertEqual(record.failed_files[0].relative_path, "sub/b.txt")

        self.clock.advance(3600)
        retry = self._run(self._runner())
        self.assertTrue(retry.succeeded)
        self.assertEqual(retry.run_type, RunType.COMPLETO)
        self.assertEqual(retry.files_copied, 3)
        assert retry.run_dir is not None
        self.assertEqual(Path(retry.run_dir).name, "20270104_200000_completo")
        # La carpeta fallida y su parcial siguen intactos, sin limpieza.
        self.assertTrue(failed_dir.is_dir())
        self.assertEqual(len(list((failed_dir / ".staging").glob("*.partial"))), 1)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "no tocar")
        self.assertIsNotNone(self.history.latest_baseline("respaldo-semanal"))

    def test_permission_error_skips_file_records_it_and_continues_with_rest(self) -> None:
        attempted: list[str] = []

        class PermissionDeniedCopier:
            def __init__(self) -> None:
                self._delegate = ExclusiveFileCopier()

            def copy_verified(
                self, source_path, staging_path, final_path, *, cancel_check=None
            ):
                attempted.append(source_path.name)
                if source_path.name == "b.txt":
                    raise BackupCopyError(
                        f"No se pudo acceder al archivo de origen {source_path}: "
                        "[Errno 13] Permiso denegado"
                    )
                return self._delegate.copy_verified(
                    source_path, staging_path, final_path, cancel_check=cancel_check
                )

        failed = self._run(self._runner(PermissionDeniedCopier()))

        # Se intentaron todos los archivos aunque b.txt fallara.
        self.assertEqual(attempted, ["a.txt", "b.txt", "c.txt"])
        self.assertFalse(failed.succeeded)
        self.assertEqual(failed.status, RunStatus.FALLO)
        self.assertEqual(failed.files_copied, 2)
        self.assertEqual(failed.files_failed, 1)
        self.assertEqual(len(failed.failed_files), 1)
        failure = failed.failed_files[0]
        self.assertEqual(failure.source_path, str(self.source_docs / "sub" / "b.txt"))
        self.assertEqual(failure.relative_path, "sub/b.txt")
        self.assertEqual(failure.error_type, "BackupCopyError")
        self.assertIn("Permiso denegado", failure.error_message)
        self.assertIn("No se pudieron copiar 1 archivo(s)", failed.error_message or "")
        assert failed.run_dir is not None
        failed_dir = Path(failed.run_dir)
        self.assertFalse((failed_dir / "manifest.json").exists())
        self.assertTrue((failed_dir / "data/Documentos__src-docs/a.txt").is_file())
        self.assertTrue((failed_dir / "data/Fotos__src-fotos/c.txt").is_file())
        self.assertFalse((failed_dir / "data/Documentos__src-docs/sub/b.txt").exists())
        marker_text = (failed_dir / "FALLO.txt").read_text(encoding="utf-8")
        self.assertIn("Archivos que no se pudieron copiar (1):", marker_text)
        self.assertIn("Permiso denegado", marker_text)

        record = self.history.list_runs()[0]
        self.assertEqual(record.status, RunStatus.FALLO)
        self.assertEqual(record.files_copied, 2)
        self.assertEqual(record.files_failed, 1)
        self.assertEqual(record.failed_files, (failure,))
        self.assertIn("Permiso denegado", record.error_message or "")
        self.assertIsNone(self.history.latest_baseline("respaldo-semanal"))

    def test_multiple_copy_errors_continue_until_end_and_are_all_recorded(self) -> None:
        class TwoFailuresCopier:
            def __init__(self) -> None:
                self._delegate = ExclusiveFileCopier()

            def copy_verified(
                self, source_path, staging_path, final_path, *, cancel_check=None
            ):
                if source_path.name in ("a.txt", "c.txt"):
                    raise BackupCopyError(f"Acceso denegado: {source_path.name}")
                return self._delegate.copy_verified(
                    source_path, staging_path, final_path, cancel_check=cancel_check
                )

        failed = self._run(self._runner(TwoFailuresCopier()))
        self.assertEqual(failed.status, RunStatus.FALLO)
        self.assertEqual(failed.files_copied, 1)
        self.assertEqual(failed.files_failed, 2)
        self.assertEqual(
            [item.relative_path for item in failed.failed_files],
            ["a.txt", "c.txt"],
        )
        self.assertIn("No se pudieron copiar 2 archivo(s)", failed.error_message or "")
        record = self.history.list_runs()[0]
        self.assertEqual(record.files_failed, 2)
        self.assertEqual(len(record.failed_files), 2)

    def test_files_are_copied_in_parallel_preserving_manifest_order(self) -> None:
        import threading

        class ConcurrentCopier:
            def __init__(self) -> None:
                self._delegate = ExclusiveFileCopier()
                self._barrier = threading.Barrier(2)
                self._lock = threading.Lock()
                self._calls = 0

            def copy_verified(
                self, source_path, staging_path, final_path, *, cancel_check=None
            ):
                with self._lock:
                    self._calls += 1
                    call_number = self._calls
                if call_number <= 2:
                    # Si la copia fuera secuencial, la barrera expiraría.
                    self._barrier.wait(timeout=3.0)
                return self._delegate.copy_verified(
                    source_path, staging_path, final_path, cancel_check=cancel_check
                )

        result = self._run(self._runner(ConcurrentCopier(), copy_workers=2))
        self.assertTrue(result.succeeded)
        self.assertEqual(result.files_copied, 3)
        assert result.manifest_path is not None
        manifest = load_manifest(Path(result.manifest_path))
        self.assertEqual(
            [entry.relative_path for entry in manifest.entries],
            ["a.txt", "sub/b.txt", "c.txt"],
        )

    def test_network_failure_aborts_fast_instead_of_trying_all_files(self) -> None:
        class FakeWinError53(OSError):
            winerror = 53

        class NetworkFailCopier:
            def __init__(self) -> None:
                self.calls = 0

            def copy_verified(
                self, source_path, staging_path, final_path, *, cancel_check=None
            ):
                self.calls += 1
                cause = FakeWinError53("The network path was not found")
                raise BackupCopyError(
                    f"Error al copiar {source_path}: [WinError 53] "
                    "The network path was not found"
                ) from cause

        copier = NetworkFailCopier()
        result = self._run(self._runner(copier, copy_workers=1))
        self.assertEqual(result.status, RunStatus.FALLO)
        self.assertEqual(result.error_type, "BackupNetworkError")
        self.assertIn("Se perdió la conexión con el destino", result.error_message or "")
        self.assertEqual(copier.calls, 1)
        assert result.run_dir is not None
        self.assertTrue((Path(result.run_dir) / "FALLO.txt").is_file())
        self.assertIsNone(self.history.latest_baseline("respaldo-semanal"))

    def test_errno_network_failure_is_detected_too(self) -> None:
        import errno

        class UnreachableCopier:
            def __init__(self) -> None:
                self.calls = 0

            def copy_verified(
                self, source_path, staging_path, final_path, *, cancel_check=None
            ):
                self.calls += 1
                raise BackupCopyError("Error al copiar") from OSError(
                    errno.ENETUNREACH, "Network is unreachable"
                )

        for index in range(6):
            self._write(
                self.source_docs / f"extra-{index}.txt",
                f"contenido extra {index}",
                BASE_MTIME + 40_000_000 + index,
            )
        copier = UnreachableCopier()
        result = self._run(self._runner(copier, copy_workers=2))
        self.assertEqual(result.status, RunStatus.FALLO)
        self.assertEqual(result.error_type, "BackupNetworkError")
        # Hay 9 archivos; al abortar solo se intentan unos pocos, no todos.
        self.assertLessEqual(copier.calls, 4)

    def test_cancelled_before_start_records_failure_and_keeps_no_manifest(self) -> None:
        request = BackupRequest(
            job=self.job,
            start_reason=StartReason.MANUAL,
            reason_detail="Ejecución manual solicitada por el usuario.",
            scheduled_for=None,
            cancel_check=lambda: True,
        )
        result = self._runner().run(request)
        self.assertEqual(result.status, RunStatus.FALLO)
        self.assertEqual(result.error_type, "BackupCancelledError")
        self.assertIn("detenido por el usuario", result.error_message or "")
        self.assertEqual(result.files_copied, 0)
        self.assertIsNone(result.manifest_path)
        # Se canceló antes de crear la carpeta de la ejecución.
        self.assertIsNone(result.run_dir)
        self.assertIsNone(self.history.latest_baseline("respaldo-semanal"))
        record = self.history.list_runs()[0]
        self.assertEqual(record.status, RunStatus.FALLO)
        self.assertEqual(record.error_type, "BackupCancelledError")

    def test_run_directory_collision_uses_new_suffix_at_same_timestamp(self) -> None:
        first_failed = self._run(self._runner(FailingCopier("b.txt")))
        self.assertFalse(first_failed.succeeded)
        retry = self._run(self._runner())
        self.assertTrue(retry.succeeded)
        assert first_failed.run_dir is not None and retry.run_dir is not None
        self.assertEqual(Path(first_failed.run_dir).name, "20270104_190000_completo")
        self.assertEqual(Path(retry.run_dir).name, "20270104_190000_completo_2")
        self.assertTrue(Path(first_failed.run_dir).is_dir())
        baseline = self.history.latest_baseline("respaldo-semanal")
        assert baseline is not None
        self.assertEqual(baseline.run_id, retry.run_id)
        self.assertEqual(Path(baseline.manifest_path).parent.name, "20270104_190000_completo_2")

    def test_failed_differential_does_not_advance_baseline_and_keeps_partials(self) -> None:
        full = self._run(self._runner())
        assert full.run_id is not None
        self.clock.advance(7 * 24 * 3600)
        self._write(self.source_docs / "a.txt", "contenido A v2", BASE_MTIME + 1_000_000_000)
        self._write(self.source_docs / "nuevo.txt", "archivo nuevo", BASE_MTIME + 1_010_000_000)

        failed = self._run(self._runner(FailingCopier("nuevo.txt")))
        self.assertFalse(failed.succeeded)
        self.assertEqual(failed.run_type, RunType.DIFERENCIAL)
        self.assertEqual(failed.files_copied, 1)
        self.assertEqual(failed.error_type, "BackupCopyError")
        assert failed.run_dir is not None
        failed_dir = Path(failed.run_dir)
        self.assertTrue((failed_dir / "data/Documentos__src-docs/a.txt").is_file())
        partials = list((failed_dir / ".staging").glob("*.partial"))
        self.assertEqual(len(partials), 1)
        self.assertEqual(partials[0].read_text(encoding="utf-8"), "archivo nuevo")

        baseline = self.history.latest_baseline("respaldo-semanal")
        assert baseline is not None
        self.assertEqual(baseline.run_id, full.run_id)

        self.clock.advance(3600)
        retry = self._run(self._runner())
        self.assertTrue(retry.succeeded)
        self.assertEqual(retry.run_type, RunType.DIFERENCIAL)
        # Sigue comparando contra el completo inicial: ambos cambios se vuelven a copiar.
        self.assertEqual(retry.files_copied, 2)
        self.assertEqual(retry.files_unchanged, 2)
        self.assertTrue(failed_dir.is_dir())
        self.assertEqual(len(list((failed_dir / ".staging").glob("*.partial"))), 1)
        baseline_after = self.history.latest_baseline("respaldo-semanal")
        assert baseline_after is not None
        self.assertEqual(baseline_after.run_id, full.run_id)

    def test_nas_authentication_runs_before_copy_and_receives_credentials(self) -> None:
        calls: list[tuple[Path, str, str | None]] = []

        class RecordingAuthenticator:
            def ensure_access(self, destination: Path, credentials: NasCredentials) -> None:
                calls.append((destination, credentials.username, credentials.password))

        job = BackupJobSpec(
            job_id=self.job.job_id,
            sources=self.job.sources,
            destination_root=self.job.destination_root,
            nas_credentials=NasCredentials("usuario-nas", "clave-nas"),
        )
        runner = BackupRunner(
            self.history, self.clock, ExclusiveFileCopier(), network=RecordingAuthenticator()
        )
        result = runner.run(BackupRequest(job=job, start_reason=StartReason.MANUAL, reason_detail="prueba"))
        self.assertTrue(result.succeeded)
        self.assertEqual(calls, [(self.destination, "usuario-nas", "clave-nas")])
        raw_history = (self.root / "app" / "history" / "events.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("clave-nas", raw_history)

    def test_nas_authentication_failure_is_recorded_as_failed_run(self) -> None:
        class FailingAuthenticator:
            def ensure_access(self, destination: Path, credentials: NasCredentials) -> None:
                raise NetworkAccessError("No se pudo autenticar en el NAS: acceso denegado")

        failing_destination = self.root / "NAS" / "OtroDestino"
        job = BackupJobSpec(
            job_id=self.job.job_id,
            sources=self.job.sources,
            destination_root=failing_destination,
            nas_credentials=NasCredentials("usuario-nas", "clave-mala"),
        )
        runner = BackupRunner(
            self.history, self.clock, ExclusiveFileCopier(), network=FailingAuthenticator()
        )
        result = runner.run(BackupRequest(job=job, start_reason=StartReason.MANUAL, reason_detail="prueba"))
        self.assertFalse(result.succeeded)
        self.assertEqual(result.run_type, RunType.COMPLETO)
        self.assertEqual(result.error_type, "NetworkAccessError")
        self.assertIn("acceso denegado", result.error_message or "")
        self.assertIsNone(result.run_dir)
        self.assertFalse(failing_destination.exists())
        record = self.history.list_runs()[0]
        self.assertEqual(record.status, RunStatus.FALLO)
        self.assertEqual(record.error_type, "NetworkAccessError")
        self.assertIsNone(self.history.latest_baseline("respaldo-semanal"))

    # ------------------------------------------------------------------
    # Recuperación cuando desaparece o se corrompe el completo inicial
    # ------------------------------------------------------------------
    def test_corrupt_baseline_manifest_triggers_recovery_full_and_new_baseline(self) -> None:
        full = self._run(self._runner())
        assert full.manifest_path is not None
        Path(full.manifest_path).write_text("{corrupto", encoding="utf-8")
        self.clock.advance(7 * 24 * 3600)

        recovery = self._run(self._runner())

        self.assertTrue(recovery.succeeded)
        self.assertEqual(recovery.run_type, RunType.COMPLETO)
        self.assertNotEqual(recovery.run_id, full.run_id)
        self.assertIn("Completo de recuperación", recovery.reason_detail)
        self.assertIn("manifiesto del completo inicial", recovery.reason_detail)
        assert recovery.run_dir is not None and recovery.manifest_path is not None
        self.assertIn("_completo", Path(recovery.run_dir).name)
        manifest = load_manifest(Path(recovery.manifest_path))
        self.assertEqual(manifest.run_type, RunType.COMPLETO)
        self.assertIsNone(manifest.baseline_run_id)
        self.assertIsNone(manifest.baseline_manifest_path)
        self.assertEqual(manifest.summary.copied_files, 3)
        self.assertEqual(len(manifest.entries), 3)

        # La carpeta antigua y su manifiesto corrupto siguen intactos: nada se borra.
        self.assertTrue(Path(full.manifest_path).is_file())
        self.assertEqual(Path(full.manifest_path).read_text(encoding="utf-8"), "{corrupto")

        baseline = self.history.latest_baseline("respaldo-semanal")
        assert baseline is not None
        self.assertEqual(baseline.run_id, recovery.run_id)
        self.assertEqual(baseline.manifest_path, recovery.manifest_path)
        runs = self.history.list_runs()
        self.assertEqual(runs[0].run_id, recovery.run_id)
        self.assertEqual(runs[0].run_type, RunType.COMPLETO)
        self.assertIn("Completo de recuperación", runs[0].reason_detail)

        # Los siguientes respaldos vuelven a ser diferenciales contra el completo de recuperación.
        self.clock.advance(7 * 24 * 3600)
        self._write(self.source_docs / "a.txt", "contenido A v4", BASE_MTIME + 3_000_000_000)
        third = self._run(self._runner())
        self.assertTrue(third.succeeded)
        self.assertEqual(third.run_type, RunType.DIFERENCIAL)
        self.assertEqual(third.files_copied, 1)
        self.assertEqual(third.files_unchanged, 2)
        assert third.manifest_path is not None
        third_manifest = load_manifest(Path(third.manifest_path))
        self.assertEqual(third_manifest.baseline_run_id, recovery.run_id)
        self.assertEqual(third_manifest.baseline_manifest_path, recovery.manifest_path)

    def test_missing_initial_full_manifest_triggers_recovery_full(self) -> None:
        full = self._run(self._runner())
        assert full.manifest_path is not None and full.run_dir is not None
        manifest_path = Path(full.manifest_path)
        manifest_path.unlink()  # simula que alguien borró el manifiesto en el NAS
        self.clock.advance(3600)

        recovery = self._run(self._runner())

        self.assertTrue(recovery.succeeded)
        self.assertEqual(recovery.run_type, RunType.COMPLETO)
        self.assertIn("Completo de recuperación", recovery.reason_detail)
        assert recovery.run_dir is not None and recovery.manifest_path is not None
        assert full.run_dir is not None
        self.assertNotEqual(Path(recovery.run_dir), Path(full.run_dir))
        self.assertTrue(Path(full.run_dir).is_dir())  # carpeta antigua intacta
        self.assertEqual(
            (Path(full.run_dir) / "data/Documentos__src-docs/a.txt").read_text(encoding="utf-8"),
            "contenido A v1",
        )
        baseline = self.history.latest_baseline("respaldo-semanal")
        assert baseline is not None
        self.assertEqual(baseline.run_id, recovery.run_id)
        self.assertTrue(Path(recovery.manifest_path).is_file())

    def test_deleted_whole_initial_full_folder_triggers_recovery_full(self) -> None:
        full = self._run(self._runner())
        assert full.run_dir is not None and full.manifest_path is not None
        # El usuario borra toda la carpeta del completo inicial fuera de la app.
        import shutil

        shutil.rmtree(full.run_dir)
        self.clock.advance(3600)

        recovery = self._run(self._runner())

        self.assertTrue(recovery.succeeded)
        self.assertEqual(recovery.run_type, RunType.COMPLETO)
        self.assertEqual(recovery.files_copied, 3)
        self.assertIn("Completo de recuperación", recovery.reason_detail)
        baseline = self.history.latest_baseline("respaldo-semanal")
        assert baseline is not None
        self.assertEqual(baseline.run_id, recovery.run_id)

    def test_failed_recovery_full_does_not_replace_baseline(self) -> None:
        full = self._run(self._runner())
        assert full.manifest_path is not None
        Path(full.manifest_path).write_text("{corrupto", encoding="utf-8")
        self.clock.advance(3600)

        failed = self._run(self._runner(FailingCopier("b.txt")))
        self.assertFalse(failed.succeeded)
        self.assertEqual(failed.run_type, RunType.COMPLETO)
        self.assertIn("Completo de recuperación", failed.reason_detail)
        self.assertEqual(failed.error_type, "BackupCopyError")
        # La línea base registrada sigue siendo el completo antiguo (sin manifiesto válido)
        # hasta que un completo de recuperación termine con éxito.
        baseline = self.history.latest_baseline("respaldo-semanal")
        assert baseline is not None
        self.assertEqual(baseline.run_id, full.run_id)

        self.clock.advance(3600)
        recovery = self._run(self._runner())
        self.assertTrue(recovery.succeeded)
        self.assertEqual(recovery.run_type, RunType.COMPLETO)
        baseline_after = self.history.latest_baseline("respaldo-semanal")
        assert baseline_after is not None
        self.assertEqual(baseline_after.run_id, recovery.run_id)

    def test_auth_failure_with_existing_baseline_is_recorded_as_failed_differential(self) -> None:
        full = self._run(self._runner())
        self.clock.advance(3600)

        class FailingAuthenticator:
            def ensure_access(self, destination: Path, credentials: NasCredentials) -> None:
                raise NetworkAccessError("No se pudo autenticar en el NAS: acceso denegado")

        job = BackupJobSpec(
            job_id=self.job.job_id,
            sources=self.job.sources,
            destination_root=self.job.destination_root,
            nas_credentials=NasCredentials("usuario-nas", "clave-mala"),
        )
        runner = BackupRunner(
            self.history, self.clock, ExclusiveFileCopier(), network=FailingAuthenticator()
        )
        result = runner.run(BackupRequest(job=job, start_reason=StartReason.MANUAL, reason_detail="prueba"))
        self.assertFalse(result.succeeded)
        self.assertEqual(result.run_type, RunType.DIFERENCIAL)
        self.assertEqual(result.error_type, "NetworkAccessError")
        self.assertNotIn("Completo de recuperación", result.reason_detail)
        record = self.history.list_runs()[0]
        self.assertEqual(record.status, RunStatus.FALLO)
        self.assertEqual(record.run_type, RunType.DIFERENCIAL)
        baseline = self.history.latest_baseline("respaldo-semanal")
        assert baseline is not None
        self.assertEqual(baseline.run_id, full.run_id)


if __name__ == "__main__":
    unittest.main()
