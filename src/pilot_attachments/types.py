"""公開する型。どれも frozen の dataclass（Protocol を除く）。項目を変えるときは版を上げる（CHANGELOG.md）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from .limits import Limits


@dataclass(frozen=True)
class Source:
    """文や画像が資料のどこから来たか。使わない項目は None。

    ``part`` は、資料の中の部分（Word の body・header1・footer1・footnotes・endnotes など）。1.0.0 で足した項目。
    """

    file: str
    part: str | None = None
    page: int | None = None
    sheet: str | None = None
    cell_range: str | None = None
    line_start: int | None = None
    line_end: int | None = None
    slide: int | None = None
    shape_id: str | None = None
    json_pointer: str | None = None


@dataclass(frozen=True)
class Section:
    id: str
    source: Source
    text: str


@dataclass(frozen=True)
class Image:
    id: str
    source: Source
    mime: str
    data: bytes
    width: int
    height: int


@dataclass(frozen=True)
class Document:
    name: str
    kind: str
    sha256: str
    sections: tuple[Section, ...] = ()
    images: tuple[Image, ...] = ()
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExtractOptions:
    """読み方の指定。使わない項目は、その形式では無視する。

    - ``pdf_text_pages`` 文字を読む PDF のページ（1 から数える）。None なら先頭から上限まで
    - ``pdf_image_pages`` 画像にする PDF のページ（1 から数える）。既定は無し
    - ``sheets`` 読むシートの名前。None なら全部
    - ``cell_range`` "A1:F200" の形（xlsx）
    - ``line_range`` (始め, 終わり)。1 から数える行（テキスト・CSV・TSV・YAML・XML）。JSON は無視する
    - ``limits`` 上限（既定値より下げるだけ）
    """

    pdf_text_pages: tuple[int, ...] | None = None
    pdf_image_pages: tuple[int, ...] = ()
    sheets: tuple[str, ...] | None = None
    cell_range: str | None = None
    line_range: tuple[int, int] | None = None
    limits: Limits = field(default_factory=Limits)


@dataclass(frozen=True)
class RedactionHit:
    rule_id: str
    span: tuple[int, int]


@dataclass(frozen=True)
class RedactionResult:
    text: str
    hits: tuple[RedactionHit, ...] = ()


@runtime_checkable
class Redactor(Protocol):
    """伏せ字の差し込み口。型だけで、中身はこの部品に無い（製品の側が持つ）。"""

    def redact(self, text: str, source: Source) -> RedactionResult: ...
