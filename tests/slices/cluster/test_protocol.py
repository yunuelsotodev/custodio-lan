"""Pruebas de serialización y validación del protocolo del clúster."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from custodio_lan.slices.cluster.api import (
    generate_cluster_key,
    history_revision,
    key_fingerprint,
    run_fingerprint,
    run_from_dict,
    run_to_dict,
)
from custodio_lan.slices.history.api import (
    FileFailure,
    NotificationStatus,
    RunRecord,
    RunStatus,
    RunType,
    StartReason,
)


def sample_run(**overrides: object) -> RunRecord:
    started = datetime(2027, 1, 4, 19, 0, 5, tzinfo=timezone.utc)
    values: dict[str, object] = {
        "run_id": "run-1",
        "job_id": "respaldo-semanal",
        "run_type": RunType.DIFERENCIAL,
        "started_at": started,
        "finished_at": started + timedelta(seconds=30),
        "status": RunStatus.FALLO,
        "start_reason": StartReason.RECUPERADA_POR_OMISION,
        "reason_detail": "La aplicación no estaba en ejecución a la hora programada.",
        "scheduled_for": datetime(2027, 1, 4, 20, 0, tzinfo=timezone(timedelta(hours=1))),
        "destination_root": r"\\NAS\Respaldos\PC-USER",
        "source_paths": (r"C:\Datos", r"D:\Fotos"),
        "files_copied": 3,
        "files_unchanged": 10,
        "bytes_copied": 4096,
        "run_dir": r"\\NAS\Respaldos\PC-USER\20270104_200005_diferencial",
        "manifest_path": None,
        "error_type": "BackupCopyError",
        "error_message": "No se pudo copiar un archivo",
        "notification_status": NotificationStatus.ENVIADO,
        "notification_error": None,
        "recovered": False,
    }
    values.update(overrides)
    return RunRecord(**values)  # type: ignore[arg-type]


class ProtocolTests(unittest.TestCase):
    def test_run_roundtrip_preserves_all_fields(self) -> None:
        original = sample_run()
        restored = run_from_dict(run_to_dict(original))
        self.assertEqual(restored, original)
        self.assertEqual(run_fingerprint(restored), run_fingerprint(original))

    def test_failed_files_roundtrip_through_cluster_protocol(self) -> None:
        failure = FileFailure(
            source_path=r"C:\Datos\bloqueado.txt",
            relative_path="bloqueado.txt",
            error_type="BackupCopyError",
            error_message="Permiso denegado",
        )
        original = sample_run(files_failed=1, failed_files=(failure,))
        restored = run_from_dict(run_to_dict(original))
        self.assertEqual(restored, original)
        self.assertEqual(restored.failed_files, (failure,))
        # Compatibilidad con diccionarios de versiones anteriores sin los campos nuevos.
        legacy = run_to_dict(sample_run())
        legacy.pop("files_failed")
        legacy.pop("failed_files")
        self.assertEqual(run_from_dict(legacy), sample_run())

    def test_optional_fields_roundtrip_for_in_progress_run(self) -> None:
        original = sample_run(
            finished_at=None,
            status=RunStatus.EN_CURSO,
            notification_status=None,
            error_type=None,
            error_message=None,
            manifest_path=None,
        )
        restored = run_from_dict(run_to_dict(original))
        self.assertEqual(restored, original)

    def test_invalid_runs_are_rejected(self) -> None:
        valid = run_to_dict(sample_run())
        cases = [
            {**valid, "run_type": "otro"},
            {**valid, "status": "desconocido"},
            {**valid, "start_reason": "otra"},
            {**valid, "started_at": "2027-01-04T19:00:00"},
            {**valid, "finished_at": "no-es-fecha"},
            {**valid, "files_copied": -1},
            {**valid, "files_copied": True},
            {**valid, "source_paths": "no-lista"},
            {**valid, "notification_status": "raro"},
            {**valid, "files_failed": "muchos"},
            {**valid, "failed_files": "no-lista"},
            {**valid, "failed_files": [{"source_path": "x"}]},
            {k: v for k, v in valid.items() if k != "run_id"},
            "no-es-objeto",
        ]
        for case in cases:
            with self.subTest(case=case):
                with self.assertRaises(ValueError):
                    run_from_dict(case)

    def test_history_revision_changes_with_content_and_is_stable(self) -> None:
        first = sample_run()
        second = sample_run(
            run_id="run-2",
            status=RunStatus.EXITO,
            error_type=None,
            error_message=None,
            notification_status=None,
        )
        rev_a = history_revision([first, second])
        rev_b = history_revision([first, second])
        self.assertEqual(rev_a, rev_b)
        changed = sample_run(notification_status=NotificationStatus.FALLIDO, notification_error="SMTP")
        self.assertNotEqual(rev_a, history_revision([changed, second]))
        # El orden también forma parte de la revisión (el cliente siempre envía el mismo orden).
        self.assertNotEqual(rev_a, history_revision([second, first]))

    def test_key_fingerprint_does_not_reveal_key(self) -> None:
        key = "clave-super-secreta"
        fingerprint = key_fingerprint(key)
        self.assertEqual(len(fingerprint), 16)
        self.assertNotIn(key, fingerprint)
        self.assertNotEqual(fingerprint, key_fingerprint("otra-clave"))

    def test_generated_cluster_keys_are_readable_and_random(self) -> None:
        keys = {generate_cluster_key() for _ in range(20)}
        self.assertEqual(len(keys), 20)
        for key in keys:
            groups = key.split("-")
            self.assertEqual(len(groups), 4)
            self.assertTrue(all(len(group) == 4 for group in groups))
            self.assertTrue(all(character in "0123456789ABCDEF" for character in "".join(groups)))


if __name__ == "__main__":
    unittest.main()
