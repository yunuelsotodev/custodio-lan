"""Repositorio de configuración versionada y append-only."""

from __future__ import annotations

import json
import re
from pathlib import Path

from gestor_backups.shared.file_ops import read_json, write_new_json
from gestor_backups.slices.settings.models import AppSettings, SettingsError

_FILE_PATTERN = re.compile(r"^config-v(\d{4,})\.json$")


class VersionedConfigRepository:
    """Guarda cada cambio de configuración en un archivo nuevo.

    Nunca sobrescribe ni elimina versiones anteriores.
    """

    def __init__(self, directory: Path) -> None:
        self._directory = directory

    def _versions(self) -> list[tuple[int, Path]]:
        if not self._directory.is_dir():
            return []
        versions: list[tuple[int, Path]] = []
        for entry in self._directory.iterdir():
            match = _FILE_PATTERN.match(entry.name)
            if match and entry.is_file():
                versions.append((int(match.group(1)), entry))
        versions.sort(key=lambda item: item[0])
        return versions

    def load_latest(self) -> tuple[int, AppSettings] | None:
        versions = self._versions()
        if not versions:
            return None
        version, path = versions[-1]
        try:
            payload = read_json(path)
        except (OSError, json.JSONDecodeError) as exc:
            raise SettingsError(f"No se pudo leer la configuración {path.name}: {exc}") from exc
        if not isinstance(payload, dict):
            raise SettingsError(f"La configuración {path.name} no tiene el formato esperado")
        stored_version = payload.get("config_version")
        if stored_version != version:
            raise SettingsError(f"La versión de {path.name} no coincide con su nombre")
        return version, AppSettings.from_dict(payload.get("settings"))

    def save_new(self, settings: AppSettings) -> int:
        versions = self._versions()
        version = (versions[-1][0] if versions else 0) + 1
        while True:
            path = self._directory / f"config-v{version:04d}.json"
            payload = {
                "config_version": version,
                "settings": settings.to_dict(),
            }
            try:
                write_new_json(path, payload)
                return version
            except FileExistsError:
                # Otra escritura ganó la carrera; se elige la siguiente versión.
                version += 1
