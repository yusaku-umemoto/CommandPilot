"""照合用の写しと最後の行（ADR-0003 決定3・決定14、ADR-0022 決定3）。

エンジンは、行を送った位置より後に受信した生の文字列を1つにつないでから `matching_copy` をかけ、
`strip_trailing_interrupts` → `last_line` の順で最後の行を得る。受信の境目で分かれた CRLF・エスケープ列も、
つないでから正規化するので正しく扱える。証拠に残す出力は生のまま。
"""

from __future__ import annotations

import re

ESC = "\x1b"
BEL = "\x07"
NUL = "\x00"
BS = "\x08"


def _csi_end(text: str, start: int) -> int | None:
    """`text[start]` が `[` の CSI の終わりの次の位置。末尾で終わっていなければ `len(text)`、形が崩れていれば `None`。"""
    i = start + 1
    n = len(text)
    while i < n and "\x30" <= text[i] <= "\x3f":
        i += 1
    while i < n and "\x20" <= text[i] <= "\x2f":
        i += 1
    if i == n:
        return n
    if "\x40" <= text[i] <= "\x7e":
        return i + 1
    return None


def _osc_end(text: str, start: int) -> int:
    """`text[start]` が `]` の OSC の終わりの次の位置（BEL か `ESC \\` を含む）。終わりがなければ `len(text)`。"""
    i = start + 1
    n = len(text)
    while i < n:
        if text[i] == BEL:
            return i + 1
        if text[i] == ESC and i + 1 < n and text[i + 1] == "\\":
            return i + 2
        i += 1
    return n


def strip_escapes(text: str) -> str:
    """CSI・OSC・2文字のエスケープ・BEL と NUL を除く。

    どの形にも当たらない `ESC` は `ESC` だけを除き、後ろの文字は残す（文字の途中で CSI の形が崩れた場合も同じ）。
    文字列の最後で終わっていない列は除く（続きが届けば、つないだ全体を正規化し直す）。
    """
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == ESC:
            if i + 1 == n:
                break
            nxt = text[i + 1]
            if nxt == "[":
                end = _csi_end(text, i + 1)
                i = end if end is not None else i + 1
            elif nxt == "]":
                i = _osc_end(text, i + 1)
            elif "\x40" <= nxt <= "\x5f":
                i += 2
            else:
                i += 1
            continue
        if ch not in (BEL, NUL):
            out.append(ch)
        i += 1
    return "".join(out)


def apply_overwrite(text: str) -> str:
    """バックスペースと、LF を伴わない CR を画面の上書きとして適用する。文字は消さず、カーソルだけを動かす。"""
    lines: list[str] = []
    row: list[str] = []
    cursor = 0
    n = len(text)
    for i, ch in enumerate(text):
        if ch == "\n":
            lines.append("".join(row))
            row = []
            cursor = 0
        elif ch == "\r":
            if i + 1 < n and text[i + 1] == "\n":
                continue
            cursor = 0
        elif ch == BS:
            cursor = max(cursor - 1, 0)
        else:
            if cursor < len(row):
                row[cursor] = ch
            else:
                row.append(ch)
            cursor += 1
    lines.append("".join(row))
    return "\n".join(lines)


def matching_copy(raw: str) -> str:
    """照合用の写し。エスケープ列を除いてから上書きを適用する（ADR-0022 決定3 の順番）。"""
    return apply_overwrite(strip_escapes(raw))


def last_line(copy: str) -> str:
    """最後の LF より後ろから、末尾の ASCII の空白とタブを除いたもの。"""
    return copy.rsplit("\n", 1)[-1].rstrip(" \t")


def strip_trailing_interrupts(copy: str, pattern: re.Pattern[str] | None) -> tuple[str, tuple[str, ...]]:
    """末尾の割り込みログの行を除いた写しと、除いた行（届いた順）を返す（決定14）。"""
    if pattern is None:
        return copy, ()
    parts = copy.split("\n")
    removed: list[str] = []
    while parts:
        if pattern.search(parts[-1]):
            removed.append(parts.pop())
        elif len(parts) >= 2 and parts[-1] == "" and pattern.search(parts[-2]):
            parts.pop()
            removed.append(parts.pop())
        else:
            break
    removed.reverse()
    return "\n".join(parts), tuple(removed)


def strip_interrupt_lines(copy: str, pattern: re.Pattern[str] | None) -> str:
    """写しのどこにあっても、割り込みログの行を除く（決定8・決定14。エコーの照合と出力の行に使う）。"""
    if pattern is None:
        return copy
    return "\n".join(part for part in copy.split("\n") if not pattern.search(part))


def tail_lines(copy: str, n: int) -> str:
    """最後の `n` 行。プロンプト待ちの画面の末尾に使う。"""
    if n < 1:
        raise ValueError(f"行数は1以上にします: {n}")
    return "\n".join(copy.split("\n")[-n:])
