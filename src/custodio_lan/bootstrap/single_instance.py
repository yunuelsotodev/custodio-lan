"""Instancia única de la aplicación en Windows mediante un mutex con nombre."""

from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes
from pathlib import Path

logger = logging.getLogger(__name__)

_ERROR_ALREADY_EXISTS = 183


class SingleInstanceGuard:
    """Mutex de sesión en Windows; bloqueo de archivo ``flock`` en macOS/POSIX.

    En macOS/Linux se abre (o crea) un archivo de bloqueo append-only dentro
    del directorio de datos y se mantiene bloqueado mientras viva la instancia.
    El archivo nunca se borra.
    """

    def __init__(
        self,
        name: str = "Local\\custodio-lanInstanciaUnica",
        lock_path: Path | None = None,
    ) -> None:
        self._name = name
        self._lock_path = lock_path
        self._handle: int | None = None
        self._lock_handle: object | None = None
        self._acquired = False

    def _acquire_posix(self) -> bool:
        if self._lock_path is None:
            self._acquired = True
            return True
        import fcntl

        try:
            self._lock_path.parent.mkdir(parents=True, exist_ok=True)
            handle = self._lock_path.open("a", encoding="utf-8")
        except OSError:
            logger.exception("No se pudo abrir el archivo de instancia única")
            self._acquired = False
            return False
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            self._acquired = False
            return False
        self._lock_handle = handle
        self._acquired = True
        return True

    def acquire(self) -> bool:
        if sys.platform != "win32":
            return self._acquire_posix()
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
        if sys.platform != "win32" and self._lock_handle is not None:
            handle = self._lock_handle
            self._lock_handle = None
            try:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)  # type: ignore[union-attr]
            except Exception:
                logger.exception("No se pudo liberar el bloqueo de instancia única")
            finally:
                try:
                    handle.close()  # type: ignore[union-attr]
                except Exception:
                    logger.exception("No se pudo cerrar el archivo de instancia única")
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
