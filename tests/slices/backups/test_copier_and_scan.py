"""Pruebas de copia exclusiva, verificación y escaneo sin seguir enlaces."""

from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path

from custodio_lan.slices.backups.api import (
    BackupCancelledError,
    BackupScanError,
    DestinationExistsError,
    ExclusiveFileCopier,
    SourceSpec,
    scan_source,
)


class ExclusiveFileCopierTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.source = self.root / "origen.txt"
        self.source.write_text("datos importantes", encoding="utf-8")
        self.copier = ExclusiveFileCopier(chunk_size=4)

    def test_copy_verified_creates_identical_file_and_cleans_staging_by_rename(self) -> None:
        staging = self.root / "run" / ".staging" / "x.partial"
        final = self.root / "run" / "data" / "origen.txt"
        outcome = self.copier.copy_verified(self.source, staging, final)
        self.assertEqual(final.read_text(encoding="utf-8"), "datos importantes")
        self.assertFalse(staging.exists())
        self.assertEqual(outcome.size, len("datos importantes"))
        self.assertEqual(outcome.sha256, hashlib.sha256(b"datos importantes").hexdigest())

    def test_existing_final_is_never_overwritten(self) -> None:
        staging = self.root / "run" / ".staging" / "x.partial"
        final = self.root / "run" / "data" / "origen.txt"
        final.parent.mkdir(parents=True, exist_ok=True)
        final.write_text("ORIGINAL", encoding="utf-8")
        with self.assertRaises(DestinationExistsError):
            self.copier.copy_verified(self.source, staging, final)
        self.assertEqual(final.read_text(encoding="utf-8"), "ORIGINAL")
        # El parcial propio no se borra.
        self.assertEqual(staging.read_text(encoding="utf-8"), "datos importantes")

    def test_cancel_during_copy_raises_and_keeps_partial(self) -> None:
        source = self.root / "grande.bin"
        source.write_bytes(b"abcdefghij")
        staging = self.root / "run-cancel" / ".staging" / "x.partial"
        final = self.root / "run-cancel" / "data" / "grande.bin"
        checks = {"count": 0}

        def cancel_check() -> bool:
            checks["count"] += 1
            return checks["count"] > 2

        with self.assertRaises(BackupCancelledError):
            self.copier.copy_verified(
                source, staging, final, cancel_check=cancel_check
            )
        self.assertFalse(final.exists())
        self.assertEqual(staging.read_bytes(), b"abcd")

    def test_existing_staging_is_never_overwritten(self) -> None:
        staging = self.root / "run" / ".staging" / "x.partial"
        final = self.root / "run" / "data" / "origen.txt"
        staging.parent.mkdir(parents=True, exist_ok=True)
        staging.write_text("PARCIAL PREVIO", encoding="utf-8")
        with self.assertRaises(DestinationExistsError):
            self.copier.copy_verified(self.source, staging, final)
        self.assertEqual(staging.read_text(encoding="utf-8"), "PARCIAL PREVIO")
        self.assertFalse(final.exists())


class ScanSourceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.source = self.root / "Origen"
        self.source.mkdir()

    def test_scan_returns_regular_files_with_relative_paths(self) -> None:
        (self.source / "b.txt").write_text("b", encoding="utf-8")
        (self.source / "sub").mkdir()
        (self.source / "sub" / "a.txt").write_text("a", encoding="utf-8")
        (self.source / ".oculto").write_text("h", encoding="utf-8")
        (self.source / "vacia").mkdir()
        result = scan_source(SourceSpec("src-1", self.source))
        self.assertEqual(
            [item.relative_path for item in result.files],
            [".oculto", "b.txt", "sub/a.txt"],
        )
        self.assertEqual(result.skipped_links, 0)
        self.assertTrue(all(item.source_id == "src-1" for item in result.files))
        self.assertTrue(all(item.origin_path == str(self.source) for item in result.files))

    def test_missing_source_raises_scan_error(self) -> None:
        with self.assertRaises(BackupScanError):
            scan_source(SourceSpec("src-1", self.root / "no-existe"))

    def test_scan_skips_dependency_cache_and_system_files(self) -> None:
        (self.source / "documento.txt").write_text("dato", encoding="utf-8")
        for ignored_dir in ("node_modules", "__pycache__", ".git", ".venv", ".cache"):
            folder = self.source / ignored_dir
            folder.mkdir()
            (folder / "archivo.txt").write_text("no respaldar", encoding="utf-8")
        deep = self.source / "proyecto" / "node_modules" / "pkg"
        deep.mkdir(parents=True)
        (deep / "index.js").write_text("x", encoding="utf-8")
        (self.source / "proyecto" / "real.txt").write_text("sí", encoding="utf-8")
        (self.source / ".DS_Store").write_text("x", encoding="utf-8")
        (self.source / "Thumbs.db").write_text("x", encoding="utf-8")

        result = scan_source(SourceSpec("src-1", self.source))

        self.assertEqual(
            [item.relative_path for item in result.files],
            ["documento.txt", "proyecto/real.txt"],
        )
        self.assertEqual(result.skipped_ignored, 8)

    def test_scan_inside_ignored_named_root_still_copies_it(self) -> None:
        base = self.root / "node_modules"
        base.mkdir()
        (base / "paquete.js").write_text("contenido", encoding="utf-8")
        result = scan_source(SourceSpec("src-1", base))
        self.assertEqual([item.relative_path for item in result.files], ["paquete.js"])

    def test_symlinks_are_not_followed(self) -> None:
        outside = self.root / "fuera"
        outside.mkdir()
        (outside / "secreto.txt").write_text("no debe respaldarse", encoding="utf-8")
        (self.source / "real.txt").write_text("real", encoding="utf-8")
        try:
            os.symlink(outside, self.source / "enlace_dir", target_is_directory=True)
            os.symlink(outside / "secreto.txt", self.source / "enlace.txt")
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"No se pudieron crear enlaces simbólicos en este entorno: {exc}")
        result = scan_source(SourceSpec("src-1", self.source))
        self.assertEqual([item.relative_path for item in result.files], ["real.txt"])
        self.assertEqual(result.skipped_links, 2)


if __name__ == "__main__":
    unittest.main()
