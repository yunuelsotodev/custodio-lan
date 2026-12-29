"""Integración real (localhost): main HTTP/UDP + user con descubrimiento y manual."""

from __future__ import annotations

import socket
import tempfile
import time
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from tests.slices.cluster.test_protocol import sample_run
from tests.support import FakeClock, UTC_ZONE
from custodio_lan.slices.cluster.api import (
    ClusterConfig,
    ClusterRole,
    ClusterService,
    ClusterStore,
)
from custodio_lan.slices.history.api import RunStatus, RunType, StartReason


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_until(predicate, timeout: float = 5.0, message: str = "condición") -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError(f"Tiempo de espera agotado esperando: {message}")


class ClusterNetworkTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.clock = FakeClock(datetime(2027, 1, 4, 19, 0, tzinfo=timezone.utc), UTC_ZONE)
        self.services: list[ClusterService] = []
        self.http_port = _free_tcp_port()
        self.udp_port = _free_udp_port()
        self.key = "clave-compartida-123"
        self.main_cfg = ClusterConfig(
            role=ClusterRole.MAIN,
            node_id="main-1",
            computer_name="PC-MAIN",
            username="admin",
            key=self.key,
            port=self.http_port,
            discovery_port=self.udp_port,
            heartbeat_seconds=0.2,
            offline_after_seconds=45.0,
        )
        self.main_runs = [
            sample_run(
                run_id="main-run-1",
                run_type=RunType.COMPLETO,
                status=RunStatus.EXITO,
                start_reason=StartReason.MANUAL,
                error_type=None,
                error_message=None,
                notification_status=None,
                source_paths=(r"C:\MainDatos",),
            )
        ]

    def tearDown(self) -> None:
        for service in reversed(self.services):
            try:
                service.stop(timeout=5.0)
            except Exception:
                pass

    def _start_main(self) -> ClusterService:
        service = ClusterService(
            config_provider=lambda: self.main_cfg,
            local_history_provider=lambda: list(self.main_runs),
            running_provider=lambda: False,
            store=ClusterStore(self.root / "main" / "cluster" / "events.jsonl"),
            clock=self.clock,
        )
        self.services.append(service)
        service.start()
        _wait_until(
            lambda: service.status().main_server_running and service.status().discovery_error is None,
            message="servidor del main y descubrimiento activos",
        )
        return service

    def _user_service(self, config: ClusterConfig, runs: list, name: str = "user") -> ClusterService:
        service = ClusterService(
            config_provider=lambda: config,
            local_history_provider=lambda: list(runs),
            running_provider=lambda: False,
            store=ClusterStore(self.root / name / "cluster" / "events.jsonl"),
            clock=self.clock,
        )
        self.services.append(service)
        return service

    def _user_config(self, **overrides: object) -> ClusterConfig:
        base = ClusterConfig(
            role=ClusterRole.USER,
            node_id="user-1",
            computer_name="PC-USER",
            username="maria",
            key=self.key,
            main_host="",
            port=8765,
            discovery_port=self.udp_port,
            heartbeat_seconds=0.2,
            offline_after_seconds=45.0,
        )
        return replace(base, **overrides)

    def test_auto_discovery_syncs_history_and_manual_address_works(self) -> None:
        main = self._start_main()
        user_runs = [
            sample_run(run_id="user-run-1"),
            sample_run(
                run_id="user-run-2",
                run_type=RunType.COMPLETO,
                status=RunStatus.EXITO,
                start_reason=StartReason.PROGRAMADA,
                error_type=None,
                error_message=None,
                notification_status=None,
            ),
        ]
        user_config_holder = {"cfg": self._user_config(main_host="")}
        user_store_path = self.root / "user" / "cluster" / "events.jsonl"
        user = ClusterService(
            config_provider=lambda: user_config_holder["cfg"],
            local_history_provider=lambda: list(user_runs),
            running_provider=lambda: False,
            store=ClusterStore(user_store_path),
            clock=self.clock,
        )
        self.services.append(user)
        user.start()

        _wait_until(lambda: user.status().connected, message="user conectado por autodescubrimiento")
        _wait_until(
            lambda: any(not view.is_self for view in main.list_clients()),
            message="el main ve al user en línea",
        )
        _wait_until(
            lambda: len(main.global_runs()) == 3 and user.status().last_sync_at is not None,
            message="historial consolidado con 1 ejecución del main y 2 del user",
        )

        # Descubrimiento automático: sin IP manual y validado por ping HTTP + clave.
        status = user.status()
        self.assertTrue(status.connected)
        self.assertTrue(status.discovered)
        # El anuncio puede llegar por la IP de la interfaz de red o por loopback.
        self.assertTrue(status.target_host)
        self.assertEqual(status.target_port, self.http_port)
        self.assertIn("PC-MAIN", status.main_label or "")
        self.assertIsNotNone(status.last_contact_at)
        self.assertIsNotNone(status.last_sync_at)

        clients = main.list_clients()
        self.assertEqual(len(clients), 2)
        self.assertTrue(clients[0].is_self)
        self.assertEqual(clients[0].computer_name, "PC-MAIN")
        self.assertEqual(clients[0].username, "admin")
        self.assertTrue(clients[0].online)
        remote_client = clients[1]
        self.assertEqual(remote_client.computer_name, "PC-USER")
        self.assertEqual(remote_client.username, "maria")
        self.assertTrue(remote_client.online)

        global_runs = main.global_runs()
        self.assertEqual(len(global_runs), 3)
        own = [view for view in global_runs if view.is_self]
        self.assertEqual(len(own), 1)
        self.assertEqual(own[0].run.run_id, "main-run-1")
        remote_views = [view for view in global_runs if not view.is_self]
        self.assertEqual({view.run.run_id for view in remote_views}, {"user-run-1", "user-run-2"})
        self.assertTrue(all(view.node_id == "user-1" for view in remote_views))
        self.assertTrue(all(view.username == "maria" for view in remote_views))

        # Historial del cliente sigue siendo local e intacto.
        self.assertEqual(len(user_runs), 2)
        # El log del main guarda una línea remote_run por ejecución.
        main_log = self.root / "main" / "cluster" / "events.jsonl"
        self.assertEqual(main_log.read_text(encoding="utf-8").count('"event":"remote_run"'), 2)

        # Nueva ejecución en el cliente + notify => se sincroniza sin duplicar las anteriores.
        user_runs.append(sample_run(run_id="user-run-3", status=RunStatus.EXITO))
        user.notify()
        _wait_until(
            lambda: any(view.run.run_id == "user-run-3" for view in main.global_runs()),
            message="nueva ejecución del user consolidada",
        )
        self.assertEqual(main_log.read_text(encoding="utf-8").count('"event":"remote_run"'), 3)
        # Un heartbeat extra sin cambios no vuelve a escribir ejecuciones.
        time.sleep(0.35)
        self.assertEqual(main_log.read_text(encoding="utf-8").count('"event":"remote_run"'), 3)

        # Dirección manual: al configurarla se usa directamente, sin descubrimiento.
        user_config_holder["cfg"] = self._user_config(
            main_host="127.0.0.1", port=self.http_port
        )
        user.notify()
        _wait_until(
            lambda: user.status().connected and user.status().target_host == "127.0.0.1",
            message="user conectado por dirección manual",
        )
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and user.status().discovered:
            user.notify()
            time.sleep(0.05)
        self.assertFalse(user.status().discovered)
        self.assertEqual(user.status().target_port, self.http_port)
        self.assertTrue(main.list_clients()[1].online)

    def test_wrong_key_is_rejected_and_not_registered(self) -> None:
        main = self._start_main()
        bad_user = self._user_service(
            self._user_config(
                node_id="intruso-1",
                computer_name="PC-INTRUSA",
                username="otro",
                key="clave-incorrecta",
                main_host="127.0.0.1",
                port=self.http_port,
                heartbeat_seconds=5.0,
            ),
            runs=[],
            name="intruso",
        )
        bad_user.start()
        _wait_until(
            lambda: (not bad_user.status().connected)
            and "Clave de conexión incorrecta" in (bad_user.status().last_error or ""),
            timeout=6.0,
            message="rechazo por clave incorrecta",
        )
        self.assertEqual(len(main.list_clients()), 1)
        self.assertTrue(main.list_clients()[0].is_self)
        self.assertEqual([view.run.run_id for view in main.global_runs()], ["main-run-1"])


if __name__ == "__main__":
    unittest.main()
