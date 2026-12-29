"""Modelos del slice de clúster."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from custodio_lan.shared.errors import AppError
from custodio_lan.slices.history.api import RunRecord

SERVICE_NAME = "custodio-lan"
PROTOCOL_VERSION = 1
DEFAULT_CLUSTER_PORT = 8765
DEFAULT_DISCOVERY_PORT = 8766
DEFAULT_HEARTBEAT_SECONDS = 15.0
DEFAULT_OFFLINE_AFTER_SECONDS = 45.0
DEFAULT_REQUEST_TIMEOUT_SECONDS = 5.0
DEFAULT_HISTORY_TIMEOUT_SECONDS = 10.0


class ClusterError(AppError):
    """Error base del clúster."""


class ClusterConnectionError(ClusterError):
    """No se pudo contactar con el main."""


class ClusterAuthError(ClusterError):
    """La clave de conexión no coincide."""


class ClusterProtocolError(ClusterError):
    """El main rechazó la petición o respondió algo inválido."""


class ClusterRole(StrEnum):
    MAIN = "main"
    USER = "user"


@dataclass(frozen=True)
class ClusterConfig:
    """Configuración resuelta del nodo para el clúster."""

    role: ClusterRole
    node_id: str
    computer_name: str
    username: str
    key: str = field(repr=False)
    main_host: str = ""
    port: int = DEFAULT_CLUSTER_PORT
    heartbeat_seconds: float = DEFAULT_HEARTBEAT_SECONDS
    offline_after_seconds: float = DEFAULT_OFFLINE_AFTER_SECONDS
    discovery_port: int = DEFAULT_DISCOVERY_PORT

    def fingerprint(self) -> tuple[object, ...]:
        return (
            self.role,
            self.node_id,
            self.computer_name,
            self.username,
            self.key,
            self.main_host,
            self.port,
            self.heartbeat_seconds,
            self.offline_after_seconds,
            self.discovery_port,
        )


@dataclass(frozen=True)
class ClusterClientView:
    """Fila del panel de equipos del main."""

    node_id: str
    computer_name: str
    username: str
    is_self: bool
    online: bool
    running: bool
    last_seen_at: datetime | None
    last_ip: str | None
    alias: str | None = None


@dataclass(frozen=True)
class ClusterRunView:
    """Ejecución del historial consolidado con su equipo de origen."""

    node_id: str
    computer_name: str
    username: str
    is_self: bool
    run: RunRecord
    alias: str | None = None


@dataclass(frozen=True)
class ClusterStatus:
    """Estado del clúster para la interfaz."""

    role: ClusterRole | None = None
    node_id: str = ""
    main_server_running: bool = False
    main_error: str | None = None
    discovery_error: str | None = None
    listen_addresses: tuple[str, ...] = ()
    listen_port: int | None = None
    connected: bool = False
    main_label: str | None = None
    target_host: str | None = None
    target_port: int | None = None
    last_contact_at: datetime | None = None
    last_sync_at: datetime | None = None
    discovered: bool = False
    last_error: str | None = None
