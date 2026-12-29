"""Configuración de logging append-only, sin rotación ni borrado."""

from __future__ import annotations

import logging
from pathlib import Path


def configure_logging(log_path: Path, level: int = logging.INFO) -> None:
    """Añade un handler de archivo UTF-8 en modo append al logger raíz."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(level)
    for existing in root.handlers:
        if getattr(existing, "_gestor_backups_handler", False):
            return
    handler = logging.FileHandler(log_path, mode="a", encoding="utf-8")
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    setattr(handler, "_gestor_backups_handler", True)
    root.addHandler(handler)
