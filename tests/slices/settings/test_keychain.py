"""Pruebas del protector de secretos del Llavero de macOS (con runner falso)."""

from __future__ import annotations

import hashlib
import subprocess
import unittest

from custodio_lan.slices.settings.adapters.keychain import MacKeychainSecretProtector
from custodio_lan.slices.settings.api import SettingsError


class _FakeKeychainRunner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.store: dict[str, str] = {}
        self.fail_with_code: int | None = None

    def __call__(self, args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        if self.fail_with_code is not None:
            return subprocess.CompletedProcess(args, self.fail_with_code, "", "error")
        command = args[1]
        if command == "add-generic-password":
            account = args[args.index("-a") + 1]
            password = args[args.index("-w") + 1]
            self.store[account] = password
            return subprocess.CompletedProcess(args, 0, "", "")
        if command == "find-generic-password":
            account = args[args.index("-a") + 1]
            if account not in self.store:
                return subprocess.CompletedProcess(args, 44, "", "not found")
            return subprocess.CompletedProcess(args, 0, self.store[account] + "\n", "")
        raise AssertionError(f"Comando inesperado: {args}")


class MacKeychainSecretProtectorTests(unittest.TestCase):
    def test_protect_stores_in_keychain_and_returns_opaque_token(self) -> None:
        runner = _FakeKeychainRunner()
        protector = MacKeychainSecretProtector(runner=runner)
        secret = "Clave-SMTP-secreta-123"
        token = protector.protect(secret)
        account = hashlib.sha256(secret.encode("utf-8")).hexdigest()[:32]
        self.assertEqual(token, f"keychain:{account}")
        self.assertNotIn(secret, token)
        self.assertEqual(runner.store[account], secret)
        add_call = runner.calls[0]
        self.assertEqual(add_call[0], "/usr/bin/security")
        self.assertEqual(add_call[1], "add-generic-password")
        self.assertIn("-U", add_call)
        self.assertIn("-s", add_call)
        self.assertEqual(add_call[add_call.index("-s") + 1], "custodio-lan")
        self.assertEqual(protector.unprotect(token), secret)
        self.assertNotIn("delete-generic-password", " ".join(runner.calls[-1]))

    def test_protect_is_idempotent_for_same_secret(self) -> None:
        runner = _FakeKeychainRunner()
        protector = MacKeychainSecretProtector(runner=runner)
        self.assertEqual(protector.protect("secreto"), protector.protect("secreto"))
        self.assertEqual(len(runner.store), 1)

    def test_unprotect_preserves_internal_newlines_and_spaces(self) -> None:
        runner = _FakeKeychainRunner()
        protector = MacKeychainSecretProtector(runner=runner)
        token = protector.protect("  clave con espacios  ")
        self.assertEqual(protector.unprotect(token), "  clave con espacios  ")

    def test_invalid_tokens_are_rejected_without_calling_security(self) -> None:
        runner = _FakeKeychainRunner()
        protector = MacKeychainSecretProtector(runner=runner)
        for token in ("", "fake:abc", "keychain:", "keychain:../../etc", "keychain:ABCDEF"):
            with self.subTest(token=token):
                with self.assertRaises(SettingsError):
                    protector.unprotect(token)
        self.assertEqual(runner.calls, [])

    def test_missing_keychain_item_or_command_failure_raises(self) -> None:
        runner = _FakeKeychainRunner()
        protector = MacKeychainSecretProtector(runner=runner)
        token = protector.protect("secreto")
        runner.store.clear()
        with self.assertRaises(SettingsError):
            protector.unprotect(token)
        runner.fail_with_code = 36
        with self.assertRaises(SettingsError):
            protector.protect("otro")

    def test_os_error_is_wrapped(self) -> None:
        def failing_runner(_args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            raise OSError("security no disponible")

        protector = MacKeychainSecretProtector(runner=failing_runner)
        with self.assertRaises(SettingsError):
            protector.protect("secreto")


if __name__ == "__main__":
    unittest.main()
