"""Registro del inicio automático con Windows (solo valor propio de la app).

Desactivar el inicio automático elimina únicamente el valor `GestorBackups`
que la propia aplicación creó en HKCU\\...\\Run. Nunca toca archivos, respaldos
ni datos del usuario.
"""

from __future__ import annotations

import sys
from pathlib import PurePath
from typing import Protocol

from gestor_backups.shared.errors import AppError

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "GestorBackups"


class AutostartError(AppError):
    """No se pudo consultar o modificar el inicio automático."""


class AutostartController(Protocol):
    def is_enabled(self) -> bool:
        """Indica si la aplicación está registrada para iniciar con Windows."""

    def set_enabled(self, enabled: bool, command: str) -> None:
        """Activa o desactiva el inicio automático con el comando dado."""


def build_autostart_command(python_executable: PurePath, launcher_script: PurePath) -> str:
    """Construye el comando para iniciar la app sin ventana de consola."""
    executable = python_executable
    if executable.name.lower() == "python.exe":
        executable = executable.with_name("pythonw.exe")
    return f'"{executable}" "{launcher_script}"'


class WindowsAutostart:
    """Inicio automático mediante el valor Run del usuario actual."""

    def is_enabled(self) -> bool:
        if sys.platform != "win32":
            return False
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_QUERY_VALUE
            ) as key:
                value, _ = winreg.QueryValueEx(key, VALUE_NAME)
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise AutostartError(f"No se pudo consultar el inicio automático: {exc}") from exc
        return isinstance(value, str) and bool(value.strip())

    def set_enabled(self, enabled: bool, command: str) -> None:
        if sys.platform != "win32":
            raise AutostartError("El inicio automático solo está disponible en Windows")
        import winreg

        if enabled:
            if not command.strip():
                raise AutostartError("El comando de inicio automático está vacío")
            try:
                with winreg.CreateKeyEx(
                    winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE
                ) as key:
                    winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, command)
            except OSError as exc:
                raise AutostartError(
                    f"No se pudo activar el inicio automático: {exc}"
                ) from exc
            return
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE
            ) as key:
                winreg.DeleteValue(key, VALUE_NAME)
        except FileNotFoundError:
            return
        except OSError as exc:
            raise AutostartError(
                f"No se pudo desactivar el inicio automático: {exc}"
            ) from exc


class NoopAutostart:
    """Implementación inactiva para sistemas que no son Windows."""

    def is_enabled(self) -> bool:
        return False

    def set_enabled(self, enabled: bool, command: str) -> None:
        return None
