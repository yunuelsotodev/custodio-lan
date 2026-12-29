"""Servicio de clúster: main (servidor + descubrimiento) o user (heartbeat + historial)."""

from __future__ import annotations

import logging
import socket
import threading
from collections.abc import Callable
from dataclasses import replace

from custodio_lan import __version__
from custodio_lan.shared.clock import Clock
from custodio_lan.slices.cluster.client import send_heartbeat, send_history
from custodio_lan.slices.cluster.discovery import DiscoveryResponder, discover_main
from custodio_lan.slices.cluster.models import (
    DEFAULT_HISTORY_TIMEOUT_SECONDS,
    DEFAULT_REQUEST_TIMEOUT_SECONDS,
    PROTOCOL_VERSION,
    ClusterClientView,
    ClusterConfig,
    ClusterError,
    ClusterRole,
    ClusterRunView,
    ClusterStatus,
)
from custodio_lan.slices.cluster.protocol import history_revision, run_to_dict
from custodio_lan.slices.cluster.server import ClusterHttpServer
from custodio_lan.slices.cluster.state import ClusterMainState
from custodio_lan.slices.cluster.store import ClusterStore
from custodio_lan.slices.history.api import RunRecord

logger = logging.getLogger(__name__)

ConfigProvider = Callable[[], ClusterConfig | None]
RunsProvider = Callable[[], list[RunRecord]]
RunningProvider = Callable[[], bool]


def local_ipv4_addresses() -> list[str]:
    """Direcciones IPv4 locales útiles para mostrar a los clientes."""
    addresses: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127."):
                addresses.add(ip)
    except OSError:
        pass
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(("8.8.8.8", 80))
            ip = probe.getsockname()[0]
            if ip and not ip.startswith("127."):
                addresses.add(ip)
        finally:
            probe.close()
    except OSError:
        pass
    return sorted(addresses) or ["127.0.0.1"]


