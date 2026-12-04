"""テキスト・設定・ログ・YAML。ANSI の並び・BS などを取り除いて整えてから読む（拒まない）。出典は行の範囲。"""

from __future__ import annotations

from ..collector import Collector, lines_of
from ..textclean import clean_terminal, decode_text
from ..types import ExtractOptions


def line_window(options: ExtractOptions) -> tuple[int, int]:
    """読む行の範囲（1 から数える。両端を含む）。指定が無ければ全部。"""
    if options.line_range is None:
        return 1, 1 << 60
    return options.line_range


def read(collector: Collector, data: bytes, options: ExtractOptions) -> None:
    text = decode_text(data)
    text, changed = clean_terminal(text)
    if changed:
        collector.warn("control_chars_removed")
    start, end = line_window(options)
    lines = lines_of(text)
    step = collector.limits.section_lines
    number = start
    while number <= min(end, len(lines)):
        last = min(number + step - 1, end, len(lines))
        chunk = lines[number - 1 : last]
        if not collector.add_text("\n".join(chunk), line_start=number, line_end=last):
            return
        number = last + 1
