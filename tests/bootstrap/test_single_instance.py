"""Prueba del mutex de instancia única (solo Windows)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from custodio_lan.bootstrap.single_instance import SingleInstanceGuard


@unittest.skipUnless(sys.platform == "win32", "El mutex con nombre es específico de Windows")
class SingleInstanceGuardTests(unittest.TestCase):
    def test_second_acquire_fails_until_released(self) -> None:
        name = f"Local\\custodio-lanTest-{uuid4().hex}"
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


@unittest.skipIf(sys.platform == "win32", "El bloqueo flock es para macOS/POSIX")
class PosixSingleInstanceGuardTests(unittest.TestCase):
    def test_flock_blocks_second_instance_until_release(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            lock_path = Path(temp) / "instance.lock"
            first = SingleInstanceGuard(lock_path=lock_path)
            second = SingleInstanceGuard(lock_path=lock_path)
            third = SingleInstanceGuard(lock_path=lock_path)
            self.addCleanup(first.release)
            self.addCleanup(second.release)
            self.addCleanup(third.release)
            self.assertTrue(first.acquire())
            self.assertTrue(lock_path.is_file())
            self.assertFalse(second.acquire())
            first.release()
            self.assertTrue(third.acquire())

    def test_without_lock_path_is_noop(self) -> None:
        guard = SingleInstanceGuard(lock_path=None)
        self.assertTrue(guard.acquire())
        self.assertTrue(guard.acquired)
        guard.release()
        self.assertFalse(guard.acquired)


if __name__ == "__main__":
    unittest.main()
