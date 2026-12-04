"""貼り付けの判定（REQ-20。ADR-0007 決定1）：改行を含むかと、何行か。

改行（CR・LF・CRLF）を1つでも含む貼り付けは、送る前に人へ見せて確かめる。改行なしの1行は確かめずにそのまま送る。
行数の上限は設けない。送る処理（Enter の改行への直し・待ち時間・端末ログの②への記録）は送信の口（`sendport.py`）が行う。
貼り付けの中身は機器へ送る文字なので、ここでは文として読まず、数えるだけにする。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

_LINE_BREAK: Final = re.compile(r"\r\n|\r|\n")


@dataclass(frozen=True)
class PasteCheck:
    """貼り付けの判定。`needs_confirm` が真なら、行数（`lines`）と中身を見せて「送る」「やめる」を選ばせる。"""

    needs_confirm: bool
    lines: int


def has_line_break(text: str) -> bool:
    return _LINE_BREAK.search(text) is not None


def count_lines(text: str) -> int:
    """行の数。改行で分けた数で、末尾が改行で終わるときの最後の空の行は数えない。空の文字は 0。"""
    if not text:
        return 0
    parts = _LINE_BREAK.split(text)
    if parts[-1] == "":
        parts.pop()
    return len(parts)


def check_paste(text: str) -> PasteCheck:
    """貼り付けの文字を判定する。改行を1つでも含めば確認が要る。"""
    if not isinstance(text, str):
        raise TypeError("貼り付けは文字で渡す")
    return PasteCheck(has_line_break(text), count_lines(text))
