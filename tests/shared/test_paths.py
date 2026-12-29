"""Pruebas de utilidades de rutas UNC."""

from __future__ import annotations

import unittest

from pathlib import Path

from custodio_lan.shared.paths import (
    data_dir_for,
    is_unc_path,
    normalize_unc_path,
    split_destination_path,
    unc_share_root,
)


class UncPathTests(unittest.TestCase):
    def test_detects_unc_paths(self) -> None:
        self.assertTrue(is_unc_path(r"\\NAS\Respaldos"))
        self.assertTrue(is_unc_path("//NAS/Respaldos"))
        self.assertFalse(is_unc_path(r"C:\Respaldos"))
        self.assertFalse(is_unc_path(r"Z:\Respaldos"))
        self.assertFalse(is_unc_path(""))

    def test_normalizes_slashes_and_trailing_backslash(self) -> None:
        self.assertEqual(normalize_unc_path("//NAS/Respaldos/Gestor/"), r"\\NAS\Respaldos\Gestor")
        self.assertEqual(normalize_unc_path(r"\\NAS\Respaldos\\Gestor\\"), r"\\NAS\Respaldos\Gestor")
        self.assertEqual(normalize_unc_path(r"\\NAS\Respaldos"), r"\\NAS\Respaldos")

    def test_share_root(self) -> None:
        self.assertEqual(unc_share_root(r"\\NAS\Respaldos\Gestor\Sub"), r"\\NAS\Respaldos")
        self.assertEqual(unc_share_root(r"\\NAS\Respaldos"), r"\\NAS\Respaldos")
        self.assertEqual(unc_share_root("//NAS/Respaldos/Sub"), r"\\NAS\Respaldos")
        self.assertIsNone(unc_share_root(r"\\NAS"))
        self.assertIsNone(unc_share_root("\\\\NAS\\"))
        self.assertIsNone(unc_share_root(r"C:\Respaldos"))


    def test_split_destination_path(self) -> None:
        self.assertEqual(
            split_destination_path(r"\\NAS\Respaldos\PC-Sergio"),
            (r"\\NAS\Respaldos", "PC-Sergio"),
        )
        self.assertEqual(
            split_destination_path(r"\\NAS\Respaldos"),
            ("", r"\\NAS\Respaldos"),
        )
        self.assertEqual(
            split_destination_path("//NAS/Respaldos/PC-Sergio/"),
            (r"\\NAS\Respaldos", "PC-Sergio"),
        )
        base, name = split_destination_path("/tmp/respaldos/PC-Sergio")
        self.assertEqual(name, "PC-Sergio")
        self.assertTrue(base.endswith("respaldos"))


class DataDirTests(unittest.TestCase):
    def test_windows_uses_localappdata(self) -> None:
        home = Path("/Users/ana")
        self.assertEqual(
            data_dir_for("win32", home, {"LOCALAPPDATA": r"C:\Users\ana\AppData\Local"}),
            Path(r"C:\Users\ana\AppData\Local") / "custodio-lan",
        )
        self.assertEqual(
            data_dir_for("win32", home, {}),
            home / "AppData" / "Local" / "custodio-lan",
        )

    def test_macos_uses_application_support(self) -> None:
        home = Path("/Users/ana")
        self.assertEqual(
            data_dir_for("darwin", home, {}),
            home / "Library" / "Application Support" / "custodio-lan",
        )

    def test_linux_fallback_uses_xdg_or_local_share(self) -> None:
        home = Path("/home/ana")
        self.assertEqual(
            data_dir_for("linux", home, {"XDG_DATA_HOME": "/data"}),
            Path("/data") / "custodio-lan",
        )
        self.assertEqual(
            data_dir_for("linux", home, {}),
            home / ".local" / "share" / "custodio-lan",
        )


if __name__ == "__main__":
    unittest.main()
