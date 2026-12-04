"""XML。頭の階層の子の要素ごとに区切り、タグ・属性・文を字下げの形にする。出典は行の範囲（パーサーの行の番号）。"""

from __future__ import annotations

from ..collector import Collector
from ..safexml import Node, local
from ..types import ExtractOptions
from .text import line_window


def render(node: Node, depth: int = 0) -> list[str]:
    """要素を、字下げした行に直す。"""
    indent = "  " * depth
    attrs = "".join(f' {local(name)}="{value}"' for name, value in node.attrib.items())
    name = local(node.tag)
    text = " ".join(node.text.split())
    if node.truncated:
        return [f"{indent}<{name}{attrs}> [depth limit]"]
    if not node.children:
        return [f"{indent}<{name}{attrs}>{text}</{name}>" if text else f"{indent}<{name}{attrs}/>"]
    lines = [f"{indent}<{name}{attrs}>" + (f" {text}" if text else "")]
    for child in node.children:
        lines.extend(render(child, depth + 1))
        tail = " ".join(child.tail.split())
        if tail:
            lines.append(f"{indent}  {tail}")
    lines.append(f"{indent}</{name}>")
    return lines


def read(collector: Collector, data: bytes, options: ExtractOptions) -> None:
    root = collector.parse_xml(data)
    start, end = line_window(options)
    targets = root.children or [root]
    for node in targets:
        if node.end_line < start or node.line > end:
            continue
        if not collector.add_text("\n".join(render(node)), line_start=node.line, line_end=node.end_line):
            return
