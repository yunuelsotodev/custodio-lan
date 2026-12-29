"""Instancia única de la aplicación en Windows mediante un mutex con nombre."""

from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes

logger = logging.getLogger(__name__)

_ERROR_ALREADY_EXISTS = 183


class SingleInstanceGuard:
    """Mutex de sesión de Windows; en otros sistemas es un no-op."""

    def __init__(self, name: str = "Local\\GestorBackupsInstanciaUnica") -> None:
        self._name = name
        self._handle: int | None = None
        self._acquired = False

    def acquire(self) -> bool:
        if sys.platform != "win32":
            self._acquired = True
            return True
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.CreateMutexW(None, False, self._name)
        last_error = ctypes.get_last_error()
        if not handle:
            raise OSError(last_error, "No se pudo crear el mutex de instancia única")
        if last_error == _ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            self._acquired = False
            return False
        self._handle = int(handle)
        self._acquired = True
        return True

    def release(self) -> None:
        if sys.platform == "win32" and self._handle is not None:
            try:
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
                kernel32.CloseHandle.restype = wintypes.BOOL
                kernel32.CloseHandle(wintypes.HANDLE(self._handle))
            except Exception:
                logger.exception("No se pudo liberar el mutex de instancia única")
        self._handle = None
        self._acquired = False

    @property
    def acquired(self) -> bool:
        return self._acquired


def show_message_box(title: str, text: str, *, error: bool = False) -> None:
    """Muestra un cuadro de mensaje nativo si hay Windows; si no, registra."""
    if sys.platform == "win32":
        try:
            flags = 0x00000010 if error else 0x00000040  # ICONERROR / ICONINFORMATION
            ctypes.windll.user32.MessageBoxW(None, text, title, flags | 0x00010000)
            return
        except Exception:
            logger.exception("No se pudo mostrar el cuadro de mensaje nativo")
    logger.info("%s: %s", title, text)
