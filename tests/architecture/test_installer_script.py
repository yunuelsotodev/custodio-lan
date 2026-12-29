"""Guardia del instalador de Windows: autonomía de Python y verificación SHA-256."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
INSTALLER = PROJECT_ROOT / "custodio-lan.cmd"


def _goto_targets(text: str) -> tuple[set[str], set[str]]:
    labels = set(re.findall(r"(?m)^:([A-Za-z0-9_]+)\s*$", text))
    gotos = {
        target
        for target in re.findall(r"goto\s+:?([A-Za-z0-9_]+)", text, re.IGNORECASE)
    }
    return labels, gotos


class InstallerScriptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.assertTrue(INSTALLER.is_file(), "Falta custodio-lan.cmd")
        self.text = INSTALLER.read_bytes().decode("utf-8")
        self.normalized = self.text.replace("\r\n", "\n")

    def test_installer_can_install_python_automatically(self) -> None:
        self.assertIn(
            "https://www.python.org/ftp/python/3.14.11/python-3.14.11-amd64.exe",
            self.normalized,
        )
        hash_match = re.search(r'set "PY_SHA256=([0-9a-f]{64})"', self.normalized)
        self.assertIsNotNone(hash_match, "Falta el SHA-256 del instalador de Python")
        self.assertIn("Get-FileHash -Algorithm SHA256", self.normalized)
        self.assertIn("Invoke-WebRequest", self.normalized)
        self.assertIn('set "PY_RUNTIME=%CD%\\.python-runtime"', self.normalized)
        self.assertIn(
            '"%PY_SETUP%" /quiet InstallAllUsers=0 TargetDir="%PY_RUNTIME%"',
            self.normalized,
        )
        self.assertIn("Include_launcher=0", self.normalized)
        self.assertIn("Include_pip=1", self.normalized)
        self.assertIn("Include_tcltk=1", self.normalized)
        self.assertIn("Include_test=0", self.normalized)
        self.assertIn("Include_doc=0", self.normalized)
        self.assertIn("PrependPath=0", self.normalized)
        self.assertIn('"%PYTHON_EXE%" -m venv .venv', self.normalized)
        self.assertIn("custodio-lan.pyw", self.normalized)

    def test_installer_falls_back_when_python_or_tkinter_is_missing(self) -> None:
        self.assertIn("import sys, tkinter", self.normalized)
        self.assertIn("goto :install_python", self.normalized)
        self.assertIn("Python 3.14.11", self.normalized)
        self.assertIn("python_hash_error", self.normalized)

    def test_all_goto_targets_exist(self) -> None:
        labels, gotos = _goto_targets(self.normalized)
        self.assertEqual(sorted(gotos - labels), [])
        self.assertEqual(sorted(labels - gotos), [])

    def test_every_path_to_create_venv_defines_python_exe(self) -> None:
        blocks = re.findall(
            r"(?ms)^:([A-Za-z0-9_]+)\s*$\n(.*?)(?=^:[A-Za-z0-9_]+\s*$\n|\Z)",
            self.normalized,
        )
        checked: set[str] = set()
        for index, (label, body) in enumerate(blocks):
            if label == "create_venv":
                continue
            reaches_create_venv = "goto :create_venv" in body.lower()
            if not reaches_create_venv and index + 1 < len(blocks):
                reaches_create_venv = blocks[index + 1][0] == "create_venv"
            if not reaches_create_venv:
                continue
            checked.add(label)
            self.assertRegex(
                body,
                r'set "PYTHON_EXE=',
                f"El bloque :{label} llega a :create_venv sin definir PYTHON_EXE",
            )
        self.assertTrue(
            {"no_venv", "use_system_python", "install_python"} <= checked,
            f"Bloques revisados: {sorted(checked)}",
        )


if __name__ == "__main__":
    unittest.main()
