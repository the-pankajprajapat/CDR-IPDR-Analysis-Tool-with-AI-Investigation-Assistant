"""Content-based file-type detection and readers.

The real format is detected from the file *content* (magic bytes / markup), never trusted from the extension:
operator and LEA portals often send HTML pages or XML named ".xls", text files named ".dat" / without extension,
LibreOffice users send ".ods", and several files are often zipped together.

  sniff(path)            -> format code ("xlsx", "xls", "ods", "xmlss", "html", "json", "csv", "zip", "gzip", ...)
  read_any(path, max_rows, score_fn) -> (rows, meta)   meta = {format, format_label, sheet, sheets}
  unwrap_gzip(path)      -> decompress a .gz upload in place
  zip_members(path)      -> list of (name, bytes) of the data files inside a ZIP archive
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import os
import re
import shutil
import zipfile
from datetime import datetime
from html.parser import HTMLParser
from xml.etree import ElementTree as ET

FORMAT_LABELS = {
    "xlsx": "Excel workbook (.xlsx)",
    "xls": "Excel 97-2003 workbook (.xls)",
    "ods": "OpenDocument / LibreOffice spreadsheet (.ods)",
    "xmlss": "Excel 2003 XML spreadsheet",
    "html": "HTML table (web page saved as Excel)",
    "json": "JSON data",
    "csv": "Delimited text (CSV / TSV / TXT)",
    "zip": "ZIP archive",
    "gzip": "GZIP-compressed file",
}
EXT = {"xlsx": "xlsx", "xls": "xls", "ods": "ods", "xmlss": "xml", "html": "htm", "json": "json", "csv": "csv",
       "zip": "zip", "gzip": "gz"}
SPREADSHEET = {"xlsx", "xls", "ods", "xmlss"}
BINARY_SIGNATURES = [
    (b"%PDF", "a PDF document"), (b"\x89PNG", "a PNG image"), (b"\xff\xd8\xff", "a JPEG image"), (b"GIF8", "a GIF image"),
    (b"MZ", "a Windows program"), (b"\x7fELF", "a Linux program"), (b"Rar!", "a RAR archive"),
    (b"7z\xbc\xaf\x27\x1c", "a 7-Zip archive"), (b"{\\rtf", "an RTF document"),
]
SS_NS = "urn:schemas-microsoft-com:office:spreadsheet"
MAX_SCAN_ROWS = 30
MAX_ODS_REPEAT = 200  # LibreOffice writes "repeat this empty cell 16 000 times" for the rest of the row


class UnsupportedFile(ValueError):
    pass


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------
def decode_text(raw: bytes) -> str:
    """Decode text: BOMs first, UTF-16 only when the bytes look like it, then UTF-8, Windows-1252, Latin-1."""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    head = raw[:4000]
    if head and head.count(b"\x00") > len(head) // 4:  # UTF-16 without BOM
        even_nulls = head[0::2].count(b"\x00")
        return raw.decode("utf-16-be" if even_nulls > head[1::2].count(b"\x00") else "utf-16-le", errors="replace")
    for enc in ("utf-8", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def _looks_binary(head: bytes) -> bool:
    if not head:
        return False
    if head.startswith((b"\xff\xfe", b"\xfe\xff")) or head.count(b"\x00") > len(head) // 4:
        return False  # UTF-16 text
    ctrl = sum(1 for b in head if b < 9 or 13 < b < 32)
    return ctrl > len(head) * 0.05


def sniff(path: str) -> str:
    with open(path, "rb") as f:
        head = f.read(16384)
    if not head.strip():
        raise UnsupportedFile("The file is empty.")
    if head.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        try:
            with zipfile.ZipFile(path) as z:
                names = set(z.namelist())
                if "xl/workbook.xml" in names:
                    return "xlsx"
                if "mimetype" in names and z.read("mimetype").startswith(b"application/vnd.oasis.opendocument.spreadsheet"):
                    return "ods"
                if "word/document.xml" in names:
                    raise UnsupportedFile("This is a Word document. Please send the records as Excel or CSV.")
                return "zip"
        except zipfile.BadZipFile:
            raise UnsupportedFile("The file looks like a damaged ZIP / Excel file.")
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "xls"
    if head[:2] == b"\x1f\x8b":
        return "gzip"
    for sig, what in BINARY_SIGNATURES:
        if what and head.startswith(sig):
            hint = " If it is a scanned/printed CDR, ask the operator for the Excel or CSV version." if "PDF" in what or "image" in what else ""
            raise UnsupportedFile(f"This file is {what}, not a data table.{hint}")
    if _looks_binary(head):
        raise UnsupportedFile("This is not a text or spreadsheet file (unknown binary format).")
    text = decode_text(head).lstrip("\ufeff \t\r\n")
    low = text[:4000].lower()
    if low.startswith("<"):
        if SS_NS in text or "<ss:workbook" in low or ("<workbook" in low and "spreadsheet" in low):
            return "xmlss"
        if "<table" in low or "<html" in low or "<!doctype html" in low or "<tr" in low:
            return "html"
        if low.startswith("<?xml"):
            raise UnsupportedFile("This XML file is not an Excel spreadsheet.")
    if low[:1] in ("[", "{"):
        return "json"
    return "csv"


# ---------------------------------------------------------------------------
# Readers (each returns a list of sheets: [(name, rows)])
# ---------------------------------------------------------------------------
def _fmt_dt(v: datetime) -> str:
    return v.strftime("%Y-%m-%d %H:%M:%S")


def _cell(c) -> str:
    if c is None:
        return ""
    if isinstance(c, datetime):
        return _fmt_dt(c)
    if isinstance(c, float) and c.is_integer():
        return str(int(c))
    return str(c).strip()


def _read_csv(path, max_rows):
    text = decode_text(open(path, "rb").read())
    sample = text[:20000]
    try:
        delim = csv.Sniffer().sniff(sample, delimiters=",;|\t").delimiter
    except csv.Error:
        delim = max([",", ";", "|", "\t"], key=lambda d: sample.count(d))
    rows = []
    for r in csv.reader(io.StringIO(text), delimiter=delim):
        rows.append([c.strip() for c in r])
        if max_rows and len(rows) >= max_rows:
            break
    return [(None, rows)]


def _xlsx_sheets(path, max_rows, score_fn):
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        names = wb.sheetnames
        pick = 0
        if len(names) > 1 and score_fn:
            scores = []
            for ws in wb.worksheets:
                top = [[_cell(c) for c in r] for _, r in zip(range(MAX_SCAN_ROWS), ws.iter_rows(values_only=True))]
                scores.append(max((score_fn(r) for r in top), default=0))
            pick = max(range(len(names)), key=lambda i: (scores[i], -i))
        rows = []
        for r in wb.worksheets[pick].iter_rows(values_only=True):
            rows.append([_cell(c) for c in r])
            if max_rows and len(rows) >= max_rows:
                break
        return names, pick, rows
    finally:
        wb.close()


def _xls_sheets(path, max_rows, score_fn):
    import xlrd
    book = xlrd.open_workbook(path)

    def row(sh, i):
        out = []
        for c in sh.row(i):
            if c.ctype == xlrd.XL_CELL_DATE:
                try:
                    out.append(_fmt_dt(xlrd.xldate_as_datetime(c.value, book.datemode)))
                    continue
                except Exception:
                    pass
            out.append(_cell(c.value))
        return out
    sheets = book.sheets()
    pick = 0
    if len(sheets) > 1 and score_fn:
        scores = [max((score_fn(row(sh, i)) for i in range(min(sh.nrows, MAX_SCAN_ROWS))), default=0) for sh in sheets]
        pick = max(range(len(sheets)), key=lambda i: (scores[i], -i))
    sh = sheets[pick]
    n = sh.nrows if not max_rows else min(sh.nrows, max_rows)
    return [s.name for s in sheets], pick, [row(sh, i) for i in range(n)]


class _TableHTML(HTMLParser):
    """Collects every <tr> of every table, in document order (title tables above the data table become preamble)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self.row, self.cell, self.span = [], None, None, 1
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag == "tr":
            self._end_row()
            self.row = []
        elif tag in ("td", "th"):
            self._end_cell()
            if self.row is None:
                self.row = []
            self.cell = []
            try:
                self.span = max(1, min(50, int(dict(attrs).get("colspan") or 1)))
            except ValueError:
                self.span = 1
        elif tag == "br" and self.cell is not None:
            self.cell.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag in ("td", "th"):
            self._end_cell()
        elif tag in ("tr", "table"):
            self._end_row()

    def handle_data(self, data):
        if self.cell is not None and not self.skip:
            self.cell.append(data)

    def _end_cell(self):
        if self.cell is not None:
            self.row.append(re.sub(r"\s+", " ", "".join(self.cell)).strip())
            self.row.extend([""] * (self.span - 1))
            self.cell, self.span = None, 1

    def _end_row(self):
        self._end_cell()
        if self.row is not None:
            self.rows.append(self.row)
            self.row = None


