"""Pruebas del estado del main: presencia, historial consolidado y log append-only."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from tests.slices.cluster.test_protocol import sample_run
from tests.support import FakeClock, UTC_ZONE
from gestor_backups.slices.cluster.api import (
    ClusterConfig,
    ClusterRole,
    ClusterStore,
    history_revision,
    run_to_dict,
)
from gestor_backups.slices.cluster.state import ClusterMainState, ClusterPayloadError
from gestor_backups.slices.history.api import NotificationStatus, RunStatus


class ClusterMainStateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.store_path = self.root / "cluster" / "events.jsonl"
        self.clock = FakeClock(datetime(2027, 1, 4, 19, 0, tzinfo=timezone.utc), UTC_ZONE)
        self.config = ClusterConfig(
            role=ClusterRole.MAIN,
            node_id="main-1",
            computer_name="PC-MAIN",
            username="admin",
            key="clave-secreta",
            port=8765,
            discovery_port=8766,
            offline_after_seconds=45.0,
        )
        self.state = ClusterMainState(self.config, ClusterStore(self.store_path), self.clock)
        self.user_run = sample_run(run_id="user-run-1")

    def _heartbeat(
        self,
        node_id: str = "user-1",
        computer_name: str = "PC-USER",
        username: str = "maria",
        running: bool = False,
        revision: str | None = None,
        ip: str = "192.168.1.20",
    ) -> dict:
        payload = {
            "node_id": node_id,
            "computer_name": computer_name,
            "username": username,
            "running": running,
            "history_revision": revision or history_revision([self.user_run]),
        }
        return self.state.handle_heartbeat(payload, ip)

    def _history_payload(self, node_id: str = "user-1", runs: list | None = None) -> dict:
        records = runs if runs is not None else [self.user_run]
        return {
            "node_id": node_id,
            "history_revision": history_revision(records),
            "runs": [run_to_dict(record) for record in records],
        }

    def test_heartbeat_registers_client_and_requests_history(self) -> None:
        response = self._heartbeat(running=True)
        self.assertTrue(response["ok"])
        self.assertTrue(response["need_history"])
        self.assertEqual(response["node_id"], "main-1")

        clients = self.state.list_clients(self_running=False)
        self.assertEqual(len(clients), 2)
        self.assertTrue(clients[0].is_self)
        self.assertEqual(clients[0].computer_name, "PC-MAIN")
        self.assertTrue(clients[0].online)
        client = clients[1]
        self.assertEqual(client.node_id, "user-1")
        self.assertEqual(client.computer_name, "PC-USER")
        self.assertEqual(client.username, "maria")
        self.assertTrue(client.online)
        self.assertTrue(client.running)
        self.assertEqual(client.last_ip, "192.168.1.20")
        self.assertEqual(client.last_seen_at, self.clock.now_utc())

        # Hasta que el cliente no envía el historial, el main lo sigue pidiendo.
        again = self._heartbeat(revision=history_revision([self.user_run]))
        self.assertTrue(again["need_history"])
        self.state.handle_history(self._history_payload())
        # Mismo historial ya sincronizado => el main no lo pide de nuevo.
        synced = self._heartbeat(revision=history_revision([self.user_run]))
        self.assertFalse(synced["need_history"])

    def test_heartbeat_rejects_main_node_id_and_invalid_payloads(self) -> None:
        with self.assertRaises(ClusterPayloadError):
            self._heartbeat(node_id="main-1")
        with self.assertRaises(ClusterPayloadError):
            self.state.handle_heartbeat({"node_id": "x"}, "127.0.0.1")
        with self.assertRaises(ClusterPayloadError):
            self._heartbeat(node_id="")  # type: ignore[arg-type]

    def test_history_sync_is_incremental_and_append_only(self) -> None:
        self._heartbeat()
        first = self.state.handle_history(self._history_payload())
        self.assertTrue(first["ok"])
        self.assertEqual(first["accepted"], 1)
        self.assertEqual(first["total_runs"], 1)
        self.assertEqual(len(self.state.remote_runs()), 1)

        lines_after_first = self.store_path.read_text(encoding="utf-8").splitlines()
        # Reenviar el mismo historial no añade nada al log.
        second = self.state.handle_history(self._history_payload())
        self.assertEqual(second["accepted"], 0)
        self.assertEqual(self.store_path.read_text(encoding="utf-8").splitlines(), lines_after_first)

        # Cambia el estado de la ejecución (por ejemplo, termina o se notifica): se actualiza.
        updated = sample_run(
            run_id="user-run-1",
            status=RunStatus.EXITO,
            error_type=None,
            error_message=None,
            notification_status=None,
        )
        third = self.state.handle_history(self._history_payload(runs=[updated]))
        self.assertEqual(third["accepted"], 1)
        content_after = self.store_path.read_text(encoding="utf-8")
        self.assertTrue(content_after.startswith("\n".join(lines_after_first)))
        remote = self.state.remote_runs()
        self.assertEqual(len(remote), 1)
        self.assertEqual(remote[0][1].status, RunStatus.EXITO)
        self.assertFalse(self._heartbeat(revision=history_revision([updated]))["need_history"])

    def test_history_requires_known_client_and_matching_revision(self) -> None:
        with self.assertRaises(ClusterPayloadError):
            self.state.handle_history(self._history_payload())  # sin heartbeat previo
        self._heartbeat()
        bad = self._history_payload()
        bad["history_revision"] = "revision-falsa"
        with self.assertRaises(ClusterPayloadError):
            self.state.handle_history(bad)
        self.assertEqual(self.state.remote_runs(), [])
        # Una ejecución inválida rechaza el envío completo.
        invalid = self._history_payload()
        invalid["runs"][0]["files_copied"] = -5
        invalid["history_revision"] = history_revision([self.user_run])
        with self.assertRaises(ClusterPayloadError):
            self.state.handle_history(invalid)

    def test_offline_transition_and_reconnection_are_logged(self) -> None:
        self._heartbeat()
        self.clock.advance(46)
        clients = self.state.list_clients(self_running=False)
        client = clients[1]
        self.assertFalse(client.online)
        self.assertFalse(client.running)
        log_text = self.store_path.read_text(encoding="utf-8")
        self.assertIn('"event":"client_offline"', log_text)

        # Al volver a latir se registra de nuevo en línea.
        self._heartbeat(revision="otra-revision")
        clients = self.state.list_clients(self_running=False)
        self.assertTrue(clients[1].online)
        self.assertEqual(self.store_path.read_text(encoding="utf-8").count('"event":"client_online"'), 2)

    def test_state_survives_restart_without_duplicating_history(self) -> None:
        self._heartbeat()
        self.state.handle_history(self._history_payload())
        self.clock.advance(10)

        restarted = ClusterMainState(self.config, ClusterStore(self.store_path), self.clock)
        records = restarted.remote_runs()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0][1], self.user_run)

        # Tras reiniciar nadie está en línea hasta el siguiente heartbeat.
        client = restarted.list_clients(self_running=False)[1]
        self.assertFalse(client.online)
        self.assertEqual(client.username, "maria")

        lines_before = len(self.store_path.read_text(encoding="utf-8").splitlines())
        restarted.handle_heartbeat(
            {
                "node_id": "user-1",
                "computer_name": "PC-USER",
                "username": "maria",
                "running": False,
                "history_revision": history_revision([self.user_run]),
            },
            "192.168.1.21",
        )
        # El main reiniciado no recuerda la revisión y vuelve a pedir el historial;
        # al recibirlo de nuevo no se duplican ejecuciones en el log.
        response = restarted.handle_history(self._history_payload())
        self.assertEqual(response["accepted"], 0)
        self.assertEqual(len(restarted.remote_runs()), 1)
        after_text = self.store_path.read_text(encoding="utf-8")
        self.assertGreater(len(after_text.splitlines()), lines_before)

    def test_notification_update_is_reflected_in_consolidated_record(self) -> None:
        self._heartbeat()
        self.state.handle_history(self._history_payload())
        updated = sample_run(
            run_id="user-run-1",
            notification_status=NotificationStatus.FALLIDO,
            notification_error="SMTP caído",
        )
        self.state.handle_history(self._history_payload(runs=[updated]))
        _, record = self.state.remote_runs()[0]
        self.assertEqual(record.notification_status, NotificationStatus.FALLIDO)
        self.assertEqual(record.notification_error, "SMTP caído")


if __name__ == "__main__":
    unittest.main()
