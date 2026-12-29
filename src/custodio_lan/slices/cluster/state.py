"""Estado del equipo main: equipos registrados e historial consolidado persistente."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from custodio_lan.shared.clock import Clock
from custodio_lan.shared.time_utils import parse_iso, to_iso, to_utc
from custodio_lan.slices.cluster.models import (
    PROTOCOL_VERSION,
    SERVICE_NAME,
    ClusterClientView,
    ClusterConfig,
    ClusterRole,
)
from custodio_lan.slices.cluster.protocol import (
    history_revision,
    run_fingerprint,
    run_from_dict,
    run_to_dict,
)
from custodio_lan.slices.cluster.store import ClusterStore
from custodio_lan.slices.history.api import RunRecord

logger = logging.getLogger(__name__)
MAX_HISTORY_RUNS = 5000
MAX_ALIAS_LENGTH = 60


class ClusterPayloadError(ValueError):
    """Petición de red inválida o no autorizada."""


def normalize_client_alias(alias: Any) -> str:
    """Valida y normaliza un apodo; vacío significa usar el nombre real."""
    if not isinstance(alias, str):
        raise ClusterPayloadError("El apodo debe ser texto")
    cleaned = alias.strip()
    if len(cleaned) > MAX_ALIAS_LENGTH:
        raise ClusterPayloadError(
            f"El apodo no puede superar {MAX_ALIAS_LENGTH} caracteres"
        )
    if any(ord(character) < 32 or ord(character) == 127 for character in cleaned):
        raise ClusterPayloadError("El apodo contiene caracteres no permitidos")
    return cleaned


def _require_text(value: Any, field: str, max_length: int = 128) -> str:
    if not isinstance(value, str):
        raise ClusterPayloadError(f"Campo {field} inválido")
    text = value.strip()
    if not text:
        raise ClusterPayloadError(f"Campo {field} vacío")
    if len(text) > max_length:
        raise ClusterPayloadError(f"Campo {field} demasiado largo")
    return text


@dataclass
class _ClientEntry:
    node_id: str
    computer_name: str
    username: str
    first_seen_at: datetime
    online: bool = False
    running: bool = False
    last_seen_at: datetime | None = None
    last_ip: str | None = None
    history_revision: str | None = None


class ClusterMainState:
    """Lógica del main: heartbeats, presencia e historial remoto append-only."""

    def __init__(self, config: ClusterConfig, store: ClusterStore, clock: Clock) -> None:
        if config.role is not ClusterRole.MAIN:
            raise ValueError("ClusterMainState requiere un ClusterConfig con rol main")
        self._config = config
        self._store = store
        self._clock = clock
        self._lock = threading.RLock()
        self._clients: dict[str, _ClientEntry] = {}
        self._aliases: dict[str, str] = {}
        self._remote_runs: dict[tuple[str, str], RunRecord] = {}
        self._remote_fingerprints: dict[tuple[str, str], str] = {}
        self._load_events()

    # ------------------------------------------------------------------
    # Carga append-only
    # ------------------------------------------------------------------
    def _load_events(self) -> None:
        for event in self._store.read_events():
            kind = event.get("event")
            try:
                if kind == "client_info":
                    node_id = _require_text(event.get("node_id"), "node_id", 64)
                    computer_name = _require_text(event.get("computer_name"), "computer_name")
                    username = _require_text(event.get("username"), "username")
                    at_raw = event.get("at")
                    at = (
                        to_utc(parse_iso(at_raw))
                        if isinstance(at_raw, str)
                        else self._clock.now_utc()
                    )
                    entry = self._clients.get(node_id)
                    if entry is None:
                        entry = _ClientEntry(
                            node_id=node_id,
                            computer_name=computer_name,
                            username=username,
                            first_seen_at=at,
                        )
                        self._clients[node_id] = entry
                    else:
                        entry.computer_name = computer_name
                        entry.username = username
                elif kind == "client_online":
                    node_id = _require_text(event.get("node_id"), "node_id", 64)
                    at = to_utc(parse_iso(_require_text(event.get("at"), "at", 64)))
                    entry = self._clients.get(node_id)
                    if entry is not None:
                        entry.online = True
                        entry.last_seen_at = at
                        ip = event.get("ip")
                        entry.last_ip = ip if isinstance(ip, str) else None
                elif kind == "client_offline":
                    node_id = _require_text(event.get("node_id"), "node_id", 64)
                    at = to_utc(parse_iso(_require_text(event.get("at"), "at", 64)))
                    raw_last_seen = event.get("last_seen_at")
                    last_seen = (
                        to_utc(parse_iso(raw_last_seen))
                        if isinstance(raw_last_seen, str)
                        else at
                    )
                    entry = self._clients.get(node_id)
                    if entry is not None:
                        entry.online = False
                        entry.last_seen_at = last_seen
                elif kind == "client_alias":
                    node_id = _require_text(event.get("node_id"), "node_id", 64)
                    alias_raw = event.get("alias")
                    if alias_raw is None:
                        alias_raw = ""
                    cleaned = normalize_client_alias(alias_raw)
                    if cleaned:
                        self._aliases[node_id] = cleaned
                    else:
                        self._aliases.pop(node_id, None)
                elif kind == "remote_run":
                    node_id = _require_text(event.get("node_id"), "node_id", 64)
                    record = run_from_dict(event.get("run"))
                    key = (node_id, record.run_id)
                    self._remote_runs[key] = record
                    self._remote_fingerprints[key] = run_fingerprint(record)
            except (ClusterPayloadError, ValueError, TypeError, KeyError) as exc:
                logger.warning("Evento de clúster inválido (%s); se ignora: %s", kind, exc)
        # Tras reiniciar el main ningún cliente está conectado hasta su próximo heartbeat.
        for entry in self._clients.values():
            entry.online = False
            entry.running = False
            entry.history_revision = None

    # ------------------------------------------------------------------
    # Presencia
    # ------------------------------------------------------------------
    def _refresh_presence_locked(self, now: datetime) -> None:
        for entry in self._clients.values():
            if not entry.online or entry.last_seen_at is None:
                continue
            elapsed = (now - entry.last_seen_at).total_seconds()
            if elapsed > self._config.offline_after_seconds:
                entry.online = False
                entry.running = False
                try:
                    self._store.append(
                        {
                            "event": "client_offline",
                            "node_id": entry.node_id,
                            "at": to_iso(now),
                            "last_seen_at": to_iso(entry.last_seen_at),
                        }
                    )
                except OSError:
                    logger.exception(
                        "No se pudo registrar la desconexión del cliente %s", entry.node_id
                    )

    def ping_response(self) -> dict[str, Any]:
        return {
            "ok": True,
            "service": SERVICE_NAME,
            "protocol": PROTOCOL_VERSION,
            "role": ClusterRole.MAIN.value,
            "node_id": self._config.node_id,
            "computer_name": self._config.computer_name,
            "username": self._config.username,
        }

    # ------------------------------------------------------------------
    # Heartbeat e historial
    # ------------------------------------------------------------------
    def handle_heartbeat(self, payload: Any, client_ip: str) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ClusterPayloadError("El heartbeat debe ser un objeto JSON")
        node_id = _require_text(payload.get("node_id"), "node_id", 64)
        if node_id == self._config.node_id:
            raise ClusterPayloadError("El node_id del cliente coincide con el del main")
        computer_name = _require_text(payload.get("computer_name"), "computer_name")
        username = _require_text(payload.get("username"), "username")
        history_rev = _require_text(payload.get("history_revision"), "history_revision", 128)
        running = payload.get("running", False)
        if not isinstance(running, bool):
            raise ClusterPayloadError("Campo running inválido")

        now = self._clock.now_utc()
        with self._lock:
            self._refresh_presence_locked(now)
            entry = self._clients.get(node_id)
            if entry is None:
                self._store.append(
                    {
                        "event": "client_info",
                        "node_id": node_id,
                        "computer_name": computer_name,
                        "username": username,
                        "first_seen_at": to_iso(now),
                        "at": to_iso(now),
                    }
                )
                self._store.append(
                    {
                        "event": "client_online",
                        "node_id": node_id,
                        "at": to_iso(now),
                        "ip": client_ip,
                    }
                )
                entry = _ClientEntry(
                    node_id=node_id,
                    computer_name=computer_name,
                    username=username,
                    first_seen_at=now,
                    online=True,
                    running=running,
                    last_seen_at=now,
                    last_ip=client_ip,
                )
                self._clients[node_id] = entry
            else:
                if entry.computer_name != computer_name or entry.username != username:
                    self._store.append(
                        {
                            "event": "client_info",
                            "node_id": node_id,
                            "computer_name": computer_name,
                            "username": username,
                            "first_seen_at": to_iso(entry.first_seen_at),
                            "at": to_iso(now),
                        }
                    )
                    entry.computer_name = computer_name
                    entry.username = username
                was_online = entry.online
                if not was_online:
                    self._store.append(
                        {
                            "event": "client_online",
                            "node_id": node_id,
                            "at": to_iso(now),
                            "ip": client_ip,
                        }
                    )
                entry.online = True
                entry.last_seen_at = now
                entry.last_ip = client_ip
                entry.running = running

            need_history = entry.history_revision != history_rev
            return {
                "ok": True,
                "service": SERVICE_NAME,
                "protocol": PROTOCOL_VERSION,
                "need_history": need_history,
                "server_time": to_iso(now),
                "node_id": self._config.node_id,
                "computer_name": self._config.computer_name,
                "username": self._config.username,
            }

    def handle_history(self, payload: Any) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ClusterPayloadError("El historial debe ser un objeto JSON")
        node_id = _require_text(payload.get("node_id"), "node_id", 64)
        if node_id == self._config.node_id:
            raise ClusterPayloadError("El node_id del cliente coincide con el del main")
        raw_runs = payload.get("runs")
        if not isinstance(raw_runs, list):
            raise ClusterPayloadError("Campo runs inválido")
        if len(raw_runs) > MAX_HISTORY_RUNS:
            raise ClusterPayloadError("Demasiadas ejecuciones en un solo envío")
        parsed_runs: list[RunRecord] = []
        for item in raw_runs:
            try:
                parsed_runs.append(run_from_dict(item))
            except ValueError as exc:
                raise ClusterPayloadError(str(exc)) from exc
        computed_revision = history_revision(parsed_runs)
        claimed_revision = payload.get("history_revision")
        if claimed_revision is not None and claimed_revision != computed_revision:
            raise ClusterPayloadError("history_revision no coincide con las ejecuciones enviadas")

        now = self._clock.now_utc()
        with self._lock:
            entry = self._clients.get(node_id)
            if entry is None:
                raise ClusterPayloadError(
                    "Cliente no registrado; envía un heartbeat antes del historial"
                )
            records_by_id = {record.run_id: record for record in parsed_runs}
            accepted = 0
            for record in records_by_id.values():
                key = (node_id, record.run_id)
                fingerprint = run_fingerprint(record)
                if self._remote_fingerprints.get(key) == fingerprint:
                    continue
                self._store.append(
                    {
                        "event": "remote_run",
                        "node_id": node_id,
                        "received_at": to_iso(now),
                        "run": run_to_dict(record),
                    }
                )
                self._remote_runs[key] = record
                self._remote_fingerprints[key] = fingerprint
                accepted += 1
            entry.history_revision = computed_revision
            return {
                "ok": True,
                "accepted": accepted,
                "total_runs": len(records_by_id),
                "history_revision": computed_revision,
                "server_time": to_iso(now),
            }

    # ------------------------------------------------------------------
    # Consultas para la interfaz del main
    # ------------------------------------------------------------------
    def list_clients(self, self_running: bool) -> list[ClusterClientView]:
        now = self._clock.now_utc()
        with self._lock:
            self._refresh_presence_locked(now)
            views = [
                ClusterClientView(
                    node_id=self._config.node_id,
                    computer_name=self._config.computer_name,
                    username=self._config.username,
                    is_self=True,
                    online=True,
                    running=self_running,
                    last_seen_at=now,
                    last_ip=None,
                    alias=self._aliases.get(self._config.node_id),
                )
            ]
            entries = sorted(
                self._clients.values(),
                key=lambda item: (item.computer_name.casefold(), item.username.casefold()),
            )
            for entry in entries:
                views.append(
                    ClusterClientView(
                        node_id=entry.node_id,
                        computer_name=entry.computer_name,
                        username=entry.username,
                        is_self=False,
                        online=entry.online,
                        running=entry.running,
                        last_seen_at=entry.last_seen_at,
                        last_ip=entry.last_ip,
                        alias=self._aliases.get(entry.node_id),
                    )
                )
            return views

    def set_alias(self, node_id: str, alias: str) -> str:
        """Asigna, cambia o quita (alias vacío) el apodo de un equipo del main.

        Cada cambio se añade al log append-only como evento `client_alias`; los
        eventos anteriores nunca se modifican ni se eliminan.
        """
        if not isinstance(node_id, str) or not node_id.strip():
            raise ClusterPayloadError("Equipo inválido para el apodo")
        cleaned = normalize_client_alias(alias)
        now = self._clock.now_utc()
        with self._lock:
            if node_id != self._config.node_id and node_id not in self._clients:
                raise ClusterPayloadError(f"Equipo desconocido: {node_id}")
            current = self._aliases.get(node_id, "")
            if cleaned == current:
                return cleaned
            self._store.append(
                {
                    "event": "client_alias",
                    "node_id": node_id,
                    "alias": cleaned,
                    "at": to_iso(now),
                }
            )
            if cleaned:
                self._aliases[node_id] = cleaned
            else:
                self._aliases.pop(node_id, None)
            return cleaned

    def alias_for(self, node_id: str) -> str | None:
        with self._lock:
            return self._aliases.get(node_id)

    def list_aliases(self) -> dict[str, str]:
        with self._lock:
            return dict(self._aliases)

    def remote_runs(self) -> list[tuple[str, RunRecord]]:
        with self._lock:
            return [
                (node_id, record)
                for (node_id, _run_id), record in self._remote_runs.items()
            ]

    def client_directory(self) -> dict[str, tuple[str, str]]:
        with self._lock:
            return {
                node_id: (entry.computer_name, entry.username)
                for node_id, entry in self._clients.items()
            }
