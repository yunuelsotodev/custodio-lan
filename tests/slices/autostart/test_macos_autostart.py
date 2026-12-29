"""Pruebas del LaunchAgent de macOS para el inicio automático."""

from __future__ import annotations

import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from custodio_lan.slices.autostart.api import (
    MACOS_LAUNCH_AGENT_LABEL,
    MacAutostart,
)


class MacAutostartTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.plist = Path(self._temp.name) / "LaunchAgents" / f"{MACOS_LAUNCH_AGENT_LABEL}.plist"
        self.arguments = (
            "/Users/ana/custodio-lan/.venv/bin/python",
            "/Users/ana/custodio-lan/custodio-lan.pyw",
        )

    def test_enable_creates_own_plist_with_program_arguments(self) -> None:
        autostart = MacAutostart(self.arguments, plist_path=self.plist)
        self.assertFalse(autostart.is_enabled())
        autostart.set_enabled(True, "")
        self.assertTrue(autostart.is_enabled())
        self.assertEqual(autostart.plist_path, self.plist)
        content = self.plist.read_text(encoding="utf-8")
        root = ET.fromstring(content)
        dict_element = root.find("dict")
        assert dict_element is not None
        keys = [element.text for element in dict_element.findall("key")]
        self.assertIn("Label", keys)
        self.assertIn("ProgramArguments", keys)
        self.assertIn("RunAtLoad", keys)
        self.assertIn(MACOS_LAUNCH_AGENT_LABEL, content)
        strings = [element.text for element in dict_element.findall("array/string")]
        self.assertEqual(tuple(strings), self.arguments)

    def test_xml_special_characters_are_escaped(self) -> None:
        arguments = ("/Users/a&b/.venv/bin/python", "/Users/a&b/<app>/custodio-lan.pyw")
        autostart = MacAutostart(arguments, plist_path=self.plist)
        autostart.set_enabled(True)
        content = self.plist.read_text(encoding="utf-8")
        self.assertNotIn("<app>", content)
        self.assertIn("&lt;app&gt;", content)
        root = ET.fromstring(content)
        self.assertIsNotNone(root.find("dict"))

    def test_enable_is_idempotent_updates_when_arguments_change_and_disable_removes(self) -> None:
        autostart = MacAutostart(self.arguments, plist_path=self.plist)
        autostart.set_enabled(True)
        first_content = self.plist.read_text(encoding="utf-8")
        autostart.set_enabled(True)
        self.assertEqual(self.plist.read_text(encoding="utf-8"), first_content)
        autostart.set_enabled(False)
        self.assertFalse(autostart.is_enabled())
        self.assertFalse(self.plist.exists())
        autostart.set_enabled(False)  # desactivar dos veces no falla
        updated = MacAutostart(("/nuevo/python", "/nuevo/launcher.pyw"), plist_path=self.plist)
        updated.set_enabled(True)
        self.assertIn("/nuevo/python", self.plist.read_text(encoding="utf-8"))
        self.assertNotIn("/Users/ana", self.plist.read_text(encoding="utf-8"))

    def test_invalid_arguments_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            MacAutostart((), plist_path=self.plist)
        with self.assertRaises(ValueError):
            MacAutostart(("",), plist_path=self.plist)


if __name__ == "__main__":
    unittest.main()
