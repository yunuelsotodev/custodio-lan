"""Descubrimiento del main en la red local mediante UDP broadcast."""

from __future__ import annotations

import json
import logging
import os
import socket
import threading
import time
from dataclasses import dataclass
from uuid import uuid4

from gestor_backups.slices.cluster.client import ping_main
from gestor_backups.slices.cluster.models import (
    DEFAULT_DISCOVERY_PORT,
    PROTOCOL_VERSION,
    SERVICE_NAME,
    ClusterConfig,
    ClusterError,
)
from gestor_backups.slices.cluster.protocol import key_fingerprint

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DiscoveredMain:
    host: str
    port: int
    node_id: str
    computer_name: str


class DiscoveryResponder:
    """Responde a las peticiones UDP de descubrimiento de los equipos user."""

    def __init__(self, config: ClusterConfig, port: int | None = None) -> None:
        self._config = config
        self._port = int(port if port is not None else config.discovery_port)
        self._stop = threading.Event()
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        if os.name != "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("0.0.0.0", self._port))
            sock.settimeout(0.3)
        except OSError as exc:
            sock.close()
            raise ClusterError(
                f"No se pudo abrir el puerto UDP {self._port} de descubrimiento: {exc}"
            ) from exc
        self._sock = sock
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="descubrimiento-main", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def _loop(self) -> None:
        sock = self._sock
        if sock is None:
            return
        while not self._stop.is_set():
            try:
                data, address = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            self._handle_datagram(sock, data, address)

    def _handle_datagram(
        self,
        sock: socket.socket,
        data: bytes,
        address: tuple[str, int],
    ) -> None:
        try:
            payload = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if not isinstance(payload, dict):
            return
        if (
            payload.get("service") != SERVICE_NAME
            or payload.get("type") != "discover"
            or payload.get("protocol") != PROTOCOL_VERSION
        ):
            return
        request_id = payload.get("request_id")
        if not isinstance(request_id, str) or not request_id:
            return
        if payload.get("key_fingerprint") != key_fingerprint(self._config.key):
            return
        reply = {
            "service": SERVICE_NAME,
            "type": "main_announce",
            "protocol": PROTOCOL_VERSION,
            "request_id": request_id,
            "node_id": self._config.node_id,
            "computer_name": self._config.computer_name,
            "http_port": self._config.port,
        }
        try:
            sock.sendto(json.dumps(reply, ensure_ascii=False).encode("utf-8"), address)
        except OSError:
            logger.debug("No se pudo responder al descubrimiento UDP", exc_info=True)


def discover_main(
    key: str,
    discovery_port: int = DEFAULT_DISCOVERY_PORT,
    timeout: float = 1.8,
) -> DiscoveredMain | None:
    """Busca un main en la LAN y lo valida con ping HTTP y la clave compartida."""
    if not key:
        return None
    request_id = uuid4().hex
    request = {
        "service": SERVICE_NAME,
        "type": "discover",
        "protocol": PROTOCOL_VERSION,
        "request_id": request_id,
        "key_fingerprint": key_fingerprint(key),
    }
    data = json.dumps(request, ensure_ascii=False).encode("utf-8")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    try:
        for target in ("255.255.255.255", "127.0.0.1"):
            try:
                sock.sendto(data, (target, int(discovery_port)))
            except OSError:
                logger.debug("No se pudo enviar descubrimiento UDP a %s", target, exc_info=True)
        deadline = time.monotonic() + max(0.2, timeout)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            sock.settimeout(min(0.25, max(0.05, remaining)))
            try:
                raw, address = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                return None
            try:
                reply = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if not isinstance(reply, dict):
                continue
            if (
                reply.get("service") != SERVICE_NAME
                or reply.get("type") != "main_announce"
                or reply.get("protocol") != PROTOCOL_VERSION
                or reply.get("request_id") != request_id
            ):
                continue
            http_port = reply.get("http_port")
            node_id = reply.get("node_id")
            computer_name = reply.get("computer_name")
            if (
                isinstance(http_port, bool)
                or not isinstance(http_port, int)
                or not 1 <= http_port <= 65535
                or not isinstance(node_id, str)
                or not node_id
                or not isinstance(computer_name, str)
            ):
                continue
            host = address[0]
            try:
                ping = ping_main(host, http_port, key, timeout=1.2)
            except ClusterError:
                continue
            if ping.get("node_id") != node_id:
                continue
            return DiscoveredMain(
                host=host,
                port=http_port,
                node_id=node_id,
                computer_name=computer_name,
            )
    finally:
        sock.close()
