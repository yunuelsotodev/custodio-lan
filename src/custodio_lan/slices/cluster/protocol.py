"""Serialización, huellas y utilidades del protocolo del clúster."""

from __future__ import annotations

import hashlib
import json
import secrets
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from custodio_lan.shared.time_utils import parse_iso, to_iso, to_utc
from custodio_lan.slices.cluster.models import (
    PROTOCOL_VERSION,
    SERVICE_NAME,
)
from custodio_lan.slices.history.api import (
    FileFailure,
    NotificationStatus,
    RunRecord,
    RunStatus,
    RunType,
    StartReason,
)


def key_fingerprint(key: str) -> str:
    """Huella corta de la clave para que el descubrimiento no revele la clave."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def generate_cluster_key() -> str:
    """Genera una clave de conexión legible de 64 bits (cuatro grupos hexadecimales)."""
    return "-".join(secrets.token_hex(2).upper() for _ in range(4))


def canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _optional_iso(moment: datetime | None) -> str | None:
    return to_iso(moment) if moment is not None else None


def run_to_dict(record: RunRecord) -> dict[str, Any]:
    """Serializa una ejecución completa para enviarla por la LAN."""
    return {
        "run_id": record.run_id,
        "job_id": record.job_id,
        "run_type": record.run_type.value,
        "started_at": to_iso(record.started_at),
        "finished_at": _optional_iso(record.finished_at),
        "status": record.status.value,
        "start_reason": record.start_reason.value,
        "reason_detail": record.reason_detail,
        "scheduled_for": _optional_iso(record.scheduled_for),
        "destination_root": record.destination_root,
        "source_paths": list(record.source_paths),
        "files_copied": record.files_copied,
        "files_unchanged": record.files_unchanged,
        "bytes_copied": record.bytes_copied,
        "run_dir": record.run_dir,
        "manifest_path": record.manifest_path,
        "error_type": record.error_type,
        "error_message": record.error_message,
        "notification_status": (
            record.notification_status.value if record.notification_status is not None else None
        ),
        "notification_error": record.notification_error,
        "recovered": record.recovered,
        "files_failed": record.files_failed,
        "failed_files": [
            {
                "source_path": failure.source_path,
                "relative_path": failure.relative_path,
                "error_type": failure.error_type,
                "error_message": failure.error_message,
            }
            for failure in record.failed_files
        ],
    }


def _require_str(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str):
        raise ValueError(f"campo {key} inválido")
    return value


def _require_nonempty_str(data: dict[str, Any], key: str) -> str:
    value = _require_str(data, key)
    if not value:
        raise ValueError(f"campo {key} vacío")
    return value


def _optional_str(data: dict[str, Any], key: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"campo {key} inválido")
    return value


def _require_int(data: dict[str, Any], key: str) -> int:
    value = data.get(key, 0)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"campo {key} inválido")
    return value


def _require_bool(data: dict[str, Any], key: str) -> bool:
    value = data.get(key, False)
    if not isinstance(value, bool):
        raise ValueError(f"campo {key} inválido")
    return value


def _optional_datetime(data: dict[str, Any], key: str) -> datetime | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"campo {key} inválido")
    parsed = parse_iso(value)
    return parsed if key == "scheduled_for" else to_utc(parsed)


def run_from_dict(data: Any) -> RunRecord:
    """Reconstruye y valida una ejecución recibida por la red."""
    if not isinstance(data, dict):
        raise ValueError("La ejecución debe ser un objeto")
    try:
        run_type = RunType(_require_nonempty_str(data, "run_type"))
        status = RunStatus(_require_nonempty_str(data, "status"))
        start_reason = StartReason(_require_nonempty_str(data, "start_reason"))
        notification_raw = data.get("notification_status")
        if notification_raw is None:
            notification_status = None
        elif isinstance(notification_raw, str):
            notification_status = NotificationStatus(notification_raw)
        else:
            raise ValueError("notification_status inválido")
        raw_sources = data.get("source_paths", [])
        if not isinstance(raw_sources, list) or not all(isinstance(item, str) for item in raw_sources):
            raise ValueError("source_paths inválido")
        raw_failed = data.get("failed_files", [])
        if not isinstance(raw_failed, list):
            raise ValueError("failed_files inválido")
        failed_files: list[FileFailure] = []
        for item in raw_failed:
            if not isinstance(item, dict):
                raise ValueError("failed_files inválido")
            fields = [
                item.get(key)
                for key in ("source_path", "relative_path", "error_type", "error_message")
            ]
            if not all(isinstance(value, str) for value in fields):
                raise ValueError("failed_files inválido")
            failed_files.append(
                FileFailure(
                    source_path=fields[0],
                    relative_path=fields[1],
                    error_type=fields[2],
                    error_message=fields[3],
                )
            )
        started_at = parse_iso(_require_nonempty_str(data, "started_at"))
        return RunRecord(
            run_id=_require_nonempty_str(data, "run_id"),
            job_id=_require_nonempty_str(data, "job_id"),
            run_type=run_type,
            started_at=to_utc(started_at),
            finished_at=_optional_datetime(data, "finished_at"),
            status=status,
            start_reason=start_reason,
            reason_detail=_require_str(data, "reason_detail"),
            scheduled_for=_optional_datetime(data, "scheduled_for"),
            destination_root=_require_str(data, "destination_root"),
            source_paths=tuple(raw_sources),
            files_copied=_require_int(data, "files_copied"),
            files_unchanged=_require_int(data, "files_unchanged"),
            bytes_copied=_require_int(data, "bytes_copied"),
            run_dir=_optional_str(data, "run_dir"),
            manifest_path=_optional_str(data, "manifest_path"),
            error_type=_optional_str(data, "error_type"),
            error_message=_optional_str(data, "error_message"),
            notification_status=notification_status,
            notification_error=_optional_str(data, "notification_error"),
            recovered=_require_bool(data, "recovered"),
            files_failed=_require_int(data, "files_failed"),
            failed_files=tuple(failed_files),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise ValueError(f"Ejecución inválida: {exc}") from exc


def run_fingerprint(record: RunRecord) -> str:
    return hashlib.sha256(canonical_json(run_to_dict(record)).encode("utf-8")).hexdigest()


def history_revision(runs: Sequence[RunRecord]) -> str:
    """Revisión estable del historial local para sincronización incremental."""
    payload = [run_to_dict(run) for run in runs]
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()[:24]


def protocol_hello_fields() -> dict[str, Any]:
    return {"service": SERVICE_NAME, "protocol": PROTOCOL_VERSION}
