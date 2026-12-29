"""Lanzador del desinstalador externo de custodio-lan (Windows y macOS).

Este slice no borra nada: copia el desinstalador de la plataforma a una
carpeta temporal y lo ejecuta. La eliminación de los componentes instalados
ocurre únicamente en `custodio-lan-uninstall.cmd` (Windows) o
`custodio-lan-uninstall.command` (macOS), con confirmación previa del usuario,
y nunca toca la configuración, el historial, los logs ni los respaldos del NAS.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

from custodio_lan.shared.errors import AppError
from custodio_lan.shared.file_ops import write_new_text

UNINSTALLER_FILENAME = "custodio-lan-uninstall.cmd"
MACOS_UNINSTALLER_FILENAME = "custodio-lan-uninstall.command"

PopenCallable = Callable[..., Any]


class UninstallError(AppError):
    """No se pudo preparar o iniciar el desinstalador."""


class UninstallLauncher:
    """Copia el desinstalador a TEMP y lo lanza fuera de la carpeta del programa."""

    def __init__(
        self,
        project_root: Path,
        startfile: Callable[[str], object] | None = None,
        popen: PopenCallable | None = None,
        platform_name: str | None = None,
        temp_dir: Path | None = None,
    ) -> None:
        self._project_root = project_root
        self._startfile = startfile
        self._popen = popen
        self._platform_name = platform_name
        self._temp_dir = temp_dir

    @property
    def project_root(self) -> Path:
        return self._project_root

    def _read_script(self, filename: str) -> str:
        script = self._project_root / filename
        if not script.is_file():
            raise UninstallError(f"No se encontró el desinstalador: {script}")
        try:
            return script.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise UninstallError(f"No se pudo leer el desinstalador: {exc}") from exc

    def _write_temp(self, filename: str, content: str) -> Path:
        temp_dir = self._temp_dir or Path(tempfile.gettempdir())
        suffix = Path(filename).suffix
        temp_path = temp_dir / f"custodio-lan-uninstall-{os.getpid()}-{uuid4().hex[:8]}{suffix}"
        try:
            write_new_text(temp_path, content)
        except OSError as exc:
            raise UninstallError(
                f"No se pudo preparar el desinstalador temporal: {exc}"
            ) from exc
        return temp_path

    def launch(self) -> Path:
        """Copia el script a TEMP y lo inicia; devuelve la ruta temporal creada."""
        platform_name = self._platform_name or sys.platform
        if platform_name == "darwin":
            return self._launch_macos()
        return self._launch_windows()

    def _launch_windows(self) -> Path:
        start = self._startfile or getattr(os, "startfile", None)
        if start is None:
            raise UninstallError(
                "La desinstalación automática solo está disponible en Windows y macOS"
            )
        script_content = self._read_script(UNINSTALLER_FILENAME)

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
        temp_path = self._write_temp(UNINSTALLER_FILENAME, header + script_content)
        try:
            start(str(temp_path))
        except OSError as exc:
            raise UninstallError(f"No se pudo iniciar el desinstalador: {exc}") from exc
        return temp_path

    def _launch_macos(self) -> Path:
        script_content = self._read_script(MACOS_UNINSTALLER_FILENAME)
        temp_path = self._write_temp(MACOS_UNINSTALLER_FILENAME, script_content)
        launcher = self._popen or subprocess.Popen
        try:
            launcher(
                [
                    "/bin/bash",
                    str(temp_path),
                    str(self._project_root.resolve()),
                    str(os.getpid()),
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
        except OSError as exc:
            raise UninstallError(f"No se pudo iniciar el desinstalador: {exc}") from exc
        return temp_path
