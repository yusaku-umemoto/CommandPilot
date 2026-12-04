"""安全な XML の読み取り。expat のハンドラで DOCTYPE・ENTITY・外部実体を断り、木を自分で組み立てる。

正規表現では断らない（UTF-16 などの符号化でも、パーサーが文字にしてから判定するので見逃さない）。
入れ子と要素の数に上限を付ける（超えた分は捨てて印を返す）。
"""

from __future__ import annotations

from typing import Iterator
from xml.parsers import expat

from .errors import AttachmentError
from .limits import Limits


class Node:
    """XML の要素。タグは ``{名前空間}名前`` の形。"""

    __slots__ = ("tag", "attrib", "text", "tail", "children", "line", "end_line", "truncated")

    def __init__(self, tag: str, attrib: dict[str, str], line: int) -> None:
        self.tag = tag
        self.attrib = attrib
        self.text = ""
        self.tail = ""
        self.children: list[Node] = []
        self.line = line
        self.end_line = line
        self.truncated = False  # 入れ子の上限で、この下を捨てた

    def get(self, name: str, default: str | None = None) -> str | None:
        return self.attrib.get(name, default)

    def find(self, tag: str) -> Node | None:
        for child in self.children:
            if child.tag == tag:
                return child
        return None

    def findall(self, tag: str) -> list[Node]:
        return [child for child in self.children if child.tag == tag]

    def iter(self, tag: str | None = None) -> Iterator[Node]:
        """自分を含め、文書の順にすべての子孫をたどる（再帰しない）。"""
        stack = [self]
        while stack:
            node = stack.pop()
            if tag is None or node.tag == tag:
                yield node
            stack.extend(reversed(node.children))


def local(tag: str) -> str:
    """``{名前空間}名前`` から名前だけを取る。"""
    return tag.rsplit("}", 1)[-1]


class _Stop(Exception):
    pass


def _qname(name: str) -> str:
    if "}" in name:
        uri, _, part = name.partition("}")
        return "{" + uri + "}" + part
    return name


def _forbid(*_args: object) -> None:
    raise AttachmentError("xml_forbidden")


def parse(data: bytes, limits: Limits) -> tuple[Node, set[str]]:
    """XML を読み、``(根の要素, 警告の符号の集合)`` を返す。DOCTYPE・ENTITY があれば xml_forbidden、壊れていれば broken_file。"""
    flags: set[str] = set()
    parser = expat.ParserCreate(namespace_separator="}")
    parser.buffer_text = True
    stack: list[Node] = []
    holder: list[Node] = []
    skip = 0
    count = 0

    def start(name: str, attrs: dict[str, str]) -> None:
        nonlocal skip, count
        if skip:
            skip += 1
            return
        if len(stack) >= limits.max_depth:
            flags.add("depth_truncated")
            stack[-1].truncated = True
            skip = 1
            return
        count += 1
        if count > limits.xml_max_elements:
            flags.add("elements_truncated")
            raise _Stop
        node = Node(_qname(name), {_qname(k): v for k, v in attrs.items()}, parser.CurrentLineNumber)
        if stack:
            stack[-1].children.append(node)
        else:
            holder.append(node)
        stack.append(node)

    def end(_name: str) -> None:
        nonlocal skip
        if skip:
            skip -= 1
            return
        stack.pop().end_line = parser.CurrentLineNumber

    def chars(text: str) -> None:
        if skip or not stack:
            return
        top = stack[-1]
        if top.children:
            top.children[-1].tail += text
        else:
            top.text += text

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = chars
    parser.StartDoctypeDeclHandler = _forbid
    parser.EntityDeclHandler = _forbid
    parser.ExternalEntityRefHandler = _forbid
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    try:
        parser.Parse(data, True)
    except _Stop:
        pass
    except expat.ExpatError as exc:
        raise AttachmentError("broken_file", {"reason": "xml_syntax"}) from exc
    except RecursionError as exc:  # 自分では再帰しないが、念のため
        raise AttachmentError("too_deep") from exc
    if not holder:
        raise AttachmentError("broken_file", {"reason": "xml_empty"})
    return holder[0], flags
