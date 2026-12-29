"""Exportación del historial a un libro `.xlsx` con la biblioteca estándar.

Genera un paquete Office Open XML mínimo (una hoja con encabezados y filas)
usando `zipfile` y XML, sin dependencias externas. El archivo se crea en modo
exclusivo: si ya existe, nunca se sobrescribe.
"""

from __future__ import annotations

import math
import re
import zipfile
from collections.abc import Sequence
from pathlib import Path
from xml.sax.saxutils import escape

from custodio_lan.shared.file_ops import ensure_directory
from custodio_lan.slices.history.models import HistoryError

_ILLEGAL_XML_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_MAX_CELL_TEXT = 32000

_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/xl/workbook.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
    '<Override PartName="/xl/worksheets/sheet1.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
    '<Override PartName="/xl/styles.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
    "</Types>"
)
_ROOT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="xl/workbook.xml"/>'
    "</Relationships>"
)
_WORKBOOK_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
    'Target="worksheets/sheet1.xml"/>'
    '<Relationship Id="rId2" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
    'Target="styles.xml"/>'
    "</Relationships>"
)
_STYLES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<fonts count="2">'
    '<font><sz val="11"/><name val="Calibri"/></font>'
    '<font><b/><sz val="11"/><name val="Calibri"/></font>'
    "</fonts>"
    '<fills count="3">'
    '<fill><patternFill patternType="none"/></fill>'
    '<fill><patternFill patternType="gray125"/></fill>'
    '<fill><patternFill patternType="solid">'
    '<fgColor rgb="FFD9EAF7"/><bgColor indexed="64"/>'
    "</patternFill></fill>"
    "</fills>"
    '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="2">'
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
    '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>'
    "</cellXfs>"
    '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
    "</styleSheet>"
)


class HistoryExportError(HistoryError):
    """No se pudo crear el libro de Excel del historial."""


def _clean_text(value: object) -> str:
    text = "" if value is None else str(value)
    text = _ILLEGAL_XML_CHARS.sub("", text)
    if len(text) > _MAX_CELL_TEXT:
        text = text[:_MAX_CELL_TEXT]
    return text


def _column_letter(index: int) -> str:
    letters = ""
    index += 1
    while index > 0:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def _cell_xml(reference: str, value: object, *, header: bool = False) -> str:
    style = ' s="1"' if header else ""
    if isinstance(value, bool):
        value = "Sí" if value else "No"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if isinstance(value, float) and not math.isfinite(value):
            return _cell_xml(reference, str(value), header=header)
        return f'<c r="{reference}"{style}><v>{value}</v></c>'
    text = _clean_text(value)
    preserve = (
        ' xml:space="preserve"'
        if text != text.strip() or "\n" in text or "\r" in text
        else ""
    )
    return (
        f'<c r="{reference}" t="inlineStr"{style}>'
        f"<is><t{preserve}>{escape(text)}</t></is></c>"
    )


def _sheet_xml(
    headers: Sequence[str],
    rows: Sequence[Sequence[object]],
) -> str:
    column_count = len(headers)
    widths = [max(10, min(45, len(_clean_text(header)) + 2)) for header in headers]
    for row in rows[:200]:
        values = list(row)
        for index in range(column_count):
            value = values[index] if index < len(values) else ""
            first_line = _clean_text(value).splitlines()[0] if _clean_text(value) else ""
            widths[index] = max(widths[index], min(50, len(first_line) + 2))
    cols_xml = "".join(
        f'<col min="{index + 1}" max="{index + 1}" width="{width}" customWidth="1"/>'
        for index, width in enumerate(widths)
    )

    xml_rows: list[str] = []
    header_cells = "".join(
        _cell_xml(f"{_column_letter(index)}1", header, header=True)
        for index, header in enumerate(headers)
    )
    xml_rows.append(f'<row r="1">{header_cells}</row>')
    for row_number, row in enumerate(rows, start=2):
        values = list(row)
        cells = "".join(
            _cell_xml(
                f"{_column_letter(index)}{row_number}",
                values[index] if index < len(values) else "",
            )
            for index in range(column_count)
        )
        xml_rows.append(f'<row r="{row_number}">{cells}</row>')
    last_column = _column_letter(column_count - 1)
    last_row = len(rows) + 1
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<dimension ref="A1:{last_column}{last_row}"/>'
        '<sheetViews><sheetView workbookViewId="0">'
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        "</sheetView></sheetViews>"
        '<sheetFormatPr defaultRowHeight="15"/>'
        f"<cols>{cols_xml}</cols>"
        f"<sheetData>{''.join(xml_rows)}</sheetData>"
        "</worksheet>"
    )


def _workbook_xml(sheet_name: str) -> str:
    cleaned = re.sub(r"[\[\]:*?/\\]", " ", sheet_name).strip() or "Historial"
    cleaned = cleaned[:31]
    safe_name = escape(cleaned, {'"': "&quot;"})
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets><sheet name="{safe_name}" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )


def write_history_xlsx(
    path: Path,
    headers: Sequence[str],
    rows: Sequence[Sequence[object]],
    sheet_name: str = "Historial",
) -> None:
    """Crea un `.xlsx` nuevo con los encabezados y filas indicados.

    Lanza `HistoryExportError` si el archivo ya existe o no se puede escribir.
    """
    if not headers:
        raise HistoryExportError("El historial no tiene columnas para exportar.")
    try:
        ensure_directory(path.parent)
        archive = zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED)
    except FileExistsError as exc:
        raise HistoryExportError(
            f"El archivo ya existe y no se sobrescribe: {path}"
        ) from exc
    except OSError as exc:
        raise HistoryExportError(f"No se pudo crear el archivo Excel: {exc}") from exc
    try:
        with archive:
            archive.writestr("[Content_Types].xml", _CONTENT_TYPES)
            archive.writestr("_rels/.rels", _ROOT_RELS)
            archive.writestr("xl/workbook.xml", _workbook_xml(sheet_name))
            archive.writestr("xl/_rels/workbook.xml.rels", _WORKBOOK_RELS)
            archive.writestr("xl/styles.xml", _STYLES)
            archive.writestr("xl/worksheets/sheet1.xml", _sheet_xml(headers, rows))
    except OSError as exc:
        raise HistoryExportError(f"No se pudo escribir el archivo Excel: {exc}") from exc
