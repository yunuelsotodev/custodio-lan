"""Serialización y lectura estricta de manifiestos de ejecución."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from gestor_backups.shared.file_ops import read_json, write_new_json
from gestor_backups.shared.time_utils import parse_iso, to_iso, to_utc
from gestor_backups.slices.backups.errors import ManifestError
from gestor_backups.slices.backups.models import (
    MANIFEST_SCHEMA_VERSION,
    ManifestEntry,
    ManifestSource,
    ManifestSummary,
    RunManifest,
)
from gestor_backups.slices.history.api import RunType


def manifest_to_dict(manifest: RunManifest) -> dict[str, Any]:
    return {
        "schema_version": manifest.schema_version,
        "job_id": manifest.job_id,
        "run_id": manifest.run_id,
        "run_type": manifest.run_type.value,
        "status": manifest.status,
        "started_at": to_iso(manifest.started_at),
        "finished_at": to_iso(manifest.finished_at),
        "sources": [
            {
                "source_id": source.source_id,
                "origin_path": source.origin_path,
                "destination_folder": source.destination_folder,
            }
            for source in manifest.sources
        ],
        "baseline_run_id": manifest.baseline_run_id,
        "baseline_manifest_path": manifest.baseline_manifest_path,
        "files": [
            {
                "source_id": entry.source_id,
                "origin_path": entry.origin_path,
                "relative_path": entry.relative_path,
                "size": entry.size,
                "mtime_ns": entry.mtime_ns,
                "sha256": entry.sha256,
                "destination_path": entry.destination_path,
            }
            for entry in manifest.entries
        ],
        "summary": {
            "copied_files": manifest.summary.copied_files,
            "copied_bytes": manifest.summary.copied_bytes,
            "unchanged_files": manifest.summary.unchanged_files,
            "new_files": manifest.summary.new_files,
            "modified_files": manifest.summary.modified_files,
            "skipped_links": manifest.summary.skipped_links,
        },
    }


def _require_str(mapping: dict[str, Any], key: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value:
        raise ManifestError(f"Manifiesto inválido: campo {key}")
    return value


def _require_int(mapping: dict[str, Any], key: str) -> int:
    value = mapping.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ManifestError(f"Manifiesto inválido: campo {key}")
    return value


def manifest_from_dict(data: Any) -> RunManifest:
    if not isinstance(data, dict):
        raise ManifestError("El manifiesto debe ser un objeto JSON")
    if data.get("schema_version") != MANIFEST_SCHEMA_VERSION:
        raise ManifestError("Versión de manifiesto no soportada")
    raw_sources = data.get("sources")
    raw_files = data.get("files")
    raw_summary = data.get("summary")
    if (
        not isinstance(raw_sources, list)
        or not isinstance(raw_files, list)
        or not isinstance(raw_summary, dict)
    ):
        raise ManifestError("Manifiesto inválido: listas o resumen ausentes")

    try:
        run_type = RunType(_require_str(data, "run_type"))
    except ValueError as exc:
        raise ManifestError("Manifiesto inválido: tipo de ejecución") from exc
    baseline_run_id = data.get("baseline_run_id")
    baseline_manifest_path = data.get("baseline_manifest_path")
    if baseline_run_id is not None and not isinstance(baseline_run_id, str):
        raise ManifestError("Manifiesto inválido: baseline_run_id")
    if baseline_manifest_path is not None and not isinstance(baseline_manifest_path, str):
        raise ManifestError("Manifiesto inválido: baseline_manifest_path")

    try:
        sources = tuple(
            ManifestSource(
                source_id=_require_str(item, "source_id"),
                origin_path=_require_str(item, "origin_path"),
                destination_folder=_require_str(item, "destination_folder"),
            )
            for item in raw_sources
            if isinstance(item, dict)
        )
        entries = tuple(
            ManifestEntry(
                source_id=_require_str(item, "source_id"),
                origin_path=_require_str(item, "origin_path"),
                relative_path=_require_str(item, "relative_path"),
                size=_require_int(item, "size"),
                mtime_ns=_require_int(item, "mtime_ns"),
                sha256=_require_str(item, "sha256"),
                destination_path=_require_str(item, "destination_path"),
            )
            for item in raw_files
            if isinstance(item, dict)
        )
    except ManifestError:
        raise
    if len(sources) != len(raw_sources) or len(entries) != len(raw_files):
        raise ManifestError("Manifiesto inválido: elemento con formato incorrecto")

    summary = ManifestSummary(
        copied_files=_require_int(raw_summary, "copied_files"),
        copied_bytes=_require_int(raw_summary, "copied_bytes"),
        unchanged_files=_require_int(raw_summary, "unchanged_files"),
        new_files=_require_int(raw_summary, "new_files"),
        modified_files=_require_int(raw_summary, "modified_files"),
        skipped_links=_require_int(raw_summary, "skipped_links"),
    )
    return RunManifest(
        schema_version=MANIFEST_SCHEMA_VERSION,
        job_id=_require_str(data, "job_id"),
        run_id=_require_str(data, "run_id"),
        run_type=run_type,
        status=_require_str(data, "status"),
        started_at=to_utc(parse_iso(_require_str(data, "started_at"))),
        finished_at=to_utc(parse_iso(_require_str(data, "finished_at"))),
        sources=sources,
        baseline_run_id=baseline_run_id,
        baseline_manifest_path=baseline_manifest_path,
        entries=entries,
        summary=summary,
    )


def write_manifest(path: Path, manifest: RunManifest) -> None:
    """Crea el manifiesto en modo exclusivo; nunca sobrescribe."""
    write_new_json(path, manifest_to_dict(manifest))


def load_manifest(path: Path) -> RunManifest:
    try:
        payload = read_json(path)
    except (OSError, json.JSONDecodeError) as exc:
        raise ManifestError(f"No se pudo leer el manifiesto {path}: {exc}") from exc
    try:
        return manifest_from_dict(payload)
    except (ValueError, TypeError) as exc:
        raise ManifestError(f"Manifiesto inválido en {path}: {exc}") from exc
