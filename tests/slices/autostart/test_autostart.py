"""Pruebas de construcción del comando de inicio automático."""

from __future__ import annotations

import unittest
from pathlib import PureWindowsPath

from custodio_lan.slices.autostart.api import (
    NoopAutostart,
    build_autostart_command,
)


class AutostartTests(unittest.TestCase):
    def test_python_exe_is_switched_to_pythonw(self) -> None:
        command = build_autostart_command(
            PureWindowsPath(r"C:\Proyecto\.venv\Scripts\python.exe"),
            PureWindowsPath(r"C:\Proyecto\custodio-lan.pyw"),
        )
        self.assertEqual(
            command,
            '"C:\\Proyecto\\.venv\\Scripts\\pythonw.exe" "C:\\Proyecto\\custodio-lan.pyw"',
        )

    def test_pythonw_is_kept(self) -> None:
        command = build_autostart_command(
            PureWindowsPath(r"C:\Python\pythonw.exe"),
            PureWindowsPath(r"C:\Proyecto\custodio-lan.pyw"),
        )
        self.assertTrue(command.startswith('"C:\\Python\\pythonw.exe"'))

    def test_noop_autostart_never_writes(self) -> None:
        noop = NoopAutostart()
        self.assertFalse(noop.is_enabled())
        noop.set_enabled(True, "cualquier comando")
        self.assertFalse(noop.is_enabled())


if __name__ == "__main__":
    unittest.main()
