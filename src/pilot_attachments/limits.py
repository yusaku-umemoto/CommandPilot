"""上限。既定値がそのまま天井で、製品は値を下げられる（上げると ValueError）。"""

from __future__ import annotations

import math
from dataclasses import dataclass, fields
from typing import Final

from .errors import AttachmentError

_MIB: Final = 1024 * 1024


@dataclass(frozen=True)
class Limits:
    max_file_bytes: int = 20 * _MIB  # 1 ファイルの大きさ。超えたら読まない（file_too_large）
    max_files: int = 10  # 1 回に添えるファイルの数（check_file_count）
    max_chars: int = 200_000  # 1 ファイルから取り出す文字数。超えた分は切り詰める
    max_sections: int = 2_000  # 区切りの数
    section_lines: int = 40  # 1 つの区切りの行数
    section_chars: int = 8_000  # 1 つの区切りの文字数（長い 1 行は分ける）
    max_pdf_text_pages: int = 50  # 文字を読む PDF のページの数
    max_pdf_pages: int = 10_000  # 開く PDF の総ページ数（超えたら too_many_pages）
    max_images: int = 8  # 1 つの資料から取り出す画像の枚数
    image_max_edge: int = 2_048  # 作り直した後の長い辺（px）
    image_max_bytes: int = 4 * _MIB  # 作り直した後の 1 枚の大きさ
    image_source_edge: int = 10_000  # 元の画像の 1 辺（px）
    image_source_pixels: int = 40_000_000  # 元の画像の画素数
    zip_max_entries: int = 1_000  # zip の項目の数
    zip_max_entry_bytes: int = 32 * _MIB  # zip の 1 項目の展開後の大きさ
    zip_max_total_bytes: int = 128 * _MIB  # zip の展開後の合計
    max_depth: int = 64  # XML・JSON の入れ子の段
    xml_max_elements: int = 500_000  # XML の要素の数
    timeout_seconds: float = 30.0  # 子プロセスの時間
    memory_bytes: int = 1024 * _MIB  # 子プロセスのメモリ

    def __post_init__(self) -> None:
        for f in fields(self):
            value = getattr(self, f.name)
            ceiling = f.default
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{f.name} は数で指定してください")
            if f.name != "timeout_seconds" and not isinstance(value, int):
                raise ValueError(f"{f.name} は整数で指定してください")
            if not math.isfinite(value) or value <= 0:  # NaN・inf は、比べ方がいつも False になって上限が効かなくなるので断る
                raise ValueError(f"{f.name} は 0 より大きい有限の数にしてください")
            if value > ceiling:
                raise ValueError(f"{f.name} は既定値 {ceiling} より上げられません")

    def check_file_count(self, count: int) -> None:
        """ファイルの数が上限を超えたら too_many_files。1 回の extract では数えられないので、製品が呼ぶ。"""
        if count > self.max_files:
            raise AttachmentError("too_many_files", {"count": count, "limit": self.max_files})
