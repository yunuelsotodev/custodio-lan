"""Guardias de los scripts de instalación, lanzamiento y desinstalación de macOS."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
INSTALLER = PROJECT_ROOT / "custodio-lan-installer.command"
LAUNCHER = PROJECT_ROOT / "custodio-lan.command"
UNINSTALLER = PROJECT_ROOT / "custodio-lan-uninstall.command"


class MacOSScriptTests(unittest.TestCase):
    def test_scripts_exist_and_have_valid_bash_syntax(self) -> None:
        bash = shutil.which("bash")
        for script in (INSTALLER, LAUNCHER, UNINSTALLER):
            with self.subTest(script=script.name):
                self.assertTrue(script.is_file(), f"Falta {script.name}")
                raw = script.read_bytes()
                self.assertNotIn(b"\r\n", raw, "Los scripts de macOS deben usar LF")
                # En Windows, `bash` puede resolver al bash de WSL y no entender
                # rutas de Windows; la comprobación de sintaxis se hace en POSIX.
                if bash is not None and sys.platform != "win32":
                    result = subprocess.run(
                        [bash, "-n", str(script)], capture_output=True, text=True
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)

    def test_installer_provisions_python_and_macos_dependencies(self) -> None:
        text = INSTALLER.read_text(encoding="utf-8")
        self.assertIn(
            "https://www.python.org/ftp/python/3.14.11/python-3.14.11-macos11.pkg", text
        )
        self.assertRegex(text, r'PY_PKG_SHA256="[0-9a-f]{64}"')
        self.assertIn('shasum -a 256 "$PKG"', text)
        self.assertIn("sudo installer -pkg \"$PKG\" -target /", text)
        self.assertIn("import sys, tkinter", text)
        self.assertIn('"$PYTHON" -m venv .venv', text)
        for dependency in (
            "pystray==0.19.5",
            "Pillow==13.0.0",
            "six==1.17.0",
            "pyobjc-framework-Quartz==13.1",
        ):
            self.assertIn(dependency, text)
        self.assertIn("custodio-lan.pyw", text)
        # El instalador no debe borrar datos del usuario ni respaldos.
        self.assertNotIn("Application Support/custodio-lan", text)
        self.assertNotRegex(text, r"(?m)^\s*rm\s")

    def test_launcher_starts_from_project_venv_in_background(self) -> None:
        text = LAUNCHER.read_text(encoding="utf-8")
        self.assertIn(".venv/bin/python", text)
        self.assertIn("custodio-lan.pyw", text)
        self.assertIn("nohup", text)

    def test_uninstaller_scope_and_preservation(self) -> None:
        text = UNINSTALLER.read_text(encoding="utf-8")
        self.assertIn('APP_DIR="$1"', text)
        self.assertIn("custodio-lan.pyw", text)
        self.assertIn("src/custodio_lan/__init__.py", text)
        self.assertIn('if [ -z "$APP_DIR" ] || [ "$APP_DIR" = "/" ] || [ "$APP_DIR" = "$HOME" ]', text)
        self.assertIn('rm -rf -- "$APP_DIR"', text)
        self.assertIn('LABEL="com.custodiolan.app"', text)
        self.assertIn('PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"', text)
        self.assertIn("$HOME/Library/Application Support/custodio-lan", text)
        self.assertIn("NAS backups are never touched.", text)
        self.assertIn('if [ -f "$PLIST" ]', text)
        # Ninguna orden destructiva debe apuntar a los datos preservados.
        destructive = re.compile(r"^\s*(rm|rmdir)\b", re.IGNORECASE)
        for line in text.splitlines():
            if destructive.match(line):
                self.assertNotIn("Application Support/custodio-lan", line, line)
                self.assertNotIn("/Volumes", line, line)


if __name__ == "__main__":
    unittest.main()
