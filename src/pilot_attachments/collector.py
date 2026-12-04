"""読み取りの途中の入れ物。区切り・画像・警告を集め、上限（文字数・区切りの数・画像の枚数）を一か所で守る。"""

from __future__ import annotations

import unicodedata
from dataclasses import replace

from . import safexml
from .limits import Limits
from .textclean import split_pieces, strip_controls
from .types import Image, Section, Source


class Collector:
    def __init__(self, name: str, limits: Limits) -> None:
        self.file = name
        self.limits = limits
        self.sections: list[Section] = []
        self.images: list[Image] = []
        self.warnings: list[str] = []
        self.full = False  # 文字数か区切りの数の上限に当たった。読む側は、これを見て読むのをやめる
        self._chars = 0

    def warn(self, code: str) -> None:
        if code not in self.warnings:
            self.warnings.append(code)

    def source(self, **fields: object) -> Source:
        return Source(file=self.file, **fields)  # type: ignore[arg-type]

    def add_text(self, text: str, **source_fields: object) -> bool:
        """文を区切りとして足す。まだ続けて読んでよければ True、上限に当たったら False。"""
        if self.full:
            return False
        text, removed = strip_controls(text)
        if removed:
            self.warn("control_chars_removed")
        text = unicodedata.normalize("NFC", text).strip("\n")
        if not text.strip():
            return True
        for piece in split_pieces(text, self.limits.section_chars):
            if len(self.sections) >= self.limits.max_sections:
                self.warn("sections_truncated")
                self.full = True
                return False
            remaining = self.limits.max_chars - self._chars
            if remaining <= 0:
                self.warn("chars_truncated")
                self.full = True
                return False
            truncated = len(piece) > remaining
            if truncated:
                piece = piece[:remaining]
                self.warn("chars_truncated")
            self.sections.append(Section(id=f"s{len(self.sections) + 1}", source=self.source(**source_fields), text=piece))
            self._chars += len(piece)
            if truncated:
                self.full = True
                return False
        return True

    def add_image(self, image: Image, **source_fields: object) -> bool:
        """作り直した画像を足す。枚数の上限なら images_truncated を立てて False。"""
        if len(self.images) >= self.limits.max_images:
            self.warn("images_truncated")
            return False
        self.images.append(replace(image, id=f"i{len(self.images) + 1}", source=self.source(**source_fields)))
        return True

    @property
    def image_room(self) -> bool:
        return len(self.images) < self.limits.max_images

    def parse_xml(self, data: bytes) -> safexml.Node:
        root, flags = safexml.parse(data, self.limits)
        for flag in sorted(flags):
            self.warn(flag)
        return root


def lines_of(text: str) -> list[str]:
    """文を行に分ける（最後の改行の後ろは行にしない）。"""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines
