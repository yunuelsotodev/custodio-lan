"""Protección de secretos con el Llavero (Keychain) de macOS."""

from __future__ import annotations

import hashlib
import re
import subprocess
from collections.abc import Callable, Sequence
from typing import Any

from custodio_lan.slices.settings.models import SettingsError

_ACCOUNT_PATTERN = re.compile(r"^[0-9a-f]{32}$")
_TOKEN_PREFIX = "keychain:"
_SECURITY_BINARY = "/usr/bin/security"
_SERVICE_NAME = "custodio-lan"

Runner = Callable[..., "subprocess.CompletedProcess[str]"]


class MacKeychainSecretProtector:
    """Guarda secretos como contraseñas genéricas del Llavero de macOS.

    El token devuelto es `keychain:<cuenta>`; el secreto en claro nunca se
    escribe en la configuración. Se usa `add-generic-password -U` (actualiza
    el elemento propio si ya existe) y nunca se eliminan elementos del Llavero.
    """

    def __init__(
        self,
        security_binary: str = _SECURITY_BINARY,
        runner: Runner | None = None,
    ) -> None:
        self._security_binary = security_binary
        self._runner: Runner = runner or subprocess.run

    def _call(self, arguments: Sequence[str]) -> subprocess.CompletedProcess[str]:
        try:
            return self._runner(
                [self._security_binary, *arguments],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise SettingsError(
                f"No se pudo usar el Llavero de macOS: {type(exc).__name__}"
            ) from exc

    def protect(self, plain_text: str) -> str:
        if not plain_text:
            raise SettingsError("No se puede proteger una contraseña vacía")
        account = hashlib.sha256(plain_text.encode("utf-8")).hexdigest()[:32]
        completed = self._call(
            [
                "add-generic-password",
                "-U",
                "-a",
                account,
                "-s",
                _SERVICE_NAME,
                "-w",
                plain_text,
            ]
        )
        if completed.returncode != 0:
            raise SettingsError(
                "El Llavero de macOS no pudo guardar el secreto "
                f"(código {completed.returncode})"
            )
        return f"{_TOKEN_PREFIX}{account}"

    def unprotect(self, protected_text: str) -> str:
        if not protected_text.startswith(_TOKEN_PREFIX):
            raise SettingsError("El secreto protegido no pertenece al Llavero de macOS")
        account = protected_text[len(_TOKEN_PREFIX) :]
        if not _ACCOUNT_PATTERN.match(account):
            raise SettingsError("Secreto del Llavero de macOS inválido")
        completed = self._call(
            [
                "find-generic-password",
                "-a",
                account,
                "-s",
                _SERVICE_NAME,
                "-w",
            ]
        )
        if completed.returncode != 0:
            raise SettingsError(
                "No se encontró el secreto en el Llavero de macOS "
                f"(código {completed.returncode})"
            )
        value: Any = completed.stdout
        if not isinstance(value, str):
            raise SettingsError("El Llavero de macOS devolvió una respuesta inválida")
        if value.endswith("\r\n"):
            value = value[:-2]
        elif value.endswith("\n"):
            value = value[:-1]
        return value
