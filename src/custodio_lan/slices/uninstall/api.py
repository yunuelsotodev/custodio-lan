"""Lanzador del desinstalador externo de custodio-lan.

Este slice no borra nada: copia `custodio-lan-uninstall.cmd` a una carpeta
temporal y lo ejecuta. La eliminación de los componentes instalados ocurre
únicamente en ese script, con confirmación previa del usuario, y nunca toca la
configuración, el historial, los logs ni los respaldos del NAS.
"""

from __future__ import annotations

import os
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

from custodio_lan.shared.errors import AppError
from custodio_lan.shared.file_ops import write_new_text

UNINSTALLER_FILENAME = "custodio-lan-uninstall.cmd"


class UninstallError(AppError):
    """No se pudo preparar o iniciar el desinstalador."""


class UninstallLauncher:
    """Copia el desinstalador a TEMP y lo lanza fuera de la carpeta del programa."""

    def __init__(
        self,
        project_root: Path,
        startfile: Callable[[str], object] | None = None,
        temp_dir: Path | None = None,
    ) -> None:
        self._project_root = project_root
        self._startfile = startfile
        self._temp_dir = temp_dir

    @property
    def project_root(self) -> Path:
        return self._project_root

    def launch(self) -> Path:
        """Copia el script a TEMP y lo inicia; devuelve la ruta temporal creada."""
        start = self._startfile or getattr(os, "startfile", None)
        if start is None:
            raise UninstallError(
                "La desinstalación automática solo está disponible en Windows"
            )
        script = self._project_root / UNINSTALLER_FILENAME
        if not script.is_file():
            raise UninstallError(f"No se encontró el desinstalador: {script}")
        try:
            script_content = script.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise UninstallError(f"No se pudo leer el desinstalador: {exc}") from exc

        # La elevación de Windows (UAC) no conserva variables de entorno
        # modificadas por el proceso padre. Por eso la ruta del programa y el
        # PID se escriben directamente en la cabecera de la copia temporal:
        # así la copia elevada siempre sabe qué carpeta debe eliminar.
        root_for_batch = str(self._project_root.resolve()).replace("%", "%%")
        header = (
            "@echo off\r\n"
            "setlocal EnableExtensions\r\n"
            f'set "CUSTODIO_UNINSTALL_ROOT={root_for_batch}"\r\n'
            f'set "CUSTODIO_UNINSTALL_PID={os.getpid()}"\r\n'
            'set "CUSTODIO_UNINSTALL_TEMP=1"\r\n'
        )
        temp_dir = self._temp_dir or Path(tempfile.gettempdir())
        temp_path = temp_dir / f"custodio-lan-uninstall-{os.getpid()}-{uuid4().hex[:8]}.cmd"
        try:
            write_new_text(temp_path, header + script_content)
        except OSError as exc:
            raise UninstallError(
                f"No se pudo preparar el desinstalador temporal: {exc}"
            ) from exc

        try:
            start(str(temp_path))
        except OSError as exc:
            raise UninstallError(f"No se pudo iniciar el desinstalador: {exc}") from exc
        return temp_path