class ClusterService:
    """Hilo de control de red del nodo; bajo consumo y dirigido por eventos."""

    def __init__(
        self,
        config_provider: ConfigProvider,
        local_history_provider: RunsProvider,
        running_provider: RunningProvider,
        store: ClusterStore,
        clock: Clock,
    ) -> None:
        self._config_provider = config_provider
        self._local_history_provider = local_history_provider
        self._running_provider = running_provider
        self._store = store
        self._clock = clock

        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._status = ClusterStatus()
        self._active_config: ClusterConfig | None = None
        self._main_state: ClusterMainState | None = None
        self._http_server: ClusterHttpServer | None = None
        self._http_thread: threading.Thread | None = None
        self._discovery: DiscoveryResponder | None = None
        self._cached_discovered: tuple[str, int] | None = None

    # ------------------------------------------------------------------
    # Ciclo de vida
    # ------------------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="cluster", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

    def notify(self) -> None:
        """Despierta al hilo para releer la configuración o sincronizar antes."""
        self._wake.set()

    # ------------------------------------------------------------------
    # Estado y utilidades internas
    # ------------------------------------------------------------------
    def status(self) -> ClusterStatus:
        with self._lock:
            return self._status

    def _set_status(self, **changes: object) -> None:
        with self._lock:
            self._status = replace(self._status, **changes)  # type: ignore[arg-type]

    def _reset_status_for(self, config: ClusterConfig) -> None:
        with self._lock:
            self._status = ClusterStatus(
                role=config.role,
                node_id=config.node_id,
                listen_port=config.port if config.role is ClusterRole.MAIN else None,
            )

    def _safe_provider(self) -> ClusterConfig | None:
        try:
            return self._config_provider()
        except Exception:
            logger.exception("No se pudo leer la configuración del clúster")
            return None

    def _safe_local_runs(self) -> list[RunRecord]:
        try:
            return list(self._local_history_provider())
        except Exception:
            logger.exception("No se pudo leer el historial local para el clúster")
            return []

    def _safe_running(self) -> bool:
        try:
            return bool(self._running_provider())
        except Exception:
            logger.exception("No se pudo consultar si hay un respaldo en curso")
            return False

    def _has_components(self) -> bool:
        with self._lock:
            return self._http_server is not None or self._discovery is not None

    # ------------------------------------------------------------------
    # Hilo de control
    # ------------------------------------------------------------------
    def _run(self) -> None:
        active_fp: tuple[object, ...] | None = None
        while not self._stop.is_set():
            config = self._safe_provider()
            timeout: float | None = None
            if config is None:
                if active_fp is not None or self._has_components():
                    self._teardown_active()
                active_fp = None
                with self._lock:
                    self._status = ClusterStatus()
                timeout = None
            else:
                fp = config.fingerprint()
                if active_fp != fp:
                    self._teardown_active()
                    active_fp = None
                    self._reset_status_for(config)
                    with self._lock:
                        self._active_config = config
                    if config.role is ClusterRole.USER:
                        active_fp = fp
                    elif self._start_main_components(config):
                        active_fp = fp
                if config.role is ClusterRole.USER:
                    self._client_tick(config)
                    timeout = max(0.2, float(config.heartbeat_seconds))
                else:
                    timeout = 30.0 if active_fp is None else None
            self._wake.wait(timeout=timeout)
            self._wake.clear()
        self._teardown_active()

    def _start_main_components(self, config: ClusterConfig) -> bool:
        state = ClusterMainState(config, self._store, self._clock)
        with self._lock:
            self._main_state = state
        try:
            server = ClusterHttpServer(("0.0.0.0", config.port), config, state)
        except OSError as exc:
            message = f"No se pudo abrir el puerto TCP {config.port} del main: {exc}"
            logger.error(message)
            self._set_status(main_server_running=False, main_error=message, listen_addresses=())
            return False
        thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.2},
            name="servidor-cluster",
            daemon=True,
        )
        with self._lock:
            self._http_server = server
            self._http_thread = thread
        thread.start()
        addresses = tuple(f"http://{ip}:{config.port}" for ip in local_ipv4_addresses())
        self._set_status(
            main_server_running=True,
            main_error=None,
            listen_addresses=addresses,
            listen_port=config.port,
        )
        try:
            responder = DiscoveryResponder(config, port=config.discovery_port)
            responder.start()
        except ClusterError as exc:
            message = str(exc)
            logger.error(message)
            self._set_status(discovery_error=message)
            return False
        with self._lock:
            self._discovery = responder
        self._set_status(discovery_error=None)
        logger.info(
            "Main escuchando en TCP %s y descubrimiento UDP %s",
            config.port,
            config.discovery_port,
        )
        return True

    def _teardown_active(self) -> None:
        with self._lock:
            discovery = self._discovery
            server = self._http_server
            http_thread = self._http_thread
            self._discovery = None
            self._http_server = None
            self._http_thread = None
            self._main_state = None
            self._active_config = None
            self._cached_discovered = None
        if discovery is not None:
            try:
                discovery.stop()
            except Exception:
                logger.exception("Error deteniendo el descubrimiento UDP")
        if server is not None:
            if http_thread is not None and http_thread.is_alive():
                try:
                    server.shutdown()
                except Exception:
                    logger.exception("Error deteniendo el servidor HTTP del clúster")
            try:
                server.server_close()
            except Exception:
                logger.exception("Error cerrando el socket del servidor del clúster")
            if http_thread is not None and http_thread.is_alive():
                http_thread.join(timeout=2.0)

    # ------------------------------------------------------------------
    # Cliente (rol user)
    # ------------------------------------------------------------------
    def _heartbeat_payload(self, config: ClusterConfig, revision: str) -> dict[str, object]:
        return {
            "node_id": config.node_id,
            "computer_name": config.computer_name,
            "username": config.username,
            "running": self._safe_running(),
            "history_revision": revision,
            "protocol": PROTOCOL_VERSION,
            "agent_version": __version__,
        }

    def _client_tick(self, config: ClusterConfig) -> None:
        runs = self._safe_local_runs()
        revision = history_revision(runs)
        payload = self._heartbeat_payload(config, revision)

        targets: list[tuple[str, int, bool]] = []
        if config.main_host:
            targets.append((config.main_host, config.port, False))
        with self._lock:
            cached = self._cached_discovered
        if cached is not None and all(
            (cached[0], cached[1]) != (target[0], target[1]) for target in targets
        ):
            targets.append((cached[0], cached[1], True))

        last_error: ClusterError | None = None
        response: dict[str, object] | None = None
        used_host = ""
        used_port = 0
        used_discovered = False
        for host, port, discovered in targets:
            try:
                response = send_heartbeat(
                    host,
                    port,
                    config.key,
                    payload,
                    timeout=DEFAULT_REQUEST_TIMEOUT_SECONDS,
                )
                used_host, used_port, used_discovered = host, port, discovered
                break
            except ClusterError as exc:
                last_error = exc
                if discovered:
                    with self._lock:
                        if self._cached_discovered == (host, port):
                            self._cached_discovered = None

        if response is None:
            discovered_main = discover_main(
                config.key,
                discovery_port=config.discovery_port,
                timeout=1.8,
            )
            if discovered_main is not None:
                try:
                    response = send_heartbeat(
                        discovered_main.host,
                        discovered_main.port,
                        config.key,
                        payload,
                        timeout=DEFAULT_REQUEST_TIMEOUT_SECONDS,
                    )
                    used_host = discovered_main.host
                    used_port = discovered_main.port
                    used_discovered = True
                    with self._lock:
                        self._cached_discovered = (used_host, used_port)
                except ClusterError as exc:
                    last_error = exc

        if response is None:
            message = (
                str(last_error)
                if last_error is not None
                else "No se encontró el main en la red local"
            )
            self._set_status(
                connected=False,
                target_host=None,
                target_port=None,
                discovered=False,
                last_error=message,
            )
            return

        now = self._clock.now_utc()
        label = f"{response.get('computer_name', 'main')} ({used_host}:{used_port})"
        self._set_status(
            connected=True,
            main_label=label,
            target_host=used_host,
            target_port=used_port,
            discovered=used_discovered,
            last_contact_at=now,
            last_error=None,
        )
        if bool(response.get("need_history")):
            history_payload = {
                "node_id": config.node_id,
                "history_revision": revision,
                "runs": [run_to_dict(record) for record in runs],
            }
            try:
                send_history(
                    used_host,
                    used_port,
                    config.key,
                    history_payload,
                    timeout=DEFAULT_HISTORY_TIMEOUT_SECONDS,
                )
            except ClusterError as exc:
                logger.warning("No se pudo sincronizar el historial con el main: %s", exc)
                self._set_status(last_error=f"No se pudo sincronizar el historial: {exc}")
                return
            self._set_status(last_sync_at=self._clock.now_utc(), last_error=None)

    # ------------------------------------------------------------------
    # Consultas para la interfaz del main
    # ------------------------------------------------------------------
    def list_clients(self) -> list[ClusterClientView]:
        with self._lock:
            config = self._active_config
            state = self._main_state
        if config is None or state is None or config.role is not ClusterRole.MAIN:
            return []
        return state.list_clients(self._safe_running())

    def set_client_alias(self, node_id: str, alias: str) -> str:
        """Guarda o quita el apodo de un equipo en el main activo."""
        with self._lock:
            config = self._active_config
            state = self._main_state
        if config is None or state is None or config.role is not ClusterRole.MAIN:
            raise ClusterError("El equipo main no está activo")
        return state.set_alias(node_id, alias)

    def global_runs(self) -> list[ClusterRunView]:
        with self._lock:
            config = self._active_config
            state = self._main_state
        if config is None or state is None or config.role is not ClusterRole.MAIN:
            return []
        views: list[ClusterRunView] = []
        for record in self._safe_local_runs():
            views.append(
                ClusterRunView(
                    node_id=config.node_id,
                    computer_name=config.computer_name,
                    username=config.username,
                    is_self=True,
                    run=record,
                    alias=state.alias_for(config.node_id),
                )
            )
        directory = state.client_directory()
        for node_id, record in state.remote_runs():
            computer_name, username = directory.get(node_id, (node_id, ""))
            views.append(
                ClusterRunView(
                    node_id=node_id,
                    computer_name=computer_name,
                    username=username,
                    is_self=False,
                    run=record,
                    alias=state.alias_for(node_id),
                )
            )
        views.sort(key=lambda view: (view.run.started_at, view.run.run_id), reverse=True)
        return views
