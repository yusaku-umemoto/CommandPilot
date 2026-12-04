"""PowerPoint（pptx）。スライドの順に、図形・表・接続線を読む。出典は ``slide``（1 から数える）と ``shape_id``。"""

from __future__ import annotations

from ..collector import Collector
from ..errors import AttachmentError
from ..safexml import Node
from ..types import ExtractOptions
from ._ooxml import A, MC, P, R, main_part, open_package, read_rels


def _paragraphs(body: Node | None) -> str:
    """txBody の下の段落を、行にする。"""
    if body is None:
        return ""
    lines: list[str] = []
    for paragraph in body.findall(A + "p"):
        out: list[str] = []
        for run in paragraph.children:
            if run.tag in (A + "r", A + "fld"):
                text = run.find(A + "t")
                if text is not None:
                    out.append(text.text)
            elif run.tag == A + "br":
                out.append("\n")
        lines.append("".join(out))
    return "\n".join(line for line in lines if line.strip())


def _props(node: Node, nv_tag: str) -> tuple[str | None, str, str]:
    """図形の id・名前・説明（代替テキスト）。"""
    nv = node.find(nv_tag)
    c_nv = nv.find(P + "cNvPr") if nv is not None else None
    if c_nv is None:
        return None, "", ""
    return c_nv.get("id"), c_nv.get("name") or "", c_nv.get("descr") or ""


def _table(frame: Node) -> str:
    rows: list[str] = []
    for table in frame.iter(A + "tbl"):
        for row in table.findall(A + "tr"):
            cells = [" ".join(_paragraphs(cell.find(A + "txBody")).split()) for cell in row.findall(A + "tc")]
            rows.append(" | ".join(cells))
    return "\n".join(rows)


def _shapes(container: Node, collector: Collector, slide: int) -> bool:
    for node in container.children:
        tag = node.tag
        if tag == P + "sp":
            shape_id, name, descr = _props(node, P + "nvSpPr")
            text = _paragraphs(node.find(P + "txBody"))
            head = f"[shape {name}]" + (f" ({descr})" if descr else "")
            if text or descr:
                if not collector.add_text(f"{head}\n{text}" if text else head, slide=slide, shape_id=shape_id):
                    return False
        elif tag == P + "pic":
            shape_id, name, descr = _props(node, P + "nvPicPr")
            if not collector.add_text(f"[picture {name}]" + (f" ({descr})" if descr else ""), slide=slide, shape_id=shape_id):
                return False
        elif tag == P + "graphicFrame":
            shape_id, name, descr = _props(node, P + "nvGraphicFramePr")
            text = _table(node)
            if text and not collector.add_text(f"[table {name}]\n{text}", slide=slide, shape_id=shape_id):
                return False
        elif tag == P + "cxnSp":
            shape_id, name, _descr = _props(node, P + "nvCxnSpPr")
            c_nv = node.find(P + "nvCxnSpPr")
            props = c_nv.find(P + "cNvCxnSpPr") if c_nv is not None else None
            start = props.find(A + "stCxn") if props is not None else None
            end = props.find(A + "endCxn") if props is not None else None
            start_id = start.get("id") if start is not None else "?"
            end_id = end.get("id") if end is not None else "?"
            if not collector.add_text(f"[connector {name}] {start_id} -> {end_id}", slide=slide, shape_id=shape_id):
                return False
        elif tag == P + "grpSp":
            if not _shapes(node, collector, slide):
                return False
        elif tag == MC + "AlternateContent":
            for choice in node.findall(MC + "Choice"):
                if not _shapes(choice, collector, slide):
                    return False
    return True


def read(collector: Collector, data: bytes, options: ExtractOptions) -> None:
    package = open_package(data, collector)
    try:
        main = main_part(package, collector, "ppt/presentation.xml", "/officeDocument")
        if not package.has(main):
            raise AttachmentError("broken_file", {"reason": "missing_main_part"})
        presentation = collector.parse_xml(package.read(main))
        rels = read_rels(package, collector, main)
        slide_list = presentation.find(P + "sldIdLst")
        slides = slide_list.findall(P + "sldId") if slide_list is not None else []
        for number, entry in enumerate(slides, 1):
            rel = rels.get(entry.get(R + "id") or "")
            if rel is None or not rel.target or not package.has(rel.target):
                continue
            slide = collector.parse_xml(package.read(rel.target))
            tree = slide.find(P + "cSld")
            tree = tree.find(P + "spTree") if tree is not None else None
            if tree is not None and not _shapes(tree, collector, number):
                return
    finally:
        package.close()
