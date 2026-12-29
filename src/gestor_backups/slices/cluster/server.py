"""Servidor HTTP del equipo main (stdlib, solo LAN)."""

from __future__ import annotations

import hmac
import json
import logging
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from gestor_backups.slices.cluster.models import ClusterConfig
from gestor_backups.slices.cluster.state import ClusterMainState, ClusterPayloadError

logger = logging.getLogger(__name__)
MAX_BODY_BYTES = 8 * 1024 * 1024
_ROUTES = {
    "/api/v1/ping": "GET",
    "/api/v1/heartbeat": "POST",
    "/api/v1/history": "POST",
}


class _HttpError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class ClusterHttpServer(ThreadingHTTPServer):
    """Servidor HTTP multihilo ligero para heartbeats e historial."""

    daemon_threads = True
    # En Windows se evita SO_REUSEADDR para que un puerto ocupado falle al instante.
    allow_reuse_address = sys.platform != "win32"

    def __init__(
        self,
        server_address: tuple[str, int],
        config: ClusterConfig,
        state: ClusterMainState,
    ) -> None:
        self.cluster_config = config
        self.main_state = state
        super().__init__(server_address, _ClusterRequestHandler)


class _ClusterRequestHandler(BaseHTTPRequestHandler):
    server: ClusterHttpServer
    protocol_version = "HTTP/1.0"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        logger.debug("HTTP clúster: " + format, *args)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            logger.debug("Conexión del clúster cerrada antes de enviar la respuesta")

    def _check_auth(self) -> bool:
        provided = self.headers.get("X-Cluster-Key")
        expected = self.server.cluster_config.key
        if not isinstance(provided, str) or not hmac.compare_digest(
            provided.encode("utf-8"), expected.encode("utf-8")
        ):
            self._send_json(401, {"ok": False, "error": "Clave de conexión incorrecta"})
            return False
        return True

    def _read_json(self) -> Any:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise _HttpError(411, "Falta Content-Length")
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise _HttpError(400, "Content-Length inválido") from exc
        if length < 0:
            raise _HttpError(400, "Content-Length inválido")
        if length > MAX_BODY_BYTES:
            raise _HttpError(413, "Cuerpo de la petición demasiado grande")
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise _HttpError(400, "Cuerpo de la petición incompleto")
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise _HttpError(400, "JSON inválido") from exc

    def _dispatch(self, method: str) -> None:
        path = self.path.split("?", 1)[0]
        if not self._check_auth():
            return
        expected_method = _ROUTES.get(path)
        if expected_method is None:
            self._send_json(404, {"ok": False, "error": "Ruta no encontrada"})
            return
        if expected_method != method:
            self._send_json(405, {"ok": False, "error": "Método no permitido"})
            return
        state = self.server.main_state
        try:
            if path == "/api/v1/ping":
                response = state.ping_response()
            elif path == "/api/v1/heartbeat":
                response = state.handle_heartbeat(self._read_json(), self.client_address[0])
            else:
                response = state.handle_history(self._read_json())
        except _HttpError as exc:
            self._send_json(exc.status, {"ok": False, "error": exc.message})
            return
        except ClusterPayloadError as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
            return
        except OSError:
            logger.exception("Error de E/S en el servidor del clúster")
            self._send_json(500, {"ok": False, "error": "Error interno del main"})
            return
        except Exception:
            logger.exception("Error interno en el servidor del clúster")
            self._send_json(500, {"ok": False, "error": "Error interno del main"})
            return
        self._send_json(200, response)

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")
