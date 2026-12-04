"""Office（docx・xlsx・pptx・vsdx）に共通の部品：箱（zip）を開く、関係の表（rels）をたどる、名前空間。"""

from __future__ import annotations

import posixpath
from dataclasses import dataclass

from ..collector import Collector
from ..errors import AttachmentError
from ..safezip import SafeZip
from ..safexml import Node

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
V = "{http://schemas.microsoft.com/office/visio/2012/main}"
VML = "{urn:schemas-microsoft-com:vml}"


@dataclass(frozen=True)
class Rel:
    id: str
    type: str
    target: str | None  # zip の中の項目の名前。外を指す物・無い物は None


def open_package(data: bytes, collector: Collector) -> SafeZip:
    """Office の箱を開いて確かめる（項目・大きさ・暗号化・マクロ）。"""
    package = SafeZip(data, collector.limits)
    if not package.has("[Content_Types].xml"):
        raise AttachmentError("broken_file", {"reason": "not_office_package"})
    package.check_macro_types()
    return package


def read_rels(package: SafeZip, collector: Collector, part: str) -> dict[str, Rel]:
    """``part`` の関係の表を読む。外（TargetMode=External）や zip の外を指す物は辿らず、external_links_ignored を立てる。"""
    rels_name = posixpath.join(posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels")
    if not package.has(rels_name):
        return {}
    root = collector.parse_xml(package.read(rels_name))
    result: dict[str, Rel] = {}
    for node in root.iter(REL + "Relationship"):
        rel_id = node.get("Id") or ""
        rel_type = node.get("Type") or ""
        target = node.get("Target") or ""
        if (node.get("TargetMode") or "").lower() == "external":
            collector.warn("external_links_ignored")
            resolved = None
        else:
            resolved = package.resolve(part, target)
            if resolved is None and (".." in target.split("/") or target.startswith("/") or "\\" in target):
                collector.warn("external_links_ignored")
        result[rel_id] = Rel(rel_id, rel_type, resolved)
    return result


def main_part(package: SafeZip, collector: Collector, default: str, type_suffix: str) -> str:
    """箱の頭の関係の表から本体の項目の名前を決める。見つからなければ ``default``。"""
    rels = read_rels(package, collector, "")
    for rel in rels.values():
        if rel.type.endswith(type_suffix) and rel.target:
            return rel.target
    return default


def itertext(node: Node) -> str:
    """要素の下の文を、文書の順につなぐ。"""
    parts: list[str] = []
    stack: list[tuple[Node, bool]] = [(node, False)]
    while stack:
        current, tail_only = stack.pop()
        if tail_only:
            parts.append(current.tail)
            continue
        parts.append(current.text)
        for child in reversed(current.children):
            stack.append((child, True))
            stack.append((child, False))
    return "".join(parts)