def _read_html(path, max_rows):
    p = _TableHTML()
    p.feed(decode_text(open(path, "rb").read()))
    p.close()
    p._end_row()
    rows = p.rows[:max_rows] if max_rows else p.rows
    return [(None, rows)]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _read_xmlss(path):
    root = ET.parse(path).getroot()
    sheets = []
    for ws in root.iter():
        if _local(ws.tag) != "Worksheet":
            continue
        name = next((v for k, v in ws.attrib.items() if _local(k) == "Name"), None)
        rows = []
        for r in ws.iter():
            if _local(r.tag) != "Row":
                continue
            out = []
            for c in r:
                if _local(c.tag) != "Cell":
                    continue
                idx = next((v for k, v in c.attrib.items() if _local(k) == "Index"), None)
                if idx and idx.isdigit():
                    out.extend([""] * max(0, int(idx) - 1 - len(out)))
                data = next((d for d in c if _local(d.tag) == "Data"), None)
                val = "".join(data.itertext()).strip() if data is not None else ""
                if data is not None and any(_local(k) == "Type" and v == "DateTime" for k, v in data.attrib.items()):
                    val = val.replace("T", " ").split(".")[0]
                out.append(val)
            rows.append(out)
        sheets.append((name, rows))
    return sheets


def _read_ods(path):
    T = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
    O = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
    TX = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("content.xml"))
    sheets = []
    for tb in root.iter(f"{{{T}}}table"):
        rows = []
        for r in tb.iter(f"{{{T}}}table-row"):
            out = []
            for c in r:
                if _local(c.tag) not in ("table-cell", "covered-table-cell"):
                    continue
                vt = c.get(f"{{{O}}}value-type")
                if vt == "date":
                    val = (c.get(f"{{{O}}}date-value") or "").replace("T", " ").split(".")[0]
                elif vt in ("float", "percentage", "currency"):
                    val = _cell(float(c.get(f"{{{O}}}value") or 0)) if c.get(f"{{{O}}}value") else ""
                else:
                    val = "\n".join("".join(p.itertext()) for p in c.iter(f"{{{TX}}}p")).strip()
                rep = int(c.get(f"{{{T}}}number-columns-repeated") or 1)
                out.extend([val] * min(rep, MAX_ODS_REPEAT if not val else rep))
            while out and out[-1] == "":
                out.pop()
            rep_rows = int(r.get(f"{{{T}}}number-rows-repeated") or 1)
            rows.extend([out] * (min(rep_rows, 5) if not out else rep_rows))
        while rows and not rows[-1]:
            rows.pop()
        sheets.append((tb.get(f"{{{T}}}name"), rows))
    return sheets


