"""Visio（vsdx）。ページごとに、図形の文・属性（Property）・接続（Connect）を読む。

出典は ``page``（ページの番号。1 から数える）・``part``（ページの名前）・``shape_id``。
"""

from __future__ import annotations

import posixpath

from ..collector import Collector
from ..errors import AttachmentError
from ..safexml import Node, local
from ..types import ExtractOptions
from ._ooxml import R, main_part, open_package, read_rels
from ._ooxml import itertext as _itertext


def _children(node: Node | None, name: str) -> list[Node]:
    return [child for child in node.children if local(child.tag) == name] if node is not None else []


def _child(node: Node | None, name: str) -> Node | None:
    found = _children(node, name)
    return found[0] if found else None


def _shape_text(shape: Node) -> str:
    text_node = _child(shape, "Text")
    if text_node is None:
        return ""
    parts: list[str] = [text_node.text]
    for child in text_node.children:  # cp・pp・tp の印の後ろの文は、印の tail に入っている
        parts.append(_itertext(child))
        parts.append(child.tail)
    return "".join(parts).strip()


def _properties(shape: Node) -> list[str]:
    lines: list[str] = []
    for section in _children(shape, "Section"):
        if section.get("N") != "Property":
            continue
        for row in _children(section, "Row"):
            cells = {cell.get("N"): cell.get("V") or "" for cell in _children(row, "Cell")}
            label = cells.get("Label") or row.get("N") or ""
            value = cells.get("Value", "")
            if value:
                lines.append(f"{label}={value}")
    return lines


def _read_page(collector: Collector, root: Node, number: int, name: str) -> bool:
    shapes = [node for node in root.iter() if local(node.tag) == "Shape"]
    names: dict[str, str] = {}
    for shape in shapes:
        shape_id = shape.get("ID") or ""
        text_lines = _shape_text(shape).splitlines()
        names[shape_id] = text_lines[0] if text_lines else (shape.get("NameU") or shape.get("Name") or "")
    for shape in shapes:
        shape_id = shape.get("ID")
        label = shape.get("NameU") or shape.get("Name") or ""
        text = _shape_text(shape)
        props = _properties(shape)
        if not (text or props):
            continue
        lines = [f"[shape {shape_id} {label}]".replace("  ", " ")]
        if text:
            lines.append(text)
        lines.extend(f"property {line}" for line in props)
        if not collector.add_text("\n".join(lines), page=number, part=name, shape_id=shape_id):
            return False
    connectors: dict[str, dict[str, str]] = {}
    for connects in _children(root, "Connects"):
        for connect in _children(connects, "Connect"):
            sheet = connect.get("FromSheet") or ""
            cell = connect.get("FromCell") or ""
            connectors.setdefault(sheet, {})["begin" if cell.startswith("Begin") else "end"] = connect.get("ToSheet") or ""
    lines = []
    for sheet, ends in connectors.items():
        begin, end = ends.get("begin", "?"), ends.get("end", "?")
        lines.append(f"connector {sheet}: {begin} ({names.get(begin, '?')}) -> {end} ({names.get(end, '?')})")
    return collector.add_text("\n".join(lines), page=number, part=name) if lines else True


def read(collector: Collector, data: bytes, options: ExtractOptions) -> None:
    package = open_package(data, collector)
    try:
        main = main_part(package, collector, "visio/document.xml", "/document")
        if not package.has(main):
            raise AttachmentError("broken_file", {"reason": "missing_main_part"})
        document_rels = read_rels(package, collector, main)
        pages_part = next((rel.target for rel in document_rels.values() if rel.type.endswith("/pages") and rel.target), None)
        pages: list[tuple[str, str]] = []  # (ページの名前, 項目の名前)
        if pages_part and package.has(pages_part):
            pages_rels = read_rels(package, collector, pages_part)
            for page in _children(collector.parse_xml(package.read(pages_part)), "Page"):
                rel_node = _child(page, "Rel")
                rel = pages_rels.get(rel_node.get(R + "id") or "") if rel_node is not None else None
                if rel is not None and rel.target and package.has(rel.target):
                    pages.append((page.get("NameU") or page.get("Name") or posixpath.basename(rel.target), rel.target))
        if not pages:
            names = sorted(n for n in package.names if n.startswith("visio/pages/page") and n.endswith(".xml"))
            pages = [(posixpath.basename(n), n) for n in names]
        for number, (name, part) in enumerate(pages, 1):
            if not _read_page(collector, collector.parse_xml(package.read(part)), number, name):
                return
    finally:
        package.close()
