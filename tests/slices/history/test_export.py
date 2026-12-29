"""Pruebas de exportación del historial a Excel (.xlsx)."""

from __future__ import annotations

import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from custodio_lan.slices.history.api import HistoryExportError, write_history_xlsx

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


class HistoryExportTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)

    def test_writes_valid_xlsx_with_headers_rows_and_types(self) -> None:
        path = self.root / "historial.xlsx"
        headers = ["Equipo", "Fecha", "Bytes", "Estado", "Error"]
        rows = [
            ["veoweb", "29/12/2026 12:40:32", 12345, "Éxito", ""],
            ["lopez", "29/12/2026 13:14:02", 45.5, "Fallo", "A & B <c> \"d\""],
            [None, "En curso", 0, "En curso", "línea1\nlínea2\x01"],
        ]
        write_history_xlsx(path, headers, rows)

        self.assertTrue(path.is_file())
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            self.assertIn("[Content_Types].xml", names)
            self.assertIn("_rels/.rels", names)
            self.assertIn("xl/workbook.xml", names)
            self.assertIn("xl/_rels/workbook.xml.rels", names)
            self.assertIn("xl/styles.xml", names)
            self.assertIn("xl/worksheets/sheet1.xml", names)
            workbook = ET.fromstring(archive.read("xl/workbook.xml"))
            sheet = workbook.find("m:sheets/m:sheet", _NS)
            assert sheet is not None
            self.assertEqual(sheet.attrib["name"], "Historial")
            sheet_root = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
            xml_rows = sheet_root.findall("m:sheetData/m:row", _NS)
            self.assertEqual(len(xml_rows), 4)
            header_cells = xml_rows[0].findall("m:c", _NS)
            self.assertEqual(len(header_cells), len(headers))
            self.assertEqual(header_cells[0].attrib.get("s"), "1")
            self.assertEqual(
                header_cells[0].find("m:is/m:t", _NS).text,  # type: ignore[union-attr]
                "Equipo",
            )

            first_row = xml_rows[1].findall("m:c", _NS)
            self.assertEqual(first_row[0].attrib["r"], "A2")
            self.assertEqual(first_row[0].attrib["t"], "inlineStr")
            self.assertEqual(first_row[0].find("m:is/m:t", _NS).text, "veoweb")  # type: ignore[union-attr]
            # Los números se guardan como números, no como texto.
            self.assertNotIn("t", first_row[2].attrib)
            self.assertEqual(first_row[2].find("m:v", _NS).text, "12345")  # type: ignore[union-attr]

            second_row = xml_rows[2].findall("m:c", _NS)
            self.assertNotIn("t", second_row[2].attrib)
            self.assertEqual(second_row[2].find("m:v", _NS).text, "45.5")  # type: ignore[union-attr]
            error_cell = second_row[4].find("m:is/m:t", _NS)
            assert error_cell is not None
            self.assertEqual(error_cell.text, 'A & B <c> "d"')

            third_row = xml_rows[3].findall("m:c", _NS)
            empty_text = third_row[0].find("m:is/m:t", _NS)
            assert empty_text is not None
            self.assertEqual(empty_text.text or "", "")
            self.assertEqual(
                third_row[4].find("m:is/m:t", _NS).text,  # type: ignore[union-attr]
                "línea1\nlínea2",
            )

    def test_existing_file_is_never_overwritten(self) -> None:
        path = self.root / "existente.xlsx"
        path.write_text("ORIGINAL", encoding="utf-8")
        with self.assertRaises(HistoryExportError) as context:
            write_history_xlsx(path, ["A"], [["B"]])
        self.assertIn("ya existe", str(context.exception))
        self.assertEqual(path.read_text(encoding="utf-8"), "ORIGINAL")

    def test_empty_headers_are_rejected(self) -> None:
        with self.assertRaises(HistoryExportError):
            write_history_xlsx(self.root / "vacio.xlsx", [], [])
        self.assertFalse((self.root / "vacio.xlsx").exists())

    def test_sheet_name_is_sanitized_and_escaped(self) -> None:
        path = self.root / "hoja.xlsx"
        write_history_xlsx(path, ["A"], [["B"]], sheet_name='Mi "hoja": [1]')
        with zipfile.ZipFile(path) as archive:
            workbook_text = archive.read("xl/workbook.xml").decode("utf-8")
        self.assertIn("Mi &quot;hoja&quot;", workbook_text)
        self.assertNotIn("[1]", workbook_text)


if __name__ == "__main__":
    unittest.main()
