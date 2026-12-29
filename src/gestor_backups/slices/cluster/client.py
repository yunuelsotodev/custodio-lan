"""Cliente HTTP mínimo (stdlib) para hablar con el equipo main."""

from __future__ import annotations

import json
import logging
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from gestor_backups.slices.cluster.models import (
    DEFAULT_HISTORY_TIMEOUT_SECONDS,
    DEFAULT_REQUEST_TIMEOUT_SECONDS,
    PROTOCOL_VERSION,
    SERVICE_NAME,
    ClusterAuthError,
    ClusterConnectionError,
    ClusterProtocolError,
)

logger = logging.getLogger(__name__)
MAX_RESPONSE_BYTES = 8 * 1024 * 1024


def _base_url(host: str, port: int) -> str:
    formatted_host = f"[{host}]" if ":" in host and not host.startswith("[") else host
    return f"http://{formatted_host}:{int(port)}"


def _error_detail(exc: HTTPError) -> str:
    raw = b""
    try:
        raw = exc.read(4096)
    except Exception:
        raw = b""
    finally:
        try:
            exc.close()
        except Exception:
            pass
    if not raw:
        return f"HTTP {exc.code}"
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return f"HTTP {exc.code}"
    if isinstance(payload, dict) and isinstance(payload.get("error"), str):
        return payload["error"]
    return f"HTTP {exc.code}"


def _request_json(
    method: str,
    host: str,
    port: int,
    path: str,
    key: str,
    payload: dict[str, Any] | None = None,
    timeout: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    data = None
    headers = {"Accept": "application/json", "X-Cluster-Key": key}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    request = Request(
        f"{_base_url(host, port)}{path}", data=data, headers=headers, method=method
    )
    try:
        with urlopen(request, timeout=timeout) as response:  # noqa: S310 - URL http LAN controlada
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except HTTPError as exc:
        detail = _error_detail(exc)
        if exc.code == 401:
            raise ClusterAuthError(detail or "Clave de conexión incorrecta") from exc
        if 400 <= exc.code < 500:
            raise ClusterProtocolError(detail or f"El main rechazó la petición (HTTP {exc.code})") from exc
        raise ClusterConnectionError(detail or f"El main respondió HTTP {exc.code}") from exc
    except (URLError, OSError, TimeoutError) as exc:
        reason = getattr(exc, "reason", exc)
        raise ClusterConnectionError(
            f"No se pudo conectar con el main en {host}:{port}: {reason}"
        ) from exc
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ClusterProtocolError("La respuesta del main es demasiado grande")
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ClusterProtocolError("El main devolvió una respuesta que no es JSON válido") from exc
    if not isinstance(parsed, dict):
        raise ClusterProtocolError("El main devolvió una respuesta con formato inválido")
    return parsed


def ping_main(
    host: str,
    port: int,
    key: str,
    timeout: float = 3.0,
) -> dict[str, Any]:
    """Comprueba que el destino es un main compatible y acepta la clave."""
    response = _request_json("GET", host, port, "/api/v1/ping", key, None, timeout)
    if (
        response.get("ok") is not True
        or response.get("service") != SERVICE_NAME
        or response.get("protocol") != PROTOCOL_VERSION
        or response.get("role") != "main"
    ):
        raise ClusterProtocolError(
            "El equipo contactado no es un main compatible de Gestor de Backups"
        )
    return response


def send_heartbeat(
    host: str,
    port: int,
    key: str,
    payload: dict[str, Any],
    timeout: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    response = _request_json("POST", host, port, "/api/v1/heartbeat", key, payload, timeout)
    if response.get("ok") is not True:
        raise ClusterProtocolError("El main no confirmó el heartbeat")
    return response


def send_history(
    host: str,
    port: int,
    key: str,
    payload: dict[str, Any],
    timeout: float = DEFAULT_HISTORY_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    response = _request_json("POST", host, port, "/api/v1/history", key, payload, timeout)
    if response.get("ok") is not True:
        raise ClusterProtocolError("El main no confirmó la sincronización del historial")
    return response
