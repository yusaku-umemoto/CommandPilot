"""シェルが変わるコマンドを見つける（ADR-0011 決定3。REQ-35）。

送るコマンドを語に分け（shlex）、一覧の1件がN語なら、コマンドの先頭のN語と比べる。最初の語は、``/usr/bin/ssh`` のように
パス付きでもファイル名の部分で比べる（見逃すより多めに当てるほうが安全：当たったら目印を付けず、プロンプトで判定する）。
利用者は一覧に足せるが、既定の一覧は消せない。
"""

from __future__ import annotations

import shlex
from collections.abc import Iterable
from pathlib import PurePosixPath

from commandpilot.terminal.completion.defaults import SHELL_CHANGE_COMMANDS


class ShellChangeListError(ValueError):
    """足そうとした「シェルが変わるコマンド」が、空か、語に分けられない。"""


def _split(command: str) -> tuple[str, ...] | None:
    try:
        return tuple(shlex.split(command))
    except ValueError:
        return None


def _first_word(word: str) -> str:
    return PurePosixPath(word).name or word


def normalize_additions(extra: Iterable[str]) -> tuple[tuple[str, ...], ...]:
    """利用者が足した一覧を、語の並びにする。空か、語に分けられないものがあれば ``ShellChangeListError``。"""
    result: list[tuple[str, ...]] = []
    for item in extra:
        if not isinstance(item, str) or not item.strip():
            raise ShellChangeListError("シェルが変わるコマンドに、空のものは足せません")
        words = _split(item)
        if not words:
            raise ShellChangeListError(f"シェルが変わるコマンドを語に分けられません: {item!r}")
        result.append((_first_word(words[0]), *words[1:]))
    return tuple(result)


def default_entries() -> tuple[tuple[str, ...], ...]:
    return tuple(tuple(entry.split()) for entry in SHELL_CHANGE_COMMANDS)


def is_shell_change(command: str, extra: Iterable[str] = ()) -> bool:
    """送るコマンド（目印を付ける前の文字）が、シェルが変わるコマンドの一覧のどれかに当たるか。

    ``extra`` は利用者が足した分（既定の一覧に足すだけ）。語に分けられないコマンド（引用符が閉じていない）は
    当たらないとする（引用符の閉じていないコマンドには、目印の側が付けない）。
    """
    entries = default_entries() + normalize_additions(extra)
    words = _split(command)
    if not words:
        return False
    head = (_first_word(words[0]), *words[1:])
    return any(len(head) >= len(entry) and head[: len(entry)] == entry for entry in entries)
