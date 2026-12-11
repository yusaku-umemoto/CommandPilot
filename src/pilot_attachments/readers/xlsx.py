"""Excel（xlsx）。保存されている値だけを読む（数式は計算しない）。

- 共有文字列のふりがな（rPh）は除く。日付の書式を解いて ISO の形にする（1904 年起点も見る）。
- 隠したシートは区切りの 1 行目を ``[hidden sheet]`` にし、隠した行は行の頭に ``[hidden]`` を付ける（警告も立てる）。
- 出典は ``sheet`` と、その区切りに実際に入っているセルの範囲（``cell_range``）。シートとセルの範囲を選べる。
- 各行は ``行番号| 値 | 値 …`` の形（値は区切りの左端の列から並べる）。
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from ..collector import Collector
from ..errors import AttachmentError
from ..safexml import Node
from ..types import ExtractOptions
from ._ooxml import R, S, main_part, open_package, read_rels

_RANGE = re.compile(r"^([A-Za-z]{1,3})([1-9][0-9]*)(?::([A-Za-z]{1,3})([1-9][0-9]*))?$")
_CELL = re.compile(r"^([A-Z]+)([0-9]+)$")
_MAX_COL = 16384
_BUILTIN_DATE = frozenset({14, 15, 16, 17, 27, 28, 29, 30, 31, 36, 50, 51, 52, 53, 54, 55, 56, 57, 58})
_BUILTIN_TIME = frozenset({18, 19, 20, 21, 32, 33, 34, 35, 45, 46, 47})
_BUILTIN_DATETIME = frozenset({22})


def column_index(letters: str) -> int:
    value = 0
    for ch in letters.upper():
        value = value * 26 + (ord(ch) - 64)
    return value


def column_letters(index: int) -> str:
    letters = ""
    while index > 0:
        index, rest = divmod(index - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def parse_cell_range(text: str) -> tuple[int, int, int, int]:
    """``A1:F200``（または ``A1``）を ``(左の列, 上の行, 右の列, 下の行)`` にする。形が悪ければ invalid_options。"""
    match = _RANGE.match(text.strip())
    if not match:
        raise AttachmentError("invalid_options", {"field": "cell_range"})
    c1, r1 = column_index(match.group(1)), int(match.group(2))
    c2, r2 = (column_index(match.group(3)), int(match.group(4))) if match.group(3) else (c1, r1)
    if max(c1, c2) > _MAX_COL:
        raise AttachmentError("invalid_options", {"field": "cell_range"})
    return min(c1, c2), min(r1, r2), max(c1, c2), max(r1, r2)


def _classify_format(code: str) -> str | None:
    """独自の書式の文字から、日付（date）・時刻（time）・日付と時刻（datetime）・どれでもない（None）を決める。"""
    code = re.sub(r'"[^"]*"', "", code)
    code = re.sub(r"\\.", "", code)
    code = re.sub(r"\[(?![hHmMsS])[^\]]*\]", "", code)
    lowered = code.split(";")[0].lower()
    if "general" in lowered:
        return None
    has_time = "h" in lowered or "s" in lowered
    has_date = "y" in lowered or "d" in lowered or ("m" in lowered and not has_time)
    if has_date and has_time:
        return "datetime"
    if has_date:
        return "date"
    if has_time:
        return "time"
    return None


def _date_text(value: str, kind: str, epoch_1904: bool) -> str:
    try:
        serial = float(value)
        base = datetime(1904, 1, 1) if epoch_1904 else datetime(1899, 12, 30)
        moment = base + timedelta(days=serial) + timedelta(microseconds=500_000)
        moment = moment.replace(microsecond=0)
    except (ValueError, OverflowError):
        return value
    if kind == "date":
        return moment.strftime("%Y-%m-%d")
    if kind == "time":
        return moment.strftime("%H:%M:%S") if serial < 1 else moment.strftime("%Y-%m-%dT%H:%M:%S")
    return moment.strftime("%Y-%m-%dT%H:%M:%S")


def _rich_text(node: Node, namespace: str = S) -> str:
    """文字列の項目（si・is）の文。ふりがな（rPh）は読まない。"""
    parts: list[str] = []
    for child in node.children:
        if child.tag == namespace + "t":
            parts.append(child.text)
        elif child.tag == namespace + "r":
            parts.extend(t.text for t in child.findall(namespace + "t"))
    return "".join(parts)


class _Styles:
    def __init__(self, root: Node | None) -> None:
        self.kinds: list[str | None] = []
        if root is None:
            return
        custom: dict[int, str | None] = {}
        formats = root.find(S + "numFmts")
        for fmt in formats.findall(S + "numFmt") if formats is not None else []:
            try:
                custom[int(fmt.get("numFmtId") or "")] = _classify_format(fmt.get("formatCode") or "")
            except ValueError:
                continue
        xfs = root.find(S + "cellXfs")
        for xf in xfs.findall(S + "xf") if xfs is not None else []:
            try:
                number = int(xf.get("numFmtId") or "0")
            except ValueError:
                number = 0
            if number in custom:
                self.kinds.append(custom[number])
            elif number in _BUILTIN_DATE:
                self.kinds.append("date")
            elif number in _BUILTIN_TIME:
                self.kinds.append("time")
            elif number in _BUILTIN_DATETIME:
                self.kinds.append("datetime")
            else:
                self.kinds.append(None)

    def kind(self, index: str | None) -> str | None:
        try:
            return self.kinds[int(index)] if index is not None else None
        except (ValueError, IndexError):
            return None


def _cell_value(cell: Node, strings: list[str], styles: _Styles, epoch_1904: bool, collector: Collector) -> str:
    kind = cell.get("t")
    value_node = cell.find(S + "v")
    raw = value_node.text if value_node is not None else ""
    if kind == "inlineStr":
        inline = cell.find(S + "is")
        return _rich_text(inline) if inline is not None else ""
    if cell.find(S + "f") is not None and not raw.strip():
        collector.warn("formula_without_value")
        return ""
    if kind == "s":
        try:
            index = int(raw)
            return strings[index] if index >= 0 else ""  # 負の番号は後ろから数える意味にならないよう空にする
        except (ValueError, IndexError):
            return ""
    if kind == "b":
        return "TRUE" if raw.strip() == "1" else "FALSE"
    if kind in ("str", "e", "d"):
        return raw
    raw = raw.strip()
    date_kind = styles.kind(cell.get("s"))
    if raw and date_kind:
        return _date_text(raw, date_kind, epoch_1904)
    return raw


def _truthy(value: str | None) -> bool:
    return (value or "").lower() in ("1", "true")


def _read_sheet(
    collector: Collector,
    name: str,
    hidden: bool,
    root: Node,
    strings: list[str],
    styles: _Styles,
    epoch_1904: bool,
    window: tuple[int, int, int, int] | None,
) -> bool:
    data_node = root.find(S + "sheetData")
    if data_node is None:
        return True
    if hidden:
        collector.warn("hidden_sheet")
    step = collector.limits.section_lines
    rows: list[tuple[int, bool, dict[int, str]]] = []
    first_chunk = True

    def flush() -> bool:
        nonlocal first_chunk
        if not rows:
            return True
        low = min(min(cells) for _, _, cells in rows)
        high = max(max(cells) for _, _, cells in rows)
        lines: list[str] = []
        if hidden and first_chunk:
            lines.append("[hidden sheet]")
        for number, row_hidden, cells in rows:
            last = max(cells)
            values = [cells.get(col, "").replace("\n", " ") for col in range(low, last + 1)]
            lines.append(("[hidden] " if row_hidden else "") + f"{number}| " + " | ".join(values))
        rng = f"{column_letters(low)}{rows[0][0]}:{column_letters(high)}{rows[-1][0]}"
        rows.clear()
        first_chunk = False
        return collector.add_text("\n".join(lines), sheet=name, cell_range=rng)

    row_number = 0
    for row in data_node.findall(S + "row"):
        row_ref = row.get("r") or ""
        row_number = int(row_ref) if row_ref.isdigit() and len(row_ref) <= 9 else row_number + 1
        if window and not (window[1] <= row_number <= window[3]):
            if window[3] < row_number:
                break
            continue
        row_hidden = _truthy(row.get("hidden"))
        cells: dict[int, str] = {}
        column = 0
        for cell in row.findall(S + "c"):
            match = _CELL.match(cell.get("r") or "")
            if match and len(match.group(1)) > 3:  # Excel の列は XFD（16384）まで。桁が多い番地は、列の並びが際限なく伸びるので読まない
                continue
            column = column_index(match.group(1)) if match else column + 1
            if column > _MAX_COL:
                continue
            if window and not (window[0] <= column <= window[2]):
                continue
            value = _cell_value(cell, strings, styles, epoch_1904, collector).strip()
            if value:
                cells[column] = value
        if not cells:
            continue
        if row_hidden:
            collector.warn("hidden_rows")
        rows.append((row_number, row_hidden, cells))
        if len(rows) >= step and not flush():
            return False
    return flush()


def read(collector: Collector, data: bytes, options: ExtractOptions) -> None:
    package = open_package(data, collector)
    try:
        main = main_part(package, collector, "xl/workbook.xml", "/officeDocument")
        if not package.has(main):
            raise AttachmentError("broken_file", {"reason": "missing_main_part"})
        if any(name.startswith("xl/externalLinks/") for name in package.names):
            collector.warn("external_links_ignored")
        workbook = collector.parse_xml(package.read(main))
        rels = read_rels(package, collector, main)
        properties = workbook.find(S + "workbookPr")
        epoch_1904 = properties is not None and _truthy(properties.get("date1904"))

        strings: list[str] = []
        shared = next((rel.target for rel in rels.values() if rel.type.endswith("/sharedStrings") and rel.target), None)
        if shared:
            for item in collector.parse_xml(package.read(shared)).findall(S + "si"):
                strings.append(_rich_text(item))
        style_part = next((rel.target for rel in rels.values() if rel.type.endswith("/styles") and rel.target), None)
        styles = _Styles(collector.parse_xml(package.read(style_part)) if style_part else None)

        window = parse_cell_range(options.cell_range) if options.cell_range else None
        sheets_node = workbook.find(S + "sheets")
        sheets = sheets_node.findall(S + "sheet") if sheets_node is not None else []
        wanted = set(options.sheets) if options.sheets is not None else None
        if wanted is not None:
            known = {sheet.get("name") for sheet in sheets}
            if wanted - known:
                collector.warn("sheet_not_found")
        for sheet in sheets:
            name = sheet.get("name") or ""
            if wanted is not None and name not in wanted:
                continue
            rel = rels.get(sheet.get(R + "id") or "")
            if rel is None or not rel.target or not rel.type.endswith("/worksheet") or not package.has(rel.target):
                continue
            hidden = (sheet.get("state") or "visible") in ("hidden", "veryHidden")
            root = collector.parse_xml(package.read(rel.target))
            if not _read_sheet(collector, name, hidden, root, strings, styles, epoch_1904, window):
                return
    finally:
        package.close()
