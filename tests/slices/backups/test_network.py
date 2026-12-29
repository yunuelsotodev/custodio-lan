"""Pruebas del puerto/adaptador de autenticación SMB (sin red real)."""

from __future__ import annotations

import unittest
from pathlib import Path

from gestor_backups.slices.backups.api import (
    NasCredentials,
    NetworkAccessError,
    WindowsSmbAuthenticator,
)


class SmbAuthenticatorTests(unittest.TestCase):
    def test_no_credentials_means_use_windows_session_without_calling_network(self) -> None:
        authenticator = WindowsSmbAuthenticator()
        authenticator.ensure_access(Path(r"\\NAS\Respaldos"), NasCredentials())

    def test_credentials_are_hidden_from_repr(self) -> None:
        credentials = NasCredentials("usuario-nas", "CLAVE-SECRETA-NAS")
        self.assertNotIn("CLAVE-SECRETA-NAS", repr(credentials))
        self.assertTrue(credentials.has_credentials)
        self.assertFalse(NasCredentials().has_credentials)

    def test_invalid_destination_with_credentials_raises_network_error(self) -> None:
        authenticator = WindowsSmbAuthenticator()
        with self.assertRaises(NetworkAccessError):
            authenticator.ensure_access(
                Path(r"C:\Respaldos"), NasCredentials("usuario-nas", "clave")
            )


if __name__ == "__main__":
    unittest.main()