def _read_json(path, max_rows):
    data = json.loads(decode_text(open(path, "rb").read()))
    if isinstance(data, dict):  # {"records": [...]} / {"data": [...]} - take the largest list
        lists = [v for v in data.values() if isinstance(v, list)]
        if not lists:
            data = [data]
        else:
            data = max(lists, key=len)
    if not isinstance(data, list) or not data:
        raise UnsupportedFile("The JSON file does not contain a list of records.")
    if all(isinstance(x, list) for x in data):
        rows = [[_cell(c) for c in x] for x in data]
    elif all(isinstance(x, dict) for x in data):
        keys: list[str] = []
        for x in data[:2000]:
            for k in x:
                if k not in keys:
                    keys.append(k)
        rows = [keys] + [[_cell(x.get(k)) if not isinstance(x.get(k), (dict, list)) else json.dumps(x.get(k)) for k in keys]
                         for x in data]
    else:
        raise UnsupportedFile("The JSON file does not contain a list of records.")
    return [(None, rows[:max_rows] if max_rows else rows)]


def _pick(sheets, score_fn):
    if len(sheets) <= 1 or not score_fn:
        return 0
    scores = [max((score_fn(r) for r in rows[:MAX_SCAN_ROWS]), default=0) for _, rows in sheets]
    return max(range(len(sheets)), key=lambda i: (scores[i], -i))


