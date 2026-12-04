"""長さの確認と切り方（ADR-0019 決定5）。

1回の入力（組み立てた文の全体）が上限 ``MAX_INPUT_CHARS``（60,000文字）を超えたら、長いデータから順に切る。
切り方は「先頭 4,000文字＋（中略：N行）＋末尾 8,000文字」。

- 行の途中ではなく、行の区切りで切る。1行だけで予算を超えるときは、その行の途中で切る
- 省いた行の数は、省いた部分に触れる行の数（途中で切った行も数える）。3桁ごとに区切って書く（1,234）
- 全体が上限以下になったら、そこで切るのをやめる。全部切っても超えるなら ``fits`` が偽
- 切って短くならないデータ（短いもの）は切らない
- 上の 60,000・4,000・8,000 は既定。モデルの読める量が分かるプロファイルでは、上限が読める量の半分になり、
  先頭と末尾も同じ比（1:2）で広がる（REQ-62。``settings/llm_limits.py``）
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

MAX_INPUT_CHARS = 60_000
HEAD_CHARS = 4_000
TAIL_CHARS = 8_000


@dataclass(frozen=True)
class Cut:
    """切ったデータの記録（どのデータを何行省いたか）。index は並びの中の位置。"""

    index: int
    omitted_lines: int
    chars_before: int
    chars_after: int


@dataclass(frozen=True)
class Fitted:
    contents: list[str]
    cuts: list[Cut]
    total_chars: int
    fits: bool


def omission_marker(lines: int) -> str:
    return f"（中略：{lines:,}行）"


def _head_end(content: str, lines: list[str], head_chars: int) -> int:
    pos = 0
    for line in lines:
        if pos + len(line) > head_chars:
            break
        pos += len(line)
    if pos == 0 and lines:  # 1行だけで予算を超える：その行の途中で切る
        pos = min(head_chars, len(lines[0]))
    return pos


def _tail_start(content: str, lines: list[str], tail_chars: int) -> int:
    size = len(content)
    start = size
    for line in reversed(lines):
        if size - start + len(line) > tail_chars:
            break
        start -= len(line)
    if start == size and lines:
        start = size - min(tail_chars, len(lines[-1]))
    return start


def cut_middle(content: str, head_chars: int = HEAD_CHARS, tail_chars: int = TAIL_CHARS) -> tuple[str, int] | None:
    """先頭・末尾を残して真ん中を省く。(新しい中身, 省いた行数)。短くならなければ None。

    残す長さは、既定が今の値（4,000・8,000）。モデルの読める量に合わせて広げるときは、呼ぶ側が渡す（REQ-62）。
    """
    lines = content.splitlines(keepends=True)
    head_end = _head_end(content, lines, head_chars)
    tail_start = _tail_start(content, lines, tail_chars)
    if tail_start <= head_end:
        return None
    omitted = content[head_end:tail_start]
    omitted_lines = len(omitted.splitlines())
    head = content[:head_end]
    tail = content[tail_start:]
    new = head + ("" if head.endswith("\n") else "\n") + omission_marker(omitted_lines) + "\n" + tail
    if len(new) >= len(content):
        return None
    return new, omitted_lines


def fit_contents(
    contents: Sequence[str],
    total_chars: Callable[[list[str]], int],
    max_chars: int = MAX_INPUT_CHARS,
    head_chars: int = HEAD_CHARS,
    tail_chars: int = TAIL_CHARS,
) -> Fitted:
    """全体の長さが上限以下になるまで、長いデータから順に切る。

    total_chars は、データの中身の並びから、組み立てた文の全体の文字数を返す関数。
    max_chars・head_chars・tail_chars の既定は今の値（60,000・4,000・8,000）。
    """
    current = list(contents)
    cuts: list[Cut] = []
    finished: set[int] = set()  # 切った・切れないと分かったデータ
    while total_chars(current) > max_chars:
        order = sorted((i for i in range(len(current)) if i not in finished), key=lambda i: -len(current[i]))
        progressed = False
        for index in order:
            finished.add(index)
            result = cut_middle(current[index], head_chars, tail_chars)
            if result is None:
                continue
            new, omitted_lines = result
            cuts.append(Cut(index, omitted_lines, len(current[index]), len(new)))
            current[index] = new
            progressed = True
            break
        if not progressed:
            return Fitted(current, cuts, total_chars(current), False)
    return Fitted(current, cuts, total_chars(current), True)
