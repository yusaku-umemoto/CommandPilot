"""案件資料の検索の箇所を、送る文にする・伏せる（ADR-0037 決定8・ADR-0039。REQ-74・REQ-75。AI が自分で検索した箇所の送る文も、ここで作る）。

- ``render_hit``：検索の候補1つの表示の文を、送る文にする（``Rendered``：原文・伏せた後・印のセルの数）。壊れた箇所は ``Broken``（送らない）
  - HTML の表：使える要素は table・thead・tbody・tr・th・td・br だけ。属性は rowspan・colspan（1〜1000）だけを残し、構造を保った最小の HTML に書き直す
    （1行に1つの tr。セルの文字はエスケープし、セルの中の改行は ``<br>`` にして、1行が1行のまま残るようにする。関所の行ごとの伏せ字が効くため）。
    表の外の文（見出しなど）は、文のまま残す。壊れた表（閉じていない・入れ子・tr の外のセル・table の外の tr・知らない要素・数でない rowspan／colspan・
    ``data-secret`` の数が ``secret_cells`` の数より少ない）は、「伏せる」でも「原文」でも送らない
  - 「項目：値」の一覧：``［秘密の可能性］`` の付いた行は、印から後ろを伏せる。番地で始まらない次の行（セルの中の改行）も続けて伏せる。
    ``secret_cells`` の番地が印の付いた行に見つからないときは、確かめられないので壊れた箇所にする
  - 「伏せる」のとき、``data-secret`` のセルは「［伏せた：秘密の印］」にする（関所の伏せ字は、この後に、別にかかる）
  - 制御文字は、改行とタブのほかは除く
- ``material_of``：検索の候補1つから、添付と同じ扱いの資料（``Material``）を作る
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Final

from commandpilot.flows.attachments.payload import ORIGIN_PROJECT, Material, sha256_of
from commandpilot.pilot_call.rag import Hit

SECRET_PLACEHOLDER: Final = "［伏せた：秘密の印］"
SECRET_MARK: Final = "［秘密の可能性］"
MAX_SPAN: Final = 1000
SHOWN_CHARS: Final = 4000  # 端末（attach search）の候補に出す文字数の上限

# 壊れた箇所の理由の符号（文言は texts.py）
BROKEN_TABLE: Final = "broken_table"
BROKEN_SECRET: Final = "secret_unverified"
BROKEN_TOO_LARGE: Final = "hit_too_large"
BROKEN_EMPTY: Final = "hit_empty"
BROKEN_CODES: Final = (BROKEN_TABLE, BROKEN_SECRET, BROKEN_TOO_LARGE, BROKEN_EMPTY)

_TABLE_TAGS: Final = frozenset({"table", "thead", "tbody", "tr", "th", "td", "br"})
_SECTION_TAGS: Final = frozenset({"thead", "tbody"})
_CELL_TAGS: Final = frozenset({"th", "td"})
# 「項目：値」の行の頭（PartsPilot が書く形：「<番地> <項目>：[［秘密の可能性］]<同じ行の番号の番地> <値>…」）。番地は大文字だけ
_ITEM_LINE = re.compile(r"^([A-Z]{1,3})([0-9]{1,7}) .*?：(?:［秘密の可能性］)?[A-Z]{1,3}\2(?=[ \u3000]|$)")
_HEAD_ROW = re.compile(r"^[A-Za-z]{1,3}([0-9]{1,7})")


@dataclass(frozen=True)
class Rendered:
    raw_text: str
    masked_text: str
    secret_count: int  # 印のセル（data-secret・secret_cells の番地）の数


@dataclass(frozen=True)
class Broken:
    code: str


def strip_controls(text: str) -> str:
    """制御文字を、改行とタブのほかは除く（改行は \\n にそろえる）。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch) != "Cc")


class _BrokenTable(Exception):
    pass