def read_any(path: str, max_rows: int | None = None, score_fn=None) -> tuple[list[list[str]], dict]:
    fmt = sniff(path)
    if fmt in ("zip", "gzip"):
        raise UnsupportedFile("Archives must be unpacked first.")
    names, pick = [None], 0
    if fmt == "xlsx":
        names, pick, rows = _xlsx_sheets(path, max_rows, score_fn)
    elif fmt == "xls":
        names, pick, rows = _xls_sheets(path, max_rows, score_fn)
    else:
        sheets = {"ods": lambda: _read_ods(path), "xmlss": lambda: _read_xmlss(path), "html": lambda: _read_html(path, max_rows),
                  "json": lambda: _read_json(path, max_rows), "csv": lambda: _read_csv(path, max_rows)}[fmt]()
        if not sheets:
            raise UnsupportedFile("No table found in the file.")
        pick = _pick(sheets, score_fn)
        names = [n for n, _ in sheets]
        rows = sheets[pick][1]
        if max_rows:
            rows = rows[:max_rows]
    meta = {"format": fmt, "format_label": FORMAT_LABELS[fmt],
            "sheet": names[pick] if fmt in SPREADSHEET else None,
            "sheets": [n for n in names if n] if fmt in SPREADSHEET else []}
    return rows, meta


# ---------------------------------------------------------------------------
# Archives
# ---------------------------------------------------------------------------
def unwrap_gzip(path: str, limit: int) -> None:
    """Replace a .gz file by its decompressed content (refuses to grow beyond `limit` bytes)."""
    tmp = path + ".un"
    size = 0
    with gzip.open(path, "rb") as src, open(tmp, "wb") as dst:
        while chunk := src.read(1 << 20):
            size += len(chunk)
            if size > limit:
                dst.close()
                os.remove(tmp)
                raise UnsupportedFile("The compressed file is too large when unpacked.")
            dst.write(chunk)
    shutil.move(tmp, path)


def zip_members(path: str, limit: int, max_files: int = 100) -> list[tuple[str, bytes]]:
    """Data files inside a ZIP (folders, hidden files and macOS metadata skipped)."""
    out, total = [], 0
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            name = info.filename
            base = os.path.basename(name.rstrip("/"))
            if info.is_dir() or not base or base.startswith((".", "~$")) or "__MACOSX" in name:
                continue
            if info.flag_bits & 0x1:
                raise UnsupportedFile("The ZIP file is password-protected. Please unzip it first.")
            if info.file_size > limit:
                raise UnsupportedFile(f"'{base}' inside the ZIP is larger than the upload limit.")
            total += info.file_size
            if total > limit * 4 or len(out) >= max_files:
                raise UnsupportedFile("The ZIP file contains too much data – please upload fewer files at a time.")
            out.append((base, z.read(info)))
    if not out:
        raise UnsupportedFile("The ZIP file is empty.")
    return out
