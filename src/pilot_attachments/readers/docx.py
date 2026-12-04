"""Word（docx）。本文・表・コンテンツ コントロール・ヘッダー・フッター・脚注・文末脚注・テキストボックスを読む。

- 出典は ``part``（body・header1・footer1・footnotes・endnotes）と、段落の番号（``line_start``・``line_end``。1 から数える）。
- mc:AlternateContent は mc:Choice だけを読み、mc:Fallback は飛ばす（テキストボックスの二重を防ぐ）。
- テキストボックス（w:txbxContent）の文は外の段落の文に混ぜず、図形の区切りとして別に出す（``shape_id`` は wp:docPr の id）。
"""

from __future__ import annotations

import posixpath
from dataclasses import dataclass

from ..collector import Collector
from ..errors import AttachmentError
from ..safexml import Node
from ..types import ExtractOptions
from ._ooxml import MC, VML, W, WP, main_part, open_package, read_rels

_SKIP = frozenset(
    W + name for name in ("pPr", "rPr", "sdtPr", "tblPr", "trPr", "tcPr", "instrText", "delText", "sectPr", "tblGrid", "fldChar")
)
_SHAPES = frozenset(VML + name for name in ("shape", "rect", "roundrect", "oval", "textbox"))


@dataclass
class _Unit:
    start: int  # 段落の番号（始め）
    end: int  # 段落の番号（終わり）
    text: str


@dataclass
class _Box:
    shape_id: str | None
    host: int  # テキストボックスがある段落の番号
    content: Node


class _Walker:
    def __init__(self) -> None:
        self.count = 0  # 段落の通し番号（空の段落も数える）
        self.boxes: list[_Box] = []

    def text_of(self, node: Node, shape_id: str | None, host: int) -> str:
        """段落の中の文。テキストボックスの中身は ``boxes`` に取っておき、ここには混ぜない。"""
        out: list[str] = []
        stack: list[tuple[Node, str | None]] = [(node, shape_id)]
        while stack:
            current, shape = stack.pop()
            tag = current.tag
            if tag == W + "t":
                out.append(current.text)
                continue
            if tag == W + "tab":
                out.append("\t")
                continue
            if tag in (W + "br", W + "cr"):
                out.append("\n")
                continue
            if tag == W + "noBreakHyphen":
                out.append("-")
                continue
            if tag in _SKIP or tag == MC + "Fallback":
                continue
            if tag == W + "txbxContent":
                self.boxes.append(_Box(shape, host, current))
                continue
            if tag in (WP + "inline", WP + "anchor"):
                doc_pr = current.find(WP + "docPr")
                if doc_pr is not None and doc_pr.get("id"):
                    shape = doc_pr.get("id")
            elif tag in _SHAPES and current.get("id"):
                shape = current.get("id")
            children = current.children
            if tag == MC + "AlternateContent":
                children = [child for child in children if child.tag == MC + "Choice"]
            for child in reversed(children):
                stack.append((child, shape))
        return "".join(out)

    def paragraph(self, node: Node) -> _Unit:
        self.count += 1
        number = self.count
        return _Unit(number, number, self.text_of(node, None, number))

    def blocks(self, container: Node) -> list[_Unit]:
        """本文・セル・ヘッダーなどの中身を、段落と表の行の並びにする。"""
        units: list[_Unit] = []
        for child in container.children:
            tag = child.tag
            if tag == W + "p":
                units.append(self.paragraph(child))
            elif tag == W + "tbl":
                units.extend(self.table(child))
            elif tag == W + "sdt":
                content = child.find(W + "sdtContent")
                if content is not None:
                    units.extend(self.blocks(content))
            elif tag == MC + "AlternateContent":
                for choice in child.findall(MC + "Choice"):
                    units.extend(self.blocks(choice))
            elif tag in (W + "ins", W + "moveTo", W + "customXml", W + "smartTag"):
                units.extend(self.blocks(child))
        return units

    def table(self, table: Node) -> list[_Unit]:
        rows: list[_Unit] = []
        for row in table.findall(W + "tr"):
            cells: list[str] = []
            first = self.count + 1
            for cell in row.children:
                if cell.tag == W + "tc":
                    cells.append(" ".join(" ".join(u.text.split()) for u in self.blocks(cell) if u.text.strip()))
                elif cell.tag == W + "sdt":
                    content = cell.find(W + "sdtContent")
                    for inner in content.findall(W + "tc") if content is not None else []:
                        cells.append(" ".join(" ".join(u.text.split()) for u in self.blocks(inner) if u.text.strip()))
            rows.append(_Unit(first, max(self.count, first), " | ".join(cells)))
        return rows


def _emit(collector: Collector, part: str, units: list[_Unit]) -> bool:
    step = collector.limits.section_lines
    for index in range(0, len(units), step):
        chunk = units[index : index + step]
        text = "\n".join(unit.text for unit in chunk if unit.text.strip())
        if not collector.add_text(text, part=part, line_start=chunk[0].start, line_end=chunk[-1].end):
            return False
    return True


def _read_part(collector: Collector, root: Node, part: str) -> bool:
    walker = _Walker()
    if part in ("footnotes", "endnotes"):
        units: list[_Unit] = []
        for note in root.children:
            if note.get(W + "type") in ("separator", "continuationSeparator", "continuationNotice"):
                continue
            found = walker.blocks(note)
            label = note.get(W + "id") or ""
            for unit in found:
                if unit.text.strip():
                    unit.text = f"[{label}] {unit.text}"
                    break
            units.extend(found)
    else:
        body = root.find(W + "body") if root.tag == W + "document" else root
        units = walker.blocks(body) if body is not None else []
    if not _emit(collector, part, units):
        return False
    pending = list(walker.boxes)
    while pending:
        box = pending.pop(0)
        before = len(walker.boxes)
        texts = [unit.text for unit in walker.blocks(box.content) if unit.text.strip()]
        pending.extend(walker.boxes[before:])
        if not collector.add_text("\n".join(texts), part=part, shape_id=box.shape_id, line_start=box.host, line_end=box.host):
            return False
    return True


def read(collector: Collector, data: bytes, options: ExtractOptions) -> None:
    package = open_package(data, collector)
    try:
        main = main_part(package, collector, "word/document.xml", "/officeDocument")
        if not package.has(main):
            raise AttachmentError("broken_file", {"reason": "missing_main_part"})
        if not _read_part(collector, collector.parse_xml(package.read(main)), "body"):
            return
        rels = read_rels(package, collector, main)
        wanted = ("/header", "/footer", "/footnotes", "/endnotes")
        for rel in rels.values():
            if not rel.target or not rel.type.endswith(wanted) or not package.has(rel.target):
                continue
            part = posixpath.splitext(posixpath.basename(rel.target))[0]
            if not _read_part(collector, collector.parse_xml(package.read(rel.target)), part):
                return
    finally:
        package.close()
