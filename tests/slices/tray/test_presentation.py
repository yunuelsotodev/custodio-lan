"""Pruebas de presentación del historial (sin Tkinter)."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from custodio_lan.slices.history.api import (
    FileFailure,
    NotificationStatus,
    RunRecord,
    RunStatus,
    RunType,
    StartReason,
)
from custodio_lan.slices.cluster.api import ClusterClientView, ClusterRunView
from custodio_lan.slices.tray.presentation import (
    build_cluster_history_export,
    build_local_history_export,
    client_status_tone,
    format_client_row,
    format_client_status,
    format_cluster_history_row,
    format_cluster_run_detail,
    format_history_row,
    format_history_summary,
    format_notification,
    format_run_detail,
    history_status_tone,
    matches_local_date,
    matches_status_filter,
)


def _run(**overrides: object) -> RunRecord:
    started = datetime(2027, 1, 4, 19, 0, 5, tzinfo=timezone.utc)
    values: dict[str, object] = {
        "run_id": "run-1",
        "job_id": "respaldo-semanal",
        "run_type": RunType.DIFERENCIAL,
        "started_at": started,
        "finished_at": started + timedelta(seconds=65),
        "status": RunStatus.EXITO,
        "start_reason": StartReason.PROGRAMADA,
        "reason_detail": "Ejecución en la hora programada.",
        "scheduled_for": started,
        "destination_root": "\\\\NAS\\Respaldos",
        "source_paths": ("C:\\Datos",),
        "files_copied": 2,
        "files_unchanged": 5,
        "bytes_copied": 2048,
        "run_dir": "\\\\NAS\\Respaldos\\run-1",
        "manifest_path": "\\\\NAS\\Respaldos\\run-1\\manifest.json",
    }
    values.update(overrides)
    return RunRecord(**values)  # type: ignore[arg-type]


class PresentationTests(unittest.TestCase):
    def test_history_row_for_success(self) -> None:
        row = format_history_row(_run())
        self.assertIn("Diferencial", row[1])
        self.assertIn("Éxito", row[2])
        self.assertEqual(row[3], "Programada")
        self.assertEqual(row[4], "1 min 5 s")
        self.assertEqual(row[5], "2 copiados / 5 sin cambios")
        self.assertEqual(row[6], "2,0 KB")

    def test_history_row_uses_full_translation_for_recovered(self) -> None:
        row = format_history_row(
            _run(
                start_reason=StartReason.RECUPERADA_POR_OMISION,
                status=RunStatus.FALLO,
                error_type="BackupCopyError",
                error_message="fallo",
            )
        )
        self.assertEqual(row[3], "Recuperada por omisión")
        self.assertEqual(row[2], "Fallo")

    def test_detail_includes_reason_schedule_and_error(self) -> None:
        run = _run(
            start_reason=StartReason.RECUPERADA_POR_OMISION,
            reason_detail="La aplicación no estaba en ejecución a la hora programada.",
            status=RunStatus.FALLO,
            error_type="BackupCopyError",
            error_message="No se pudo copiar el archivo",
            notification_status=NotificationStatus.FALLIDO,
            notification_error="SMTP caído",
        )
        detail = format_run_detail(run)
        self.assertIn("Razón de inicio: Recuperada por omisión", detail)
        self.assertIn("Detalle del motivo: La aplicación no estaba en ejecución", detail)
        self.assertIn("Hora programada original:", detail)
        self.assertIn("Error: BackupCopyError: No se pudo copiar el archivo", detail)
        self.assertIn("Aviso por correo: Fallido: SMTP caído", detail)
        self.assertIn("Manifiesto:", detail)

    def test_detail_shows_failed_files_and_errors(self) -> None:
        failure = FileFailure(
            source_path="C:\\Datos\\SSMS-Setup-ENU.exe",
            relative_path="SSMS-Setup-ENU.exe",
            error_type="BackupCopyError",
            error_message="Error al copiar: [Errno 22] Invalid argument",
        )
        run = _run(
            status=RunStatus.FALLO,
            error_type="BackupCopyError",
            error_message="No se pudieron copiar 1 archivo(s)",
            files_failed=1,
            failed_files=(failure,),
        )
        row = format_history_row(run)
        self.assertIn("2 copiados / 5 sin cambios / 1 con error", row[5])
        detail = format_run_detail(run)
        self.assertIn("Archivos con error: 1", detail)
        self.assertIn("Archivos que no se pudieron copiar:", detail)
        self.assertIn(
            "  - C:\\Datos\\SSMS-Setup-ENU.exe: BackupCopyError: "
            "Error al copiar: [Errno 22] Invalid argument",
            detail,
        )
        self.assertIn("Error: BackupCopyError: No se pudieron copiar 1 archivo(s)", detail)

    def test_notification_labels(self) -> None:
        self.assertEqual(format_notification(_run()), "No aplica")
        self.assertEqual(
            format_notification(_run(notification_status=NotificationStatus.ENVIADO)),
            "Enviado",
        )
        self.assertEqual(
            format_notification(
                _run(notification_status=NotificationStatus.OMITIDO, notification_error="Sin SMTP")
            ),
            "Omitido: Sin SMTP",
        )

    def test_status_tones_for_history_and_clients(self) -> None:
        self.assertEqual(history_status_tone(RunStatus.EXITO), "success")
        self.assertEqual(history_status_tone(RunStatus.FALLO), "error")
        self.assertEqual(history_status_tone(RunStatus.EN_CURSO), "warning")

        started = datetime(2027, 1, 4, 19, 0, 5, tzinfo=timezone.utc)

        def client(**overrides: object) -> ClusterClientView:
            values: dict[str, object] = {
                "node_id": "user-1",
                "computer_name": "PC-MARIA",
                "username": "maria",
                "is_self": False,
                "online": True,
                "running": False,
                "last_seen_at": started,
                "last_ip": "192.168.1.20",
            }
            values.update(overrides)
            return ClusterClientView(**values)  # type: ignore[arg-type]

        self.assertEqual(client_status_tone(client()), "success")
        self.assertEqual(client_status_tone(client(running=True)), "warning")
        self.assertEqual(
            client_status_tone(client(online=False, last_seen_at=None)), "neutral"
        )
        main = client(node_id="main-1", is_self=True, online=True)
        self.assertEqual(client_status_tone(main), "success")
        main_running = client(
            node_id="main-1", is_self=True, online=True, running=True
        )
        self.assertEqual(client_status_tone(main_running), "warning")

    def test_date_filter_matches_local_day_range(self) -> None:
        from datetime import date, timedelta

        run = _run()
        local_day = run.started_at.astimezone().date()
        self.assertTrue(matches_local_date(run.started_at, None, None))
        self.assertTrue(matches_local_date(run.started_at, local_day, local_day))
        self.assertFalse(
            matches_local_date(run.started_at, local_day + timedelta(days=1), None)
        )
        self.assertFalse(
            matches_local_date(run.started_at, None, local_day - timedelta(days=1))
        )
        self.assertTrue(
            matches_local_date(
                run.started_at, date.min, date.max
            )
        )

    def test_status_filter_matches_status_or_allows_all(self) -> None:
        self.assertTrue(matches_status_filter(RunStatus.EXITO, None))
        self.assertTrue(matches_status_filter(RunStatus.FALLO, None))
        self.assertTrue(matches_status_filter(RunStatus.EXITO, RunStatus.EXITO))
        self.assertTrue(matches_status_filter(RunStatus.FALLO, RunStatus.FALLO))
        self.assertTrue(matches_status_filter(RunStatus.EN_CURSO, RunStatus.EN_CURSO))
        self.assertFalse(matches_status_filter(RunStatus.EXITO, RunStatus.FALLO))
        self.assertFalse(matches_status_filter(RunStatus.EN_CURSO, RunStatus.EXITO))

    def test_history_export_builders_include_rows_and_failed_files(self) -> None:
        failure = FileFailure(
            source_path="C:\\Datos\\bloqueado.txt",
            relative_path="bloqueado.txt",
            error_type="BackupCopyError",
            error_message="Permiso denegado",
        )
        run = _run(
            status=RunStatus.FALLO,
            error_type="BackupCopyError",
            error_message="No se pudieron copiar 1 archivo(s)",
            files_failed=1,
            failed_files=(failure,),
        )
        headers, rows = build_local_history_export([run])
        self.assertEqual(headers[0], "Inicio")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(len(row), len(headers))
        row_map = dict(zip(headers, row))
        self.assertEqual(row_map["Tipo"], "Diferencial")
        self.assertEqual(row_map["Estado"], "Fallo")
        self.assertEqual(row_map["Razón de inicio"], "Programada")
        self.assertEqual(row_map["Archivos copiados"], 2)
        self.assertEqual(row_map["Archivos con error"], 1)
        self.assertEqual(row_map["Bytes copiados"], 2048)
        self.assertIn("bloqueado.txt", str(row_map["Archivos que no se pudieron copiar"]))
        self.assertIn("BackupCopyError", str(row_map["Error"]))

        view = ClusterRunView(
            node_id="user-1",
            computer_name="PC-MARIA",
            username="maria",
            is_self=False,
            run=run,
            alias="Casa de María",
        )
        cluster_headers, cluster_rows = build_cluster_history_export([view])
        self.assertEqual(cluster_headers[:3], ["Equipo", "Apodo", "Usuario"])
        self.assertEqual(cluster_rows[0][:3], ["PC-MARIA", "Casa de María", "maria"])
        self.assertEqual(len(cluster_rows[0]), len(cluster_headers))

    def test_summary_counts(self) -> None:
        runs = [
            _run(run_id="1", status=RunStatus.EXITO),
            _run(run_id="2", status=RunStatus.FALLO),
            _run(run_id="3", status=RunStatus.EN_CURSO, finished_at=None),
        ]
        self.assertEqual(
            format_history_summary(runs),
            "3 ejecuciones: 1 éxitos, 1 fallos, 1 en curso.",
        )


class ClusterPresentationTests(unittest.TestCase):
    def _client(self, **overrides: object) -> ClusterClientView:
        values: dict[str, object] = {
            "node_id": "user-1",
            "computer_name": "PC-MARIA",
            "username": "maria",
            "is_self": False,
            "online": True,
            "running": False,
            "last_seen_at": datetime(2027, 1, 4, 19, 0, 5, tzinfo=timezone.utc),
            "last_ip": "192.168.1.20",
        }
        values.update(overrides)
        return ClusterClientView(**values)  # type: ignore[arg-type]

    def test_client_status_and_row(self) -> None:
        online = self._client()
        self.assertEqual(format_client_status(online), "En línea")
        row = format_client_row(online, _run())
        self.assertEqual(row[0], "—")
        self.assertEqual(row[1], "PC-MARIA")
        self.assertEqual(row[2], "maria")
        self.assertEqual(row[3], "En línea")
        self.assertIn("Éxito", row[5])

        offline = self._client(online=False, last_seen_at=None)
        self.assertEqual(format_client_status(offline), "Sin conexión")
        row_offline = format_client_row(offline, None)
        self.assertEqual(row_offline[4], "—")
        self.assertEqual(row_offline[5], "Sin respaldos")

        main_self = self._client(
            node_id="main-1",
            computer_name="PC-MAIN",
            username="admin",
            is_self=True,
            running=True,
        )
        self.assertEqual(format_client_status(main_self), "En línea (main) · respaldo en curso")
        self.assertEqual(format_client_row(main_self, None)[1], "PC-MAIN (main)")

        busy_client = self._client(running=True)
        self.assertEqual(format_client_status(busy_client), "Respaldo en curso")

    def test_client_row_shows_alias_separately_from_real_computer_name(self) -> None:
        aliased = self._client(alias="Casa de María")
        row = format_client_row(aliased, _run())
        self.assertEqual(row[0], "Casa de María")
        self.assertEqual(row[1], "PC-MARIA")
        self.assertEqual(row[2], "maria")

    def test_cluster_history_row_and_detail_include_team(self) -> None:
        view = ClusterRunView(
            node_id="main-1",
            computer_name="PC-MAIN",
            username="admin",
            is_self=True,
            run=_run(),
        )
        row = format_cluster_history_row(view)
        self.assertEqual(row[0], "PC-MAIN (admin) [main]")
        self.assertEqual(row[1], format_history_row(view.run)[0])
        detail = format_cluster_run_detail(view)
        self.assertIn("Equipo: PC-MAIN (main / este equipo)", detail)
        self.assertIn("Apodo: Sin apodo", detail)
        self.assertIn("Usuario de la computadora: admin", detail)
        self.assertIn("Tipo: Diferencial", detail)

    def test_cluster_history_alias_is_used_as_display_name(self) -> None:
        view = ClusterRunView(
            node_id="user-1",
            computer_name="PC-MARIA",
            username="maria",
            is_self=False,
            run=_run(),
            alias="Casa de María",
        )
        row = format_cluster_history_row(view)
        self.assertEqual(row[0], "Casa de María (maria)")
        detail = format_cluster_run_detail(view)
        self.assertIn("Equipo: PC-MARIA", detail)
        self.assertIn("Apodo: Casa de María", detail)


if __name__ == "__main__":
    unittest.main()
