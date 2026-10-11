"""Bounded CSV and real XLSX (Office Open XML) writers for authorized report exports.

XLSX is written with the standard library (zip + SpreadsheetML) instead of a new dependency:
one RTL sheet, inline strings, integer numbers and a frozen header. Money stays integer rials;
values beyond Excel's exact-integer range are written as text so no digit is ever rounded.
"""

import csv
import io
import re
import zipfile
from collections.abc import Iterable, Iterator, Sequence
from datetime import datetime
from tempfile import SpooledTemporaryFile
from typing import IO
from uuid import UUID
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

import jdatetime

from flexvpn.business_reports import Column

TEHRAN = ZoneInfo("Asia/Tehran")
CHUNK = 64 * 1024
EXCEL_EXACT = 2**53 - 1
# Characters a spreadsheet may interpret as the start of a formula or a cell break.
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")
ILLEGAL_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")


def jalali_text(value: datetime) -> str:
    local = value.astimezone(TEHRAN)
    return str(jdatetime.datetime.fromgregorian(datetime=local).strftime("%Y/%m/%d %H:%M:%S"))


def guard_text(value: str) -> str:
    """Neutralize spreadsheet formula injection in free text (CSV/XLSX text cells)."""
    return "'" + value if value.startswith(FORMULA_PREFIXES) else value


def cell(column: Column, value: object) -> str | int | None:
    """Presentation value: integers stay integers; everything else becomes safe text."""
    if value is None:
        return None
    if column.kind in ("int", "money"):
        number = int(value)  # type: ignore[call-overload]
        return number if abs(number) <= EXCEL_EXACT else str(number)
    if column.kind == "bool":
        return "بله" if value else "خیر"
    if column.kind == "datetime" and isinstance(value, datetime):
        return jalali_text(value)
    if column.kind == "enum":
        return column.labels.get(str(value), str(value))
    if isinstance(value, UUID):
        return str(value)
    return guard_text(str(value))


def csv_stream(columns: Sequence[Column], rows: Iterable[Sequence[object]]) -> Iterator[bytes]:
    # A UTF-8 BOM makes spreadsheet applications read Persian text correctly.
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow([guard_text(column.label) for column in columns])
    yield ("﻿" + buffer.getvalue()).encode("utf-8")
    for row in rows:
        buffer.seek(0)
        buffer.truncate()
        writer.writerow(
            [
                "" if (value := cell(c, v)) is None else value
                for c, v in zip(columns, row, strict=True)
            ]
        )
        yield buffer.getvalue().encode("utf-8")


def _ref(index: int) -> str:
    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def _text_cell(ref: str, value: str, style: int) -> str:
    text = escape(ILLEGAL_XML.sub("", value))
    return f'<c r="{ref}" t="inlineStr" s="{style}"><is><t xml:space="preserve">{text}</t></is></c>'


CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
    '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
    '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
    "</Types>"
)
ROOT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
    "</Relationships>"
)
WORKBOOK_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
    '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
    "</Relationships>"
)
# Style 0 default, 1 bold header, 2 integer with thousands separators (built-in format 3).
STYLES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<fonts count="2"><font><sz val="11"/><name val="Tahoma"/></font>'
    '<font><b/><sz val="11"/><name val="Tahoma"/></font></fonts>'
    '<fills count="2"><fill><patternFill patternType="none"/></fill>'
    '<fill><patternFill patternType="gray125"/></fill></fills>'
    '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
    '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
    '<xf numFmtId="3" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
    "</cellXfs></styleSheet>"
)


def _workbook(sheet_name: str) -> str:
    name = escape(re.sub(r"[\[\]:*?/\\]", " ", sheet_name)[:31] or "Report")
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets><sheet name="{name}" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )


def write_xlsx(
    target: IO[bytes], sheet_name: str, columns: Sequence[Column], rows: Iterable[Sequence[object]]
) -> None:
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES)
        archive.writestr("_rels/.rels", ROOT_RELS)
        archive.writestr("xl/workbook.xml", _workbook(sheet_name))
        archive.writestr("xl/_rels/workbook.xml.rels", WORKBOOK_RELS)
        archive.writestr("xl/styles.xml", STYLES)
        with archive.open("xl/worksheets/sheet1.xml", "w") as sheet:
            sheet.write(
                b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                b'<sheetViews><sheetView rightToLeft="1" workbookViewId="0">'
                b'<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
                b"</sheetView></sheetViews><sheetData>"
            )
            header = "".join(
                _text_cell(f"{_ref(i)}1", column.label, 1) for i, column in enumerate(columns)
            )
            sheet.write(f'<row r="1">{header}</row>'.encode())
            for number, row in enumerate(rows, start=2):
                cells = []
                for index, (column, value) in enumerate(zip(columns, row, strict=True)):
                    shown = cell(column, value)
                    ref = f"{_ref(index)}{number}"
                    if shown is None:
                        continue
                    if isinstance(shown, int):
                        cells.append(f'<c r="{ref}" s="2"><v>{shown}</v></c>')
                    else:
                        cells.append(_text_cell(ref, shown, 0))
                sheet.write(f'<row r="{number}">{"".join(cells)}</row>'.encode())
            sheet.write(b"</sheetData></worksheet>")


def xlsx_stream(
    sheet_name: str, columns: Sequence[Column], rows: Iterable[Sequence[object]]
) -> Iterator[bytes]:
    # Spooled to a private temporary file past 8 MB, so memory stays bounded.
    with SpooledTemporaryFile(max_size=8 * 1024 * 1024) as buffer:
        write_xlsx(buffer, sheet_name, columns, rows)
        buffer.seek(0)
        while chunk := buffer.read(CHUNK):
            yield chunk
