"""Pruebas del lanzador del desinstalador (sin ejecutar el script real)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from custodio_lan.slices.uninstall.api import (
    MACOS_UNINSTALLER_FILENAME,
    UNINSTALLER_FILENAME,
    UninstallError,
    UninstallLauncher,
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

    def test_launch_embeds_root_and_pid_in_temp_copy_and_invokes_launcher(self) -> None:
        started: list[str] = []
        launcher = UninstallLauncher(
            self.project_root, startfile=started.append, temp_dir=self.temp_dir
        )
        self.assertEqual(launcher.project_root, self.project_root)

        temp_path = launcher.launch()

        self.assertTrue(temp_path.is_file())
        self.assertEqual(temp_path.parent, self.temp_dir)
        self.assertTrue(temp_path.name.startswith("custodio-lan-uninstall-"))
        content = temp_path.read_bytes().decode("utf-8")
        root = str(self.project_root.resolve())
        self.assertIn(f'set "CUSTODIO_UNINSTALL_ROOT={root}"\r\n', content)
        self.assertIn(f'set "CUSTODIO_UNINSTALL_PID={os.getpid()}"\r\n', content)
        self.assertIn('set "CUSTODIO_UNINSTALL_TEMP=1"\r\n', content)
        self.assertTrue(content.endswith(self.script_bytes.decode("utf-8")))
        self.assertEqual(started, [str(temp_path)])
        # El script original y el proyecto siguen intactos.
        self.assertEqual(self.script.read_bytes(), self.script_bytes)
        self.assertTrue(self.project_root.is_dir())

    def test_percent_in_project_path_is_escaped_for_batch(self) -> None:
        project_root = self.base / "100% app"
        project_root.mkdir()
        (project_root / UNINSTALLER_FILENAME).write_bytes(self.script_bytes)
        started: list[str] = []
        launcher = UninstallLauncher(
            project_root, startfile=started.append, temp_dir=self.temp_dir
        )
        temp_path = launcher.launch()
        content = temp_path.read_bytes().decode("utf-8")
        expected_root = str(project_root.resolve()).replace("%", "%%")
        self.assertIn(f'set "CUSTODIO_UNINSTALL_ROOT={expected_root}"\r\n', content)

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

    def test_macos_launch_uses_temp_copy_and_detached_bash(self) -> None:
        mac_script_bytes = b"#!/bin/bash\necho mac-uninstall-test\n"
        (self.project_root / MACOS_UNINSTALLER_FILENAME).write_bytes(mac_script_bytes)
        calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

        def fake_popen(*args: object, **kwargs: object) -> object:
            calls.append((args, kwargs))
            return object()

        launcher = UninstallLauncher(
            self.project_root,
            popen=fake_popen,
            platform_name="darwin",
            temp_dir=self.temp_dir,
        )
        temp_path = launcher.launch()
        self.assertEqual(temp_path.parent, self.temp_dir)
        self.assertEqual(temp_path.suffix, ".command")
        self.assertEqual(temp_path.read_bytes(), mac_script_bytes)
        self.assertEqual(len(calls), 1)
        args, kwargs = calls[0]
        command = args[0]
        self.assertEqual(
            command,
            [
                "/bin/bash",
                str(temp_path),
                str(self.project_root.resolve()),
                str(os.getpid()),
            ],
        )
        self.assertTrue(kwargs["start_new_session"])
        self.assertTrue(kwargs["close_fds"])
        self.assertNotIn("shell", kwargs)
        self.assertEqual(kwargs["stdin"], -3)  # subprocess.DEVNULL
        # El script original sigue intacto.
        self.assertEqual(
            (self.project_root / MACOS_UNINSTALLER_FILENAME).read_bytes(),
            mac_script_bytes,
        )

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
