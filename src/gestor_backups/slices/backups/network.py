"""Autenticación SMB opcional para rutas UNC del NAS mediante Win32 (ctypes)."""

from __future__ import annotations

import ctypes
import logging
import os
import sys
from ctypes import wintypes
from pathlib import Path

from gestor_backups.shared.paths import unc_share_root
from gestor_backups.slices.backups.errors import NetworkAccessError
from gestor_backups.slices.backups.models import NasCredentials

logger = logging.getLogger(__name__)

_CONNECT_TEMPORARY = 0x00000004
_RESOURCE_GLOBALNET = 0x00000002
_RESOURCETYPE_DISK = 0x00000001
_RESOURCEDISPLAYTYPE_SHARE = 0x00000003
_RESOURCEUSAGE_CONNECTABLE = 0x00000001

_ERROR_MESSAGES: dict[int, str] = {
    5: "acceso denegado; usuario o contraseña incorrectos, o sin permisos sobre el recurso",
    53: "no se encontró el servidor del NAS en la red",
    67: "no se encontró el recurso compartido del NAS",
    86: "la contraseña del NAS no es válida",
    1203: "no se encontró la red o la ruta del NAS",
    1219: "Windows ya tiene una conexión abierta al NAS con otras credenciales; "
    "cierra esa conexión o usa las mismas credenciales",
    1326: "usuario o contraseña del NAS incorrectos",
    1909: "la cuenta del NAS está bloqueada",
    2202: "el usuario del NAS especificado no es válido",
    2250: "no se encontró el nombre de red del NAS",
}


class _NetResourceW(ctypes.Structure):
    _fields_ = [
        ("dwScope", wintypes.DWORD),
        ("dwType", wintypes.DWORD),
        ("dwDisplayType", wintypes.DWORD),
        ("dwUsage", wintypes.DWORD),
        ("lpLocalName", wintypes.LPWSTR),
        ("lpRemoteName", wintypes.LPWSTR),
        ("lpProvider", wintypes.LPWSTR),
    ]


class WindowsSmbAuthenticator:
    """Conecta una ruta UNC con credenciales opcionales del NAS.

    - Sin usuario/contraseña no hace nada: se usa la sesión de Windows o el
      acceso invitado del recurso compartido.
    - Con credenciales, crea una conexión SMB temporal sin letra de unidad con
      `WNetAddConnection2W`. No se desconecta ni se guarda nada en Windows
      fuera de la sesión actual; las credenciales solo viven en memoria.
    """

    def ensure_access(self, destination: Path, credentials: NasCredentials) -> None:
        if not credentials.has_credentials:
            return
        if sys.platform != "win32":
            raise NetworkAccessError(
                "La autenticación SMB con credenciales del NAS solo está disponible en Windows"
            )
        share_root = unc_share_root(str(destination))
        if share_root is None:
            raise NetworkAccessError(
                "Las credenciales del NAS requieren una ruta UNC válida "
                "(\\\\servidor\\recurso\\carpeta)"
            )
        if not credentials.username:
            raise NetworkAccessError(
                "Indica el usuario del NAS junto con la contraseña del NAS"
            )
        if os.path.isdir(share_root):
            logger.debug(
                "El recurso del NAS ya es accesible desde la sesión de Windows; "
                "no se repite la autenticación"
            )
            return
        self._connect(share_root, credentials)
        if not os.path.isdir(share_root):
            raise NetworkAccessError(
                f"La conexión SMB con {share_root} se estableció, pero el recurso "
                "no quedó accesible"
            )

    @staticmethod
    def _connect(share_root: str, credentials: NasCredentials) -> None:
        try:
            mpr = ctypes.WinDLL("mpr", use_last_error=True)
        except OSError as exc:
            raise NetworkAccessError(
                f"No se pudo cargar la API de red de Windows: {exc}"
            ) from exc
        mpr.WNetAddConnection2W.argtypes = [
            ctypes.POINTER(_NetResourceW),
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
        ]
        mpr.WNetAddConnection2W.restype = wintypes.DWORD

        resource = _NetResourceW(
            dwScope=_RESOURCE_GLOBALNET,
            dwType=_RESOURCETYPE_DISK,
            dwDisplayType=_RESOURCEDISPLAYTYPE_SHARE,
            dwUsage=_RESOURCEUSAGE_CONNECTABLE,
            lpLocalName=None,
            lpRemoteName=ctypes.c_wchar_p(share_root),
            lpProvider=None,
        )
        password = credentials.password or ""
        result = mpr.WNetAddConnection2W(
            ctypes.byref(resource),
            password,
            credentials.username,
            _CONNECT_TEMPORARY,
        )
        if result != 0:
            detail = _ERROR_MESSAGES.get(
                int(result), f"código de error de Windows {int(result)}"
            )
            raise NetworkAccessError(
                f"No se pudo autenticar en el NAS ({share_root}): {detail}"
            )
        logger.info("Conexión SMB temporal establecida con el NAS (%s)", share_root)
