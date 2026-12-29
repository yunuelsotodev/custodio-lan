"""Prueba de integración de la regla de oro con archivos centinela."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from tests.support import FakeClock, FailingCopier, UTC_ZONE
from gestor_backups.slices.backups.api import (
    BackupJobSpec,
    BackupRequest,
    BackupRunner,
    ExclusiveFileCopier,
    SourceSpec,
)
from gestor_backups.slices.history.api import HistoryService, JsonlHistoryStore, StartReason

BASE_MTIME = 1_700_000_000_000_000_000


class NoDeleteIntegrationTests(unittest.TestCase):
    def test_sentinels_survive_success_and_failure(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "Origen"
            source.mkdir()
            destination = root / "NAS" / "Respaldos"
            destination.mkdir(parents=True)
            (source / "a.txt").write_text("archivo A", encoding="utf-8")
            (source / "b.txt").write_text("archivo B", encoding="utf-8")
            source_sentinel = source / "centinela_origen.txt"
            source_sentinel.write_text("NO TOCAR ORIGEN", encoding="utf-8")
            os.utime(source_sentinel, ns=(BASE_MTIME + 70_000_000, BASE_MTIME + 70_000_000))
            dest_sentinel = destination / "centinela_destino.txt"
            dest_sentinel.write_text("NO TOCAR DESTINO", encoding="utf-8")
            os.utime(dest_sentinel, ns=(BASE_MTIME + 80_000_000, BASE_MTIME + 80_000_000))

            clock = FakeClock(datetime(2027, 1, 4, 19, 0, tzinfo=timezone.utc), UTC_ZONE)
            history = HistoryService(
                JsonlHistoryStore(root / "app" / "history" / "events.jsonl"), clock
            )
            job = BackupJobSpec(
                "respaldo-semanal",
                (SourceSpec("src-1", source),),
                destination,
            )

            def request() -> BackupRequest:
                return BackupRequest(
                    job=job,
                    start_reason=StartReason.MANUAL,
                    reason_detail="prueba de integración",
                )

            # 1) Ejecución exitosa.
            ok = BackupRunner(history, clock, ExclusiveFileCopier()).run(request())
            self.assertTrue(ok.succeeded)
            self.assertEqual(source_sentinel.read_text(encoding="utf-8"), "NO TOCAR ORIGEN")
            self.assertEqual(source_sentinel.stat().st_mtime_ns, BASE_MTIME + 70_000_000)
            self.assertEqual(dest_sentinel.read_text(encoding="utf-8"), "NO TOCAR DESTINO")
            self.assertEqual(dest_sentinel.stat().st_mtime_ns, BASE_MTIME + 80_000_000)
            self.assertTrue(any(destination.glob("*completo/manifest.json")))

            # 2) Ejecución fallida (diferencial): deja parciales sin borrar y no toca centinelas.
            (source / "c.txt").write_text("archivo C", encoding="utf-8")
            os.utime(source / "c.txt", ns=(BASE_MTIME + 90_000_000, BASE_MTIME + 90_000_000))
            clock.advance(3600)
            failed = BackupRunner(history, clock, FailingCopier("c.txt")).run(request())
            self.assertFalse(failed.succeeded)
            self.assertIsNotNone(failed.run_dir)
            assert failed.run_dir is not None
            partials = list(Path(failed.run_dir, ".staging").glob("*.partial"))
            self.assertEqual(len(partials), 1)
            self.assertEqual(partials[0].read_text(encoding="utf-8"), "archivo C")

            self.assertEqual(source_sentinel.read_text(encoding="utf-8"), "NO TOCAR ORIGEN")
            self.assertEqual(source_sentinel.stat().st_mtime_ns, BASE_MTIME + 70_000_000)
            self.assertEqual(dest_sentinel.read_text(encoding="utf-8"), "NO TOCAR DESTINO")
            self.assertEqual(dest_sentinel.stat().st_mtime_ns, BASE_MTIME + 80_000_000)
            self.assertEqual((source / "a.txt").read_text(encoding="utf-8"), "archivo A")
            self.assertEqual((source / "b.txt").read_text(encoding="utf-8"), "archivo B")
            self.assertEqual(len(list(destination.iterdir())), 3)  # centinela + completo + diferencial fallido


if __name__ == "__main__":
    unittest.main()
