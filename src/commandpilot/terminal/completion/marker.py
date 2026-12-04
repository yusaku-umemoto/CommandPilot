"""終わりの目印（ADR-0011 決定2・3。REQ-35）。

送るコマンドの後ろに、終わったら合図を出させる文字を付ける::

    <コマンド> ; printf '\\033]7701;commandpilot-end;<番号>;%d\\007' $?

番号は送るたびに作る8桁の16進の乱数。受け取った文字から、自分の番号の合図を見つけて「終わった・終了コード N」を返す。
合図は画面に描かない（画面へ渡す文字からは、古い番号の合図も含めてすべて取り除く）。違う番号の合図（古い目印）では終わりにしない。

このファイルは文字を作る・読むだけで、機器へは何も送らない。付けないときは理由を返し、プロンプトで判定する（呼ぶ側）。
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Final

from commandpilot.terminal.completion import defaults
from commandpilot.terminal.completion.shell_change import is_shell_change

MARKER_WORD: Final = "commandpilot-end"
# 本物の ESC・BEL を含む合図の前半（printf が出す文字）。受け取りで探す
_SIGNAL_HEAD: Final = f"\x1b]7701;{MARKER_WORD};"
_SIGNAL: Final = re.compile(
    re.escape(_SIGNAL_HEAD) + rf"([0-9a-fA-F]{{1,{defaults.MARKER_ID_MAX_DIGITS}}});([0-9]{{1,3}})(?:\x07|\x1b\\)"
)
# 合図の途中で切れた形（終わりまで届いていないもの）
_PARTIAL_REST: Final = re.compile(
    rf"(?:[0-9a-fA-F]{{0,{defaults.MARKER_ID_MAX_DIGITS}}}|[0-9a-fA-F]{{1,{defaults.MARKER_ID_MAX_DIGITS}}};[0-9]{{0,3}}\x1b?)"
)

# 付けない理由
SKIP_DISABLED: Final = "marker_disabled"
SKIP_SHELL: Final = "unsupported_shell"
SKIP_SHELL_CHANGE: Final = "shell_change_command"
SKIP_EMPTY: Final = "empty_command"
SKIP_MULTILINE: Final = "multiline_command"
SKIP_HEREDOC: Final = "heredoc"
SKIP_UNCLOSED_QUOTE: Final = "unclosed_quote"
SKIP_COMMENT: Final = "trailing_comment"
SKIP_BACKSLASH: Final = "trailing_backslash"
SKIP_BACKGROUND: Final = "trailing_ampersand"
SKIP_SEPARATOR: Final = "trailing_separator"


def new_marker_id() -> str:
    """送るたびに作る、8桁の16進の番号。"""
    return secrets.token_hex(defaults.MARKER_ID_BYTES)


@dataclass(frozen=True)
class MarkedCommand:
    """送る文字（Enter は含まない）。目印を付けないときは、``marker_id`` が ``None`` で ``skip_reason`` に理由が入る。"""

    text: str
    marker_id: str | None
    skip_reason: str | None
    shell_change: bool


def _scan_quotes_and_comment(command: str) -> tuple[bool, bool]:
    """(引用符が閉じていないか, 引用符の外で語の頭に # があるか)。

    標準の語分け（shlex）は ``a#b`` の途中の # もコメントとして扱い、bash と違うので使わない。
    """
    quote: str | None = None
    word_start = True
    index = 0
    size = len(command)
    while index < size:
        char = command[index]
        if quote == "'":
            if char == "'":
                quote = None
        elif quote == '"':
            if char == "\\":
                index += 1
            elif char == '"':
                quote = None
        elif char == "\\":
            index += 1
            word_start = False
        elif char in "'\"":
            quote = char
            word_start = False
        elif char.isspace() or char in ";&|()<>":
            word_start = True
        elif char == "#" and word_start:
            return False, True
        else:
            word_start = False
        index += 1
    return quote is not None, False


def skip_reason(
    command: str,
    *,
    shell: str | None = defaults.DEFAULT_SHELL,
    use_marker: bool = True,
    extra_shell_change: Iterable[str] = (),
) -> str | None:
    """目印を付けない理由。付けてよければ ``None``。付けない向きは、プロンプトで判定するので安全側。"""
    if not use_marker:
        return SKIP_DISABLED
    if shell is None or shell.strip().casefold() not in defaults.MARKER_SHELLS:
        return SKIP_SHELL
    text = command.strip()
    if is_shell_change(text, extra_shell_change):
        return SKIP_SHELL_CHANGE
    if not text:
        return SKIP_EMPTY
    if "\n" in text or "\r" in text:
        return SKIP_MULTILINE
    if "<<" in text:
        return SKIP_HEREDOC
    unclosed, comment = _scan_quotes_and_comment(text)
    if unclosed:
        return SKIP_UNCLOSED_QUOTE
    if comment:
        return SKIP_COMMENT
    if text.endswith("\\"):
        return SKIP_BACKSLASH
    if text.endswith("&"):
        return SKIP_BACKGROUND
    if text.endswith((";", "|")):
        return SKIP_SEPARATOR
    return None


def marker_suffix(marker_id: str) -> str:
    """コマンドの後ろに足す終わりの目印の文字（``prepare`` が使う。承認の画面が「足した部分」を畳んで見せるときも同じものを使う）。"""
    return f" ; printf '\\033]7701;{MARKER_WORD};{marker_id};%d\\007' $?"


def prepare(
    command: str,
    *,
    shell: str | None = defaults.DEFAULT_SHELL,
    use_marker: bool = True,
    extra_shell_change: Iterable[str] = (),
    id_factory: Callable[[], str] = new_marker_id,
) -> MarkedCommand:
    """送る文字を作る。目印を付けるときは、送るたびに新しい番号を作る（``id_factory`` は試験で差し替える）。"""
    text = command.strip()
    shell_change = is_shell_change(text, extra_shell_change)
    reason = skip_reason(command, shell=shell, use_marker=use_marker, extra_shell_change=extra_shell_change)
    if reason is not None:
        return MarkedCommand(text=text, marker_id=None, skip_reason=reason, shell_change=shell_change)
    marker_id = id_factory()
    sent = f"{text}{marker_suffix(marker_id)}"
    return MarkedCommand(text=sent, marker_id=marker_id, skip_reason=None, shell_change=False)


def _could_continue(tail: str) -> bool:
    """``tail``（ESC で始まる）が、合図の途中まででまだ終わっていない形か。"""
    if len(tail) <= len(_SIGNAL_HEAD):
        return _SIGNAL_HEAD.startswith(tail)
    return tail.startswith(_SIGNAL_HEAD) and _PARTIAL_REST.fullmatch(tail[len(_SIGNAL_HEAD):]) is not None


@dataclass(frozen=True)
class ScanResult:
    """1回の読み取りの結果。

    ``text``：画面へ渡す文字（合図を取り除いたもの。合図の途中で切れた文字は次の読み取りまで預かる）。
    ``exit_code``：自分の番号の合図が見つかったときの終了コード。
    ``found_at``：自分の合図があった位置（``text`` の中の位置。そこまでがコマンドの出力）。
    ``signals``：見つけた全部の合図（番号・終了コード。届いた順。自分の番号以外も含む。REQ-42：続けて送るとき、途中の行の終了コードを拾うため）。
    """

    text: str
    exit_code: int | None
    found_at: int | None
    signals: tuple[tuple[str, int], ...] = ()


class MarkerScanner:
    """受け取った文字を順に読み、自分の番号の合図を見つける（塊の境目で切れていても見つける）。"""

    def __init__(self, marker_id: str | None) -> None:
        self._marker_id = marker_id.lower() if marker_id else None
        self._held = ""

    @property
    def held(self) -> str:
        return self._held

    def feed(self, chunk: str) -> ScanResult:
        data = self._held + chunk
        self._held = ""
        out: list[str] = []
        length = 0
        exit_code: int | None = None
        found_at: int | None = None
        signals: list[tuple[str, int]] = []
        position = 0
        for match in _SIGNAL.finditer(data):
            piece = data[position : match.start()]
            out.append(piece)
            length += len(piece)
            position = match.end()
            signals.append((match.group(1).lower(), int(match.group(2))))
            if self._marker_id is not None and exit_code is None and match.group(1).lower() == self._marker_id:
                exit_code = int(match.group(2))
                found_at = length
        rest = data[position:]
        keep_from = self._partial_start(rest)
        if keep_from is not None:
            self._held = rest[keep_from:]
            rest = rest[:keep_from]
        out.append(rest)
        return ScanResult(text="".join(out), exit_code=exit_code, found_at=found_at, signals=tuple(signals))

    @staticmethod
    def _partial_start(rest: str) -> int | None:
        start = max(len(rest) - defaults.MARKER_CARRY_LIMIT, 0)
        index = rest.find("\x1b", start)
        while index != -1:
            if _could_continue(rest[index:]):
                return index
            index = rest.find("\x1b", index + 1)
        return None

    def flush(self) -> str:
        """受け取りの流れが終わるとき、預かっていた文字を返す（合図にならなかった文字）。"""
        held, self._held = self._held, ""
        return held
