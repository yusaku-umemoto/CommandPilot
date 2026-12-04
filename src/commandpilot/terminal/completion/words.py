"""語に分けることと、語ごとの前方一致（ADR-0003 決定9 の `after` の規則）。

`after`・`hostnameCommand` の各語・`destructiveConfirms` の `after` は、すべてこの関数で照合する。
"""

from __future__ import annotations

from collections.abc import Sequence


def split_words(text: str) -> tuple[str, ...]:
    return tuple(text.split())


def _words(value: str | Sequence[str]) -> tuple[str, ...]:
    return split_words(value) if isinstance(value, str) else tuple(value)


def command_matches(command: str | Sequence[str], definition: str | Sequence[str]) -> bool:
    """定義の N 語のそれぞれについて、コマンドの同じ位置の語が定義の語の先頭部分なら真（大文字小文字を区別しない）。

    例：`ab cd ef` は `abc cde` に一致し、`ab` は一致しない。定義が空なら偽。
    """
    cmd = _words(command)
    dfn = _words(definition)
    if not dfn or len(cmd) < len(dfn):
        return False
    return all(d.casefold().startswith(c.casefold()) for c, d in zip(cmd, dfn))
