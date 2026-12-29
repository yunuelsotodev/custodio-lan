"""Pruebas del lanzador del desinstalador (sin ejecutar el script real)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from custodio_lan.slices.uninstall.api import (
    UNINSTALLER_FILENAME,
    UninstallError,
    UninstallLauncher,
)

_ENV_KEYS = (
    "CUSTODIO_UNINSTALL_ROOT",
    "CUSTODIO_UNINSTALL_PID",
    "CUSTODIO_UNINSTALL_TEMP",
)


class UninstallLauncherTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.base = Path(self._temp.name)
        self.project_root = self.base / "custodio-lan"
        self.project_root.mkdir()
        self.temp_dir = self.base / "temp"
        self.temp_dir.mkdir()
        self.script = self.project_root / UNINSTALLER_FILENAME
        self.script_bytes = b"@echo off\r\necho uninstall-test\r\n"
        self.script.write_bytes(self.script_bytes)
        self._saved_env = {key: os.environ.get(key) for key in _ENV_KEYS}

        def restore_env() -> None:
            for key, value in self._saved_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

        self.addCleanup(restore_env)

    def test_launch_copies_script_to_temp_and_invokes_launcher(self) -> None:
        started: list[str] = []
        launcher = UninstallLauncher(
            self.project_root, startfile=started.append, temp_dir=self.temp_dir
        )
        self.assertEqual(launcher.project_root, self.project_root)

        temp_path = launcher.launch()

        self.assertTrue(temp_path.is_file())
        self.assertEqual(temp_path.parent, self.temp_dir)
        self.assertEqual(temp_path.name.startswith("custodio-lan-uninstall-"), True)
        self.assertEqual(temp_path.read_bytes(), self.script_bytes)
        self.assertEqual(started, [str(temp_path)])
        # El script original y el proyecto siguen intactos.
        self.assertEqual(self.script.read_bytes(), self.script_bytes)
        self.assertTrue(self.project_root.is_dir())
        self.assertEqual(
            os.environ["CUSTODIO_UNINSTALL_ROOT"], str(self.project_root.resolve())
        )
        self.assertEqual(os.environ["CUSTODIO_UNINSTALL_PID"], str(os.getpid()))
        self.assertEqual(os.environ["CUSTODIO_UNINSTALL_TEMP"], "1")

    def test_missing_uninstaller_script_raises(self) -> None:
        self.script.unlink()
        started: list[str] = []
        launcher = UninstallLauncher(
            self.project_root, startfile=started.append, temp_dir=self.temp_dir
        )
        with self.assertRaises(UninstallError):
            launcher.launch()
        self.assertEqual(started, [])
        self.assertEqual(list(self.temp_dir.iterdir()), [])

    def test_startfile_failure_raises_uninstall_error(self) -> None:
        def failing_start(_path: str) -> None:
            raise OSError("ShellExecute falló")

        launcher = UninstallLauncher(
            self.project_root, startfile=failing_start, temp_dir=self.temp_dir
        )
        with self.assertRaises(UninstallError):
            launcher.launch()


if __name__ == "__main__":
    unittest.main()
