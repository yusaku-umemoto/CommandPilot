"""ページャへの答え・ページの数・つないだ出力（ADR-0012 決定1・3・6。REQ-35）。

ページャと判定したときに返す答えは、``--More--`` 系には Space、``(END)`` と終わりの ``:`` には q だけ。それ以外の文字は返さない。
ここは「返すべき文字」を決めるだけで、機器へは何も送らない（送るのは REQ-37 の送信ゲートを通したときだけ）。
確認の質問・パスワードには答えを返さない（答えるかどうかは承認が決める）。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final

from commandpilot.terminal.completion import defaults
from commandpilot.terminal.prompts import PAGER_QUIT, PAGER_SPACE, pager_answer

ALLOWED_ANSWERS: Final = frozenset({PAGER_SPACE, PAGER_QUIT})


@dataclass(frozen=True)
class PagerStats:
    """ページャの回数。作業記録に残すのは REQ-37。"""

    pages: int = 0  # ページャで止まった回数（読んだページの数）
    spaces: int = 0  # Space を返した回数
    quits: int = 0  # q を返した回数
    truncated: bool = False  # 上限を超えたので、q で途中で切った


def auto_answer_default(actor: str) -> bool:
    """自動の答えのオン・オフの既定。AI はオン、人はオフ。知らない操作者はオフ（答えを返さない向き）。"""
    return bool(defaults.AUTO_ANSWER_BY_ACTOR.get(actor, False))


class PagerCounter:
    """ページャで止まるたびにページを数え、返す答えを決める。

    - 自動の答えがオフのときは、答えを返さない（回数だけ数える）。
    - ページャのk回目で k が上限以上なら、Space の代わりに q を返して「途中で切った」にする（読むのは上限のページ数まで）。
    - 返す答えは Space と q の2つだけ。
    """

    def __init__(self, *, auto_answer: bool, page_limit: int = defaults.PAGER_PAGE_LIMIT) -> None:
        if page_limit < 1:
            raise ValueError(f"ページ数の上限は1以上にします: {page_limit}")
        self._auto = auto_answer
        self._limit = page_limit
        self._pages = 0
        self._spaces = 0
        self._quits = 0
        self._truncated = False

    @property
    def stats(self) -> PagerStats:
        return PagerStats(self._pages, self._spaces, self._quits, self._truncated)

    @property
    def answered(self) -> int:
        return self._spaces + self._quits

    def stopped(self, shown_answer: str) -> str | None:
        """ページャで止まった（新しい止まり）。``shown_answer`` は表示の形から決まる答え。返すべき文字か ``None``。"""
        if shown_answer not in ALLOWED_ANSWERS:
            raise ValueError("ページャの答えは Space と q だけです")
        self._pages += 1
        if not self._auto:
            return None
        answer = shown_answer
        if answer == PAGER_SPACE and self._pages >= self._limit:
            answer = PAGER_QUIT
            self._truncated = True
        if answer == PAGER_SPACE:
            self._spaces += 1
        else:
            self._quits += 1
        return answer


def _drop_echo(lines: list[str], sent: str) -> list[str]:
    """先頭の、送ったコマンドのエコーの行（折り返しで何行かに分かれていてもよい）を除く。エコーが見えなければ除かない。"""
    wanted = "".join(sent.split())
    got = ""
    count = 0
    for line in lines:
        piece = "".join(line.split())
        if not wanted.startswith(got + piece) or not piece:
            break
        got += piece
        count += 1
        if got == wanted:
            return lines[count:]
    return lines


def build_output(
    received: str,
    *,
    sent: str,
    prompt_lines: Iterable[str] = (),
    extra_pagers: Iterable[str] = (),
    had_pager: bool = False,
) -> str:
    """全ページをつないだ1つの出力を作る。

    ``received`` は、送った後に受け取った文字の照合の写し（消し込みの BS と空白は上書きとして消えている。割り込みの
    syslog の行は出力として残す）。そこから、エコーの行・最後のプロンプトの行（``prompt_lines`` のどれかに当たる行）・
    ページャの表示が残った行（ページャで止まったことがあるときだけ）を除く。
    """
    lines = [line.rstrip(" \t") for line in received.split("\n")]
    lines = _drop_echo(lines, sent)
    prompts = tuple(prompt_lines)
    if lines and lines[-1] in prompts:
        lines.pop()
    if had_pager:
        extras = tuple(extra_pagers)
        lines = [line for line in lines if pager_answer(line, in_alt_screen=True, extra=extras) is None]
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)
