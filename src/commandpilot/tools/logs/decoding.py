"""文字コードの見分けと読み込み（ADR-0026 決定3）。

- 指定があれば、その文字コードで読む
- 指定がなければ、先頭が UTF-8 の BOM なら utf-8-sig、そうでなければ UTF-8 として厳密に読み、
  1か所でも読めなければ cp932（Windows 版の Shift_JIS。Tera Term が使う形）で読み直す
- 読めないバイトは置き換えの文字（U+FFFD）にする。黙って捨てない（数は ``replaced`` に入れる）
- 先頭に残った BOM の文字は取る
"""

from __future__ import annotations

import codecs
from dataclasses import dataclass

from commandpilot.tools.logs.model import LogReadError

REPLACEMENT = "\ufffd"
_BOM = "\ufeff"


@dataclass(frozen=True)
class DecodedText:
    text: str
    encoding: str
    auto: bool
    replaced: int


def decode_log(data: bytes, encoding: str | None = None) -> DecodedText:
    """バイト列を文字にする。分からない文字コードの名前は LogReadError。"""
    if encoding:
        try:
            text = data.decode(encoding, errors="replace")
        except LookupError as e:  # 名前が分からない・文字の符号ではない（rot13 など）
            raise LogReadError(f"文字コードの名前が分かりません：{encoding}") from e
        return _result(text, encoding, auto=False)
    if data.startswith(codecs.BOM_UTF8):
        return _result(data.decode("utf-8-sig", errors="replace"), "utf-8-sig", auto=True)
    try:
        return _result(data.decode("utf-8"), "utf-8", auto=True)
    except UnicodeDecodeError:
        return _result(data.decode("cp932", errors="replace"), "cp932", auto=True)


def _result(text: str, encoding: str, *, auto: bool) -> DecodedText:
    if text.startswith(_BOM):
        text = text[len(_BOM) :]
    return DecodedText(text=text, encoding=encoding, auto=auto, replaced=text.count(REPLACEMENT))