class _Table(HTMLParser):
    """表の HTML を、構造を保った最小の HTML に書き直す（原文用と、印のセルを伏せた用を一緒に作る）。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.raw: list[str] = []
        self.masked: list[str] = []
        self.stack: list[str] = []
        self.row_raw: list[str] = []
        self.row_masked: list[str] = []
        self.cell: str | None = None
        self.cell_text: list[str] = []
        self.cell_secret = False
        self.cell_attrs = ""
        self.secrets = 0

    # --- 文の出し方 ---
    def _line(self, raw: str, masked: str | None = None) -> None:
        self.raw.append(raw)
        self.masked.append(raw if masked is None else masked)

    @property
    def in_table(self) -> bool:
        return "table" in self.stack

    # --- HTMLParser ---
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in _CELL_TAGS and any(name == "data-secret" for name, _value in attrs):
            raise _BrokenTable  # セルでない所の印は、どのセルか分からない
        if self.cell is not None:  # セルの中は、改行（br）だけ
            if tag != "br":
                raise _BrokenTable
            self.cell_text.append("<br>")
            return
        if tag == "br":
            if self.in_table:
                raise _BrokenTable
            self._line("\n")
            return
        if tag not in _TABLE_TAGS:
            raise _BrokenTable
        if tag == "table":
            if self.in_table:
                raise _BrokenTable  # 入れ子の表
            self.stack.append(tag)
            self._line("<table>\n")
        elif tag in _SECTION_TAGS:
            if self.stack != ["table"]:
                raise _BrokenTable
            self.stack.append(tag)
            self._line(f"<{tag}>\n")
        elif tag == "tr":
            if not self.stack or self.stack[-1] not in ("table", *_SECTION_TAGS):
                raise _BrokenTable  # table の外の tr・入れ子の tr
            self.stack.append(tag)
            self.row_raw, self.row_masked = ["<tr>"], ["<tr>"]
        else:  # th・td
            if not self.stack or self.stack[-1] != "tr":
                raise _BrokenTable  # tr の外のセル
            self.stack.append(tag)
            self.cell = tag
            self.cell_text = []
            fields = dict(attrs)
            self.cell_secret = "data-secret" in fields
            self.secrets += int(self.cell_secret)
            spans = ""
            for name in ("rowspan", "colspan"):
                value = fields.get(name)
                if value is None:
                    continue
                if not re.fullmatch(r"[0-9]{1,4}", value.strip()) or not 1 <= int(value) <= MAX_SPAN:
                    raise _BrokenTable
                spans += f' {name}="{int(value)}"'
            self.cell_attrs = spans

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "br":
            raise _BrokenTable  # <td/> のような書き方は、構造を確かめられない
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if tag == "br":
            return
        if tag not in _TABLE_TAGS or not self.stack or self.stack[-1] != tag:
            raise _BrokenTable  # 閉じる相手が違う・知らない要素
        self.stack.pop()
        if tag in _CELL_TAGS:
            inner = "".join(self.cell_text)
            self.row_raw.append(f"<{tag}{self.cell_attrs}>{inner}</{tag}>")
            shown = SECRET_PLACEHOLDER if self.cell_secret else inner
            self.row_masked.append(f"<{tag}{self.cell_attrs}>{shown}</{tag}>")
            self.cell = None
        elif tag == "tr":
            self._line("".join(self.row_raw) + "</tr>\n", "".join(self.row_masked) + "</tr>\n")
        elif tag in _SECTION_TAGS:
            self._line(f"</{tag}>\n")
        elif tag == "table":
            self._line("</table>\n")

    def handle_data(self, data: str) -> None:
        if self.cell is not None:
            escaped = html.escape(data, quote=False)
            self.cell_text.append(re.sub(r"\r\n|\r|\n", "<br>", escaped))
        elif self.in_table:
            if data.strip():
                raise _BrokenTable  # 表の中の、セルの外の文字
        else:
            self._line(data)

    def handle_comment(self, data: str) -> None:
        raise _BrokenTable

    def handle_decl(self, decl: str) -> None:
        raise _BrokenTable

    def handle_pi(self, data: str) -> None:
        raise _BrokenTable

    def unknown_decl(self, data: str) -> None:
        raise _BrokenTable

    def finish(self) -> None:
        self.close()
        if self.stack or self.cell is not None:
            raise _BrokenTable  # 閉じていない


def _render_table(display: str, secret_cells: Sequence[str]) -> Rendered | Broken:
    parser = _Table()
    try:
        parser.feed(display)
        parser.finish()
    except (_BrokenTable, AssertionError):
        return Broken(BROKEN_TABLE)
    if parser.secrets < len(set(secret_cells)):
        return Broken(BROKEN_TABLE)  # 印のセルが、印の数より少ない（印の付け忘れは、伏せ忘れになる）
    return Rendered(strip_controls("".join(parser.raw)), strip_controls("".join(parser.masked)), parser.secrets)


def _mask_key_values(display: str, secret_cells: Sequence[str]) -> Rendered | Broken:
    lines = display.split("\n")
    masked: list[str] = []
    marked_text: list[list[str]] = []  # 印の付いた行ごとの、印から後ろの文（続きの行を含む）
    in_secret = False
    marked_row = 0  # 印の付いた行の行の番号（読み取れなければ、伏せる範囲を終わらせない）
    for line in lines:
        position = line.find(SECRET_MARK)
        item = _ITEM_LINE.match(line) if in_secret else None
        if position >= 0:
            masked.append(line[: position + len(SECRET_MARK)] + SECRET_PLACEHOLDER)
            marked_text.append([line[position + len(SECRET_MARK) :]])
            in_secret = True
            head = _HEAD_ROW.match(line)
            marked_row = int(head.group(1)) if head is not None else 10**9
        elif in_secret and not (item is not None and int(item.group(2)) > marked_row):
            # セルの中の改行：続けて伏せる（出さない）。次の項目の行とみなすのは、PartsPilot が書く形に厳密に合い、行の番号が印の行より大きい行だけ
            # （迷ったら伏せる側に倒す。値の中に、この形そのものの行があれば、そこで終わったとみなす危うさが残る）
            marked_text[-1].append(line)
        else:
            in_secret = False
            masked.append(line)
    wanted = set(secret_cells)
    if wanted:
        haystack = "\n".join("\n".join(parts) for parts in marked_text)
        for address in wanted:
            if re.search(rf"(?<![A-Za-z0-9]){re.escape(address)}(?![A-Za-z0-9])", haystack) is None:
                return Broken(BROKEN_SECRET)  # 印のセルが、印の付いた行に見つからない（確かめられない）
    return Rendered(strip_controls(display), strip_controls("\n".join(masked)), max(len(wanted), len(marked_text)))


def render_hit(hit: Hit) -> Rendered | Broken:
    """検索の候補1つを、送る文にする。壊れた箇所は ``Broken``。"""
    if hit.oversized:
        return Broken(BROKEN_TOO_LARGE)
    display = hit.display
    if not display.strip():
        return Broken(BROKEN_EMPTY)
    lowered = display.lower()
    if "<table" in lowered:
        return _render_table(display, hit.secret_cells)
    if "data-secret" in lowered:
        return Broken(BROKEN_TABLE)  # 表の外に印がある：どのセルか分からない。伏せ漏れにならないよう、送らない
    return _mask_key_values(display, hit.secret_cells)


def material_of(hit: Hit) -> Material | Broken:
    """検索の候補1つから、添付と同じ扱いの資料（``Material``）を作る。壊れた箇所は ``Broken``。"""
    rendered = render_hit(hit)
    if isinstance(rendered, Broken):
        return rendered
    return Material(
        key=f"p:{hit.key}", origin=ORIGIN_PROJECT, name=f"{hit.case}／{hit.source}", kind="project",
        sha256=sha256_of(hit.display), raw_text=rendered.raw_text, masked_text=rendered.masked_text, sections=1, options="",
        secret_cells=rendered.secret_count, case=hit.case, source=hit.source,
    )


__all__ = [
    "BROKEN_CODES",
    "BROKEN_EMPTY",
    "BROKEN_SECRET",
    "BROKEN_TABLE",
    "BROKEN_TOO_LARGE",
    "SECRET_MARK",
    "SECRET_PLACEHOLDER",
    "SHOWN_CHARS",
    "Broken",
    "Rendered",
    "material_of",
    "render_hit",
    "strip_controls",
]
