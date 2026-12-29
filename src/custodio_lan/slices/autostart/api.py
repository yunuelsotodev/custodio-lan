"""Registro del inicio automático con Windows (solo valor propio de la app).

Desactivar el inicio automático elimina únicamente el valor `custodio-lan`
que la propia aplicación creó en HKCU\\...\\Run. Nunca toca archivos, respaldos
ni datos del usuario.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path, PurePath
from typing import Protocol
from xml.sax.saxutils import escape

from custodio_lan.shared.errors import AppError

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "custodio-lan"
MACOS_LAUNCH_AGENT_LABEL = "com.custodiolan.app"


def default_macos_launch_agent_path() -> Path:
    """Ruta del LaunchAgent propio del usuario en macOS."""
    return (
        Path.home()
        / "Library"
        / "LaunchAgents"
        / f"{MACOS_LAUNCH_AGENT_LABEL}.plist"
    )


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


class MacAutostart:
    """Inicio automático en macOS mediante un LaunchAgent propio del usuario.

    Solo escribe o retira el archivo `com.custodiolan.app.plist` propio; nunca
    toca otros LaunchAgents ni archivos del usuario.
    """

    def __init__(
        self,
        program_arguments: Sequence[str],
        plist_path: Path | None = None,
        label: str = MACOS_LAUNCH_AGENT_LABEL,
    ) -> None:
        arguments = tuple(str(argument) for argument in program_arguments)
        if not arguments or any(not argument for argument in arguments):
            raise ValueError("El LaunchAgent requiere argumentos de programa válidos")
        self._arguments = arguments
        self._plist = plist_path or default_macos_launch_agent_path()
        self._label = label

    @property
    def plist_path(self) -> Path:
        return self._plist

    def is_enabled(self) -> bool:
        return self._plist.is_file()

    def _plist_content(self) -> str:
        arguments = "".join(
            f"<string>{escape(argument)}</string>" for argument in self._arguments
        )
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0">\n'
            "<dict>\n"
            "    <key>Label</key>\n"
            f"    <string>{escape(self._label)}</string>\n"
            "    <key>ProgramArguments</key>\n"
            f"    <array>{arguments}</array>\n"
            "    <key>RunAtLoad</key>\n"
            "    <true/>\n"
            "</dict>\n"
            "</plist>\n"
        )

    def set_enabled(self, enabled: bool, command: str = "") -> None:
        if enabled:
            content = self._plist_content()
            try:
                self._plist.parent.mkdir(parents=True, exist_ok=True)
                if self._plist.is_file():
                    try:
                        if self._plist.read_text(encoding="utf-8") == content:
                            return
                    except OSError:
                        pass
                self._plist.write_text(content, encoding="utf-8")
            except OSError as exc:
                raise AutostartError(
                    f"No se pudo activar el inicio automático en macOS: {exc}"
                ) from exc
            return
        try:
            self._plist.unlink()
        except FileNotFoundError:
            return
        except OSError as exc:
            raise AutostartError(
                f"No se pudo desactivar el inicio automático en macOS: {exc}"
            ) from exc


class NoopAutostart:
    """Implementación inactiva para sistemas que no son Windows ni macOS."""

    def is_enabled(self) -> bool:
        return False

    def set_enabled(self, enabled: bool, command: str) -> None:
        return None
