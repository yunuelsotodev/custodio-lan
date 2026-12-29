"""Prueba del mutex de instancia única (solo Windows)."""

from __future__ import annotations

import sys
import unittest
from uuid import uuid4

from gestor_backups.bootstrap.single_instance import SingleInstanceGuard


@unittest.skipUnless(sys.platform == "win32", "El mutex con nombre es específico de Windows")
class SingleInstanceGuardTests(unittest.TestCase):
    def test_second_acquire_fails_until_released(self) -> None:
        name = f"Local\\GestorBackupsTest-{uuid4().hex}"
        first = SingleInstanceGuard(name)
        second = SingleInstanceGuard(name)
        third = SingleInstanceGuard(name)
        self.addCleanup(first.release)
        self.addCleanup(second.release)
        self.addCleanup(third.release)
        self.assertTrue(first.acquire())
        self.assertFalse(second.acquire())
        first.release()
        self.assertTrue(third.acquire())


if __name__ == "__main__":
    unittest.main()
