"""Guardia del alcance del desinstalador autorizado.

El script externo puede eliminar componentes instalados de la app, pero nunca
la configuración/historial/logs del usuario ni los respaldos del NAS.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
UNINSTALLER = PROJECT_ROOT / "custodio-lan-uninstall.cmd"


class UninstallScriptScopeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.assertTrue(UNINSTALLER.is_file(), "Falta custodio-lan-uninstall.cmd")
        self.text = UNINSTALLER.read_bytes().decode("utf-8")
        self.lines = [line.strip() for line in self.text.splitlines() if line.strip()]

    def test_script_is_protected_by_confirmation_and_admin_elevation(self) -> None:
        self.assertIn("%APP_DIR%\\custodio-lan.pyw", self.text)
        self.assertIn("%APP_DIR%\\src\\custodio_lan\\__init__.py", self.text)
        self.assertIn("Start-Process -FilePath '%~f0' -Verb RunAs -Wait", self.text)
        self.assertIn('rmdir /s /q "%APP_DIR%"', self.text)
        self.assertIn('reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run" /v "custodio-lan" /f', self.text)
        self.assertIn('netsh advfirewall firewall delete rule name="custodio-lan"', self.text)

    def test_script_never_deletes_user_data_logs_or_nas_backups(self) -> None:
        self.assertIn("Preserved data:  %LOCALAPPDATA%\\custodio-lan", self.text)
        self.assertIn("NAS backups are never touched.", self.text)
        destructive = re.compile(r"^\s*(rmdir|rd|del|erase)\b", re.IGNORECASE)
        for line in self.lines:
            if line.lower().startswith("rem "):
                continue
            if destructive.match(line):
                upper = line.upper()
                self.assertNotIn("%LOCALAPPDATA%", upper, line)
                self.assertNotIn("CUSTODIO-LAN\\CONFIG", upper, line)
                self.assertNotIn("CUSTODIO-LAN\\HISTORY", upper, line)
                self.assertNotIn("CUSTODIO-LAN\\LOGS", upper, line)
                self.assertNotIn("\\\\", line, line)

    def test_only_expected_destructive_targets_exist(self) -> None:
        rmdirs = [line for line in self.lines if line.lower().startswith("rmdir ")]
        self.assertTrue(rmdirs)
        for line in rmdirs:
            self.assertEqual(line.lower(), 'rmdir /s /q "%app_dir%" >nul 2>&1')
        shortcuts = [line for line in self.lines if line.lower().startswith("if exist ")]
        allowed_shortcuts = (
            "%USERPROFILE%\\Desktop\\custodio-lan.lnk",
            "%PUBLIC%\\Desktop\\custodio-lan.lnk",
            "%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\custodio-lan.lnk",
        )
        for line in shortcuts:
            self.assertTrue(any(path in line for path in allowed_shortcuts), line)


if __name__ == "__main__":
    unittest.main()
