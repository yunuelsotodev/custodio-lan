"""Protección de secretos con Windows DPAPI (sin dependencias externas)."""

from __future__ import annotations

import base64
import ctypes
import sys
from ctypes import wintypes

from gestor_backups.slices.settings.models import SettingsError

_CRYPTPROTECT_UI_FORBIDDEN = 0x01


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


class DpapiSecretProtector:
    """Cifra secretos ligados al usuario actual de Windows mediante DPAPI."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise SettingsError("La protección DPAPI solo está disponible en Windows")
        self._crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(_DataBlob),
            wintypes.LPCWSTR,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(_DataBlob),
        ]
        self._crypt32.CryptProtectData.restype = wintypes.BOOL
        self._crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DataBlob),
            ctypes.POINTER(wintypes.LPWSTR),
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(_DataBlob),
        ]
        self._crypt32.CryptUnprotectData.restype = wintypes.BOOL
        self._kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
        self._kernel32.LocalFree.restype = wintypes.HLOCAL

    @staticmethod
    def _make_blob(data: bytes) -> tuple[_DataBlob, ctypes.Array[ctypes.c_char]]:
        buffer = ctypes.create_string_buffer(data, len(data))
        blob = _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
        return blob, buffer

    def _take_blob_bytes(self, blob: _DataBlob) -> bytes:
        try:
            return ctypes.string_at(blob.pbData, blob.cbData)
        finally:
            # Libera el búfer asignado por DPAPI, no un archivo ni dato del usuario.
            self._kernel32.LocalFree(blob.pbData)

    def protect(self, plain_text: str) -> str:
        if not plain_text:
            raise SettingsError("No se puede proteger una contraseña vacía")
        raw = plain_text.encode("utf-8")
        input_blob, input_buffer = self._make_blob(raw)
        output_blob = _DataBlob()
        ok = self._crypt32.CryptProtectData(
            ctypes.byref(input_blob),
            "Gestor de Backups - SMTP",
            None,
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(output_blob),
        )
        del input_buffer
        if not ok:
            raise SettingsError(
                f"DPAPI no pudo proteger la contraseña: {ctypes.WinError(ctypes.get_last_error())}"
            )
        encrypted = self._take_blob_bytes(output_blob)
        return base64.b64encode(encrypted).decode("ascii")

    def unprotect(self, protected_text: str) -> str:
        try:
            encrypted = base64.b64decode(protected_text.encode("ascii"), validate=True)
        except (ValueError, UnicodeEncodeError) as exc:
            raise SettingsError("La contraseña SMTP protegida está corrupta") from exc
        if not encrypted:
            raise SettingsError("La contraseña SMTP protegida está vacía")
        input_blob, input_buffer = self._make_blob(encrypted)
        output_blob = _DataBlob()
        ok = self._crypt32.CryptUnprotectData(
            ctypes.byref(input_blob),
            None,
            None,
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(output_blob),
        )
        del input_buffer
        if not ok:
            raise SettingsError(
                f"DPAPI no pudo descifrar la contraseña: {ctypes.WinError(ctypes.get_last_error())}"
            )
        decrypted = self._take_blob_bytes(output_blob)
        try:
            return decrypted.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise SettingsError("La contraseña SMTP descifrada no es UTF-8 válida") from exc
