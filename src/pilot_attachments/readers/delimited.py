"""CSV・TSV。文字コードは BOM → UTF-8 → cp932 の順。出典は行の範囲（ファイルの行の番号）。"""

from __future__ import annotations

import csv
import io

from ..collector import Collector
from ..errors import AttachmentError
from ..textclean import decode_text
from ..types import ExtractOptions
from .text import line_window


def _render(row: list[str], delimiter: str) -> str:
    out = io.StringIO()
    csv.writer(out, delimiter=delimiter, lineterminator="\n").writerow(row)
    return out.getvalue().rstrip("\n")


def read(collector: Collector, data: bytes, options: ExtractOptions, delimiter: str) -> None:
    text = decode_text(data)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    window_start, window_end = line_window(options)
    step = collector.limits.section_lines
    header = ""
    header_start = 0
    previous_end = 0
    chunk: list[str] = []
    chunk_start = chunk_end = 0
    first_row = True

    def flush() -> bool:
        if not chunk:
            return True
        body = list(chunk)
        if chunk_start != header_start:  # 2 つ目以降の区切り（と、範囲で始めを外れたとき）は見出しの行を頭に付ける
            body.insert(0, header)
        chunk.clear()
        return collector.add_text("\n".join(body), line_start=chunk_start, line_end=chunk_end)

    try:
        for row in reader:
            start, end = previous_end + 1, reader.line_num
            previous_end = end
            if not row:
                continue
            if first_row:
                header = _render(row, delimiter)
                header_start = start
                first_row = False
            if end < window_start:
                continue
            if start > window_end:
                break
            if not chunk:
                chunk_start = start
            chunk.append(_render(row, delimiter))
            chunk_end = end
            if len(chunk) >= step and not flush():
                return
        flush()
    except csv.Error as exc:
        raise AttachmentError("broken_file", {"reason": "csv"}) from exc
