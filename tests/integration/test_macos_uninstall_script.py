"""Prueba real (en sandbox POSIX) del desinstalador de macOS."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
UNINSTALLER = PROJECT_ROOT / "custodio-lan-uninstall.command"


@unittest.skipIf(sys.platform == "win32", "Requiere bash/POSIX")
class MacUninstallScriptIntegrationTests(unittest.TestCase):
    def test_removes_program_and_launch_agent_but_preserves_data(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            home = base / "home"
            data = home / "Library" / "Application Support" / "custodio-lan"
            data.mkdir(parents=True)
            history = data / "history.txt"
            history.write_text("keep me", encoding="utf-8")
            launch_agents = home / "Library" / "LaunchAgents"
            launch_agents.mkdir(parents=True)
            plist = launch_agents / "com.custodiolan.app.plist"
            plist.write_text("plist", encoding="utf-8")

            app = base / "custodio-lan"
            (app / "src" / "custodio_lan").mkdir(parents=True)
            (app / "custodio-lan.pyw").write_text("marker", encoding="utf-8")
            (app / "src" / "custodio_lan" / "__init__.py").write_text("x", encoding="utf-8")
            (app / "uninstaller-copy.command").write_text("copy", encoding="utf-8")

            script_copy = base / "uninstaller-copy.command"
            shutil.copyfile(UNINSTALLER, script_copy)
            env = dict(os.environ)
            env["HOME"] = str(home)
            result = subprocess.run(
                ["/bin/bash", str(script_copy), str(app)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertFalse(app.exists())
            self.assertEqual(history.read_text(encoding="utf-8"), "keep me")
            self.assertFalse(plist.exists())
            self.assertFalse(script_copy.exists())
            # El script original del repositorio sigue intacto.
            self.assertTrue(UNINSTALLER.is_file())

    def test_rejects_folder_without_app_markers(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            not_app = base / "not-custodio"
            not_app.mkdir()
            marker = not_app / "keep.txt"
            marker.write_text("keep", encoding="utf-8")
            script_copy = base / "uninstaller-copy.command"
            shutil.copyfile(UNINSTALLER, script_copy)
            env = dict(os.environ)
            env["HOME"] = str(base)
            result = subprocess.run(
                ["/bin/bash", str(script_copy), str(not_app)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue(marker.is_file())
            self.assertFalse(UNINSTALLER.samefile(script_copy))


if __name__ == "__main__":
    unittest.main()
