"""Almacén append-only del main para equipos e historial consolidado."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

from gestor_backups.shared.file_ops import append_json_line, iter_json_lines


class ClusterStore:
    """Persistencia append-only de eventos del clúster en el equipo main."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    def append(self, event: dict[str, Any]) -> None:
        append_json_line(self._path, event)

    def read_events(self) -> Iterator[dict[str, Any]]:
        return iter_json_lines(self._path)
