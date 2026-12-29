"""Operaciones de archivo seguras y reutilizables.

Regla del proyecto: este módulo nunca borra, trunca ni sobrescribe archivos
existentes. Todo archivo nuevo se crea en modo exclusivo; los archivos de
estado solo se amplían en modo append; el único renombrado permitido finaliza
un `.partial` propio hacia un destino que no exista.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def ensure_directory(path: Path) -> Path:
    """Crea la carpeta (y sus padres) si no existe."""
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_new_text(path: Path, text: str) -> None:
    """Crea un archivo nuevo en modo exclusivo y lo sincroniza a disco."""
    ensure_directory(path.parent)
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())


def write_new_json(path: Path, payload: Any) -> None:
    """Crea un archivo JSON nuevo en modo exclusivo."""
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    write_new_text(path, serialized)


def append_line(path: Path, line: str) -> None:
    """Añade una línea al final de un archivo append-only existente o nuevo."""
    ensure_directory(path.parent)
    normalized = line if line.endswith("\n") else line + "\n"
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(normalized)
        handle.flush()
        os.fsync(handle.fileno())


def append_json_line(path: Path, payload: Any) -> None:
    """Añade un objeto JSON como una línea nueva."""
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    append_line(path, serialized)


def read_json(path: Path) -> Any:
    """Lee un archivo JSON completo."""
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def iter_json_lines(path: Path) -> Iterator[dict[str, Any]]:
    """Itera objetos JSON por línea, ignorando líneas corruptas o incompletas."""
    if not path.exists():
        return
    with path.open("r", encoding="utf-8") as handle:
        for number, raw_line in enumerate(handle, start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                item = json.loads(stripped)
            except json.JSONDecodeError:
                logger.warning("Línea JSON inválida en %s (línea %d); se ignora", path, number)
                continue
            if isinstance(item, dict):
                yield item
            else:
                logger.warning("Línea JSON no es un objeto en %s (línea %d); se ignora", path, number)


def finalize_partial(partial: Path, final: Path) -> None:
    """Finaliza un `.partial` propio hacia un destino que no exista.

    Es el único lugar de `src/` autorizado a renombrar. Nunca reemplaza un
    archivo existente.
    """
    if not partial.is_file():
        raise FileNotFoundError(f"No existe el archivo parcial: {partial}")
    if final.exists():
        raise FileExistsError(f"El destino ya existe y no se sobrescribe: {final}")
    os.rename(partial, final)


def create_unique_directory(parent: Path, base_name: str) -> Path:
    """Crea una carpeta nueva con sufijo numérico si el nombre ya existe."""
    ensure_directory(parent)
    counter = 1
    while True:
        name = base_name if counter == 1 else f"{base_name}_{counter}"
        candidate = parent / name
        try:
            candidate.mkdir(exist_ok=False)
        except FileExistsError:
            counter += 1
            continue
        return candidate
