"""Ubicación de los datos locales de la aplicación."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path

APP_DIR_NAME = "custodio-lan"


def data_dir_for(platform_name: str, home: Path, env: Mapping[str, str]) -> Path:
    """Devuelve el directorio de datos local según la plataforma."""
    if platform_name == "win32":
        local_app_data = env.get("LOCALAPPDATA")
        base = Path(local_app_data) if local_app_data else home / "AppData" / "Local"
        return base / APP_DIR_NAME
    if platform_name == "darwin":
        return home / "Library" / "Application Support" / APP_DIR_NAME
    xdg_data_home = env.get("XDG_DATA_HOME")
    base = Path(xdg_data_home) if xdg_data_home else home / ".local" / "share"
    return base / APP_DIR_NAME


def default_data_dir() -> Path:
    """Devuelve el directorio de datos del usuario para la aplicación."""
    return data_dir_for(sys.platform, Path.home(), os.environ)


def is_unc_path(path_text: str) -> bool:
    """Indica si el texto parece una ruta de red UNC (\\\\servidor\\recurso)."""
    stripped = path_text.strip()
    return stripped.startswith("\\\\") or stripped.startswith("//")


def normalize_unc_path(path_text: str) -> str:
    """Normaliza una ruta UNC a la forma \\\\servidor\\recurso\\... sin barra final."""
    text = path_text.strip()
    if text.startswith("//") and not text.startswith("\\\\"):
        text = "\\\\" + text[2:]
    body = text[2:]
    if "/" in body:
        body = body.replace("/", "\\")
    parts = [part for part in body.split("\\") if part]
    return "\\\\" + "\\".join(parts)


def unc_share_root(path_text: str) -> str | None:
    """Devuelve \\\\servidor\\recurso de una ruta UNC, o None si no es válida."""
    if not is_unc_path(path_text):
        return None
    normalized = normalize_unc_path(path_text)
    parts = [part for part in normalized[2:].split("\\") if part]
    if len(parts) < 2:
        return None
    return f"\\\\{parts[0]}\\{parts[1]}"


def split_destination_path(path_text: str) -> tuple[str, str]:
    """Separa una ruta de destino en (ruta base, nombre de carpeta).

    Se usa para migrar configuraciones antiguas de un solo campo. Si la ruta
    UNC es solo el recurso compartido (\\\\servidor\\recurso), devuelve la base
    vacía para que el usuario elija un nombre de carpeta.
    """
    text = path_text.strip()
    if not text:
        return "", ""
    if is_unc_path(text):
        normalized = normalize_unc_path(text)
        parts = [part for part in normalized[2:].split("\\") if part]
        if len(parts) >= 3:
            return "\\\\" + "\\".join(parts[:-1]), parts[-1]
        return "", normalized
    parent, name = os.path.split(os.path.normpath(text))
    return parent, name
