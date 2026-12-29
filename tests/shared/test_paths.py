"""Pruebas de utilidades de rutas UNC."""

from __future__ import annotations

import unittest

from gestor_backups.shared.paths import (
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


if __name__ == "__main__":
    unittest.main()
