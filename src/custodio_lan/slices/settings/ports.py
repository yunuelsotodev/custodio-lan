"""Puertos del slice de configuración."""

from __future__ import annotations

from typing import Protocol


class SecretProtector(Protocol):
    """Protege secretos en reposo (DPAPI en Windows)."""

    def protect(self, plain_text: str) -> str:
        """Devuelve el secreto cifrado y codificado en texto."""

    def unprotect(self, protected_text: str) -> str:
        """Recupera el secreto a partir del texto protegido."""
