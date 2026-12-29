"""Pruebas de operaciones de archivo sin borrado ni sobrescritura."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from gestor_backups.shared.file_ops import (
    append_json_line,
    append_line,
    create_unique_directory,
    finalize_partial,
    iter_json_lines,
    read_json,
    write_new_json,
    write_new_text,
)


class FileOpsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)

    def test_write_new_text_never_overwrites(self) -> None:
        target = self.root / "sub" / "archivo.txt"
        write_new_text(target, "hola")
        with self.assertRaises(FileExistsError):
            write_new_text(target, "otra cosa")
        self.assertEqual(target.read_text(encoding="utf-8"), "hola")

    def test_write_new_json_and_read(self) -> None:
        target = self.root / "datos.json"
        write_new_json(target, {"clave": "valor", "n": 1})
        self.assertEqual(read_json(target), {"clave": "valor", "n": 1})
        with self.assertRaises(FileExistsError):
            write_new_json(target, {"clave": "pisado"})
        self.assertEqual(read_json(target), {"clave": "valor", "n": 1})

    def test_append_line_and_jsonl_skip_corrupt(self) -> None:
        target = self.root / "historial.jsonl"
        append_line(target, "primera")
        append_json_line(target, {"evento": 1})
        with target.open("a", encoding="utf-8") as handle:
            handle.write("{corrupto\n")
        append_line(target, "ultima")
        self.assertEqual(
            target.read_text(encoding="utf-8").splitlines(),
            ["primera", '{"evento":1}', "{corrupto", "ultima"],
        )
        self.assertEqual(list(iter_json_lines(target)), [{"evento": 1}])
        # El archivo solo crece: el prefijo anterior permanece intacto.
        content_before = target.read_text(encoding="utf-8")
        append_json_line(target, {"evento": 2})
        self.assertTrue(target.read_text(encoding="utf-8").startswith(content_before))

    def test_iter_json_lines_missing_file_is_empty(self) -> None:
        self.assertEqual(list(iter_json_lines(self.root / "no-existe.jsonl")), [])

    def test_finalize_partial_refuses_existing_target(self) -> None:
        partial = self.root / "a.partial"
        target = self.root / "a.txt"
        write_new_text(partial, "parcial")
        write_new_text(target, "original")
        with self.assertRaises(FileExistsError):
            finalize_partial(partial, target)
        self.assertEqual(target.read_text(encoding="utf-8"), "original")
        self.assertEqual(partial.read_text(encoding="utf-8"), "parcial")

    def test_finalize_partial_moves_own_partial_to_new_path(self) -> None:
        partial = self.root / "a.partial"
        target = self.root / "a.txt"
        write_new_text(partial, "contenido")
        finalize_partial(partial, target)
        self.assertEqual(target.read_text(encoding="utf-8"), "contenido")
        self.assertFalse(partial.exists())

    def test_create_unique_directory_never_reuses_names(self) -> None:
        first = create_unique_directory(self.root, "copia")
        second = create_unique_directory(self.root, "copia")
        third = create_unique_directory(self.root, "copia")
        self.assertEqual(first.name, "copia")
        self.assertEqual(second.name, "copia_2")
        self.assertEqual(third.name, "copia_3")
        (first / "centinela.txt").write_text("no tocar", encoding="utf-8")
        self.assertEqual((first / "centinela.txt").read_text(encoding="utf-8"), "no tocar")


if __name__ == "__main__":
    unittest.main()
