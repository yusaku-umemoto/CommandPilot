"""パスワードを聞かれている行の形の一覧（ADR-0012 決定2）。1か所だけに置く。

端末ログ（打ったパスワードを②に記録しない。ADR-0008 決定4）が使う。後の入力待ちの分類（ADR-0011）も、
パスワードかどうかの判定にここを使う。

決まった形（大文字小文字を区別せず、行末の空白は無視する）：

- ``Password:`` で終わる行（Cisco の ``Password:``、``admin@host's password:``、コロンの前の空白も）。``Passwort:``・
  ``Passcode:``・``Passphrase:``・``パスワード:`` も同じ
- ``[sudo] password for <名前>:``・``Password for <名前>:`` で終わる行
- ``Enter passphrase`` を含む行（後ろに ``for key '...':`` が続いてもよい）
- ``secret:``・``key:``・``PIN:``（自動ログインが送る形と揃える）、``Verification code:`` などのワンタイムの番号

利用者が足した形（``[comfort] password_prompts``）は、行に含まれていれば当たりとする（足すだけ。決まった形は消せない）。
機器の出力は信用しないデータなので、ここで読むのは「形に当たるか」だけで、中の文を指示として読まない。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final

from commandpilot.terminal.normalize import last_line, matching_copy

# 決まった形。行末の空白を除き、小文字にした行に当てる。
# 2026-12-09（バグ調査）：コロンの前の空白・``Password for admin@fw:``・``Enter host password for user 'a':``・``Enter secret:``・
# ``Passcode:``・``Enter PIN:``・``Verification code:``・``Passwort:``・``パスワード：`` と、自動ログインが送る形
# （terminal/autologin.py の ``secret:``・``passphrase:``・``key:``）も当てる。伏せる向き（記録しない・AI を止める）の判定なので広めにする
PASSWORD_PROMPT_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"(?:password|passwort|passcode|passphrase)\s*[:：]$"),
    re.compile(r"^\[sudo\] password for [^:]*:$"),
    re.compile(r"enter passphrase"),
    re.compile(r"password for [^:：]*[:：]$"),
    re.compile(r"\b(?:secret|key|pin)\s*[:：]$"),
    re.compile(r"\b(?:verification|authentication|security|one[- ]time|otp|token) code\s*[:：]$|\botp\s*[:：]$"),
    re.compile(r"パスワード\s*[:：]$"),
)


def _clean_extra(extra: Iterable[str]) -> tuple[str, ...]:
    """足した形から、空・空白だけのもの（どの行にも当たってしまう）を除き、末尾の空白を除いて小文字にする。

    比べる相手の行は末尾の空白を除いているので、画面の表示を写した ``Kennwort: `` のように末尾に空白がある形も、
    同じく末尾の空白を除かないと当たらない。
    """
    return tuple(item.rstrip().lower() for item in extra if isinstance(item, str) and item.strip())


def is_password_prompt(line: str, extra: Iterable[str] = ()) -> bool:
    """1行（エスケープ列を除いたもの）が、パスワードを聞かれている行か。"""
    text = line.rstrip().lower()
    if not text:
        return False
    if any(pattern.search(text) for pattern in PASSWORD_PROMPT_PATTERNS):
        return True
    return any(item in text for item in _clean_extra(extra))


def raw_ends_with_password_prompt(raw_tail: str, extra: Iterable[str] = ()) -> bool:
    """受け取った文字の末尾（エスケープ列を含む）の最後の行が、パスワードを聞かれている行か。"""
    return is_password_prompt(last_line(matching_copy(raw_tail)), extra)


# ---- 確認の質問・ページャ・続きの入力（ADR-0011 決定1 の②・ADR-0012 決定2。REQ-35）----
#
# パスワードと同じく、形はここの1か所だけに置く。入力待ちの分類（terminal/completion/）は、ここの形で当てる。
# 当てる順は パスワード → 確認の質問 → ページャ（先に当たったものを採る）。ここの関数は「形に当たるか」だけを返し、
# 答えを送ることはしない（答えるかどうかは承認が決める）。

# 確認の質問。行末の空白を除き、小文字にした行に当てる
CONFIRM_PROMPT_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"\[confirm\]$"),
    re.compile(r"\[y/n\]"),
    re.compile(r"\(yes/no(?:/\[fingerprint\])?\)\s*[?:]?$"),
    re.compile(r"\[[^\[\]\s][^\[\]]*\]\?$"),  # Destination filename [startup-config]?
)

PAGER_SPACE: Final = " "  # --More-- 系への答え
PAGER_QUIT: Final = "q"  # (END)・終わりの : への答え

_MORE_PATTERN: Final = re.compile(r"--\s*more\s*--")
_END_PATTERN: Final = re.compile(r"\(end\)$")

# 続きの入力。bash などの ``> `` だけの行と、zsh の続きの表示（決まった語の並び＋ ``>``）。
# 機器の ``user>`` のようなプロンプトと取り違えないよう、zsh の方は決まった語だけにする
_ZSH_CONTINUATION_WORDS: Final = (
    "quote|dquote|bquote|cmdsubst|heredoc|pipe|cmdand|cmdor|for|foreach|while|until|if|then|else|elif|subsh|cursh|"
    "case|select|function|always|math|array|brace|mathsubst|heredocd"
)
CONTINUATION_PATTERN: Final = re.compile(rf"^(?:(?:{_ZSH_CONTINUATION_WORDS}) )*(?:{_ZSH_CONTINUATION_WORDS})>$")


def is_confirm_prompt(line: str) -> bool:
    """1行（エスケープ列を除いたもの）が、確認の質問か。大文字・小文字を区別せず、行末の空白は無視する。"""
    text = line.rstrip().lower()
    if not text:
        return False
    return any(pattern.search(text) for pattern in CONFIRM_PROMPT_PATTERNS)


def pager_answer(line: str, *, in_alt_screen: bool = False, extra: Iterable[str] = ()) -> str | None:
    """1行がページャの表示なら、返すべき答え（``PAGER_SPACE`` か ``PAGER_QUIT``）。ページャでなければ ``None``。

    ``--More--``・``-- More --`` を含む行は Space、行末が ``(END)`` の行と、代替画面の中の ``:`` だけの行は q。
    代替画面でない ``:`` だけの行はページャにしない。利用者が足した表示は、行に含まれていれば当たりで、答えは Space。
    """
    stripped = line.strip()
    lowered = stripped.lower()
    if not lowered:
        return None
    if _MORE_PATTERN.search(lowered):
        return PAGER_SPACE
    if _END_PATTERN.search(lowered):
        return PAGER_QUIT
    if in_alt_screen and stripped == ":":
        return PAGER_QUIT
    for item in _clean_extra(extra):
        if item in lowered:
            return PAGER_SPACE
    return None


def is_continuation_prompt(line: str) -> bool:
    """1行が、続きの入力（引用符が閉じていないときの ``> ``、zsh の ``quote>`` など）か。"""
    text = line.strip()
    return text == ">" or CONTINUATION_PATTERN.match(text) is not None
