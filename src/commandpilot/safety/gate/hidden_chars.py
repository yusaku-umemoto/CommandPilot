"""人の目に見えない文字を探す（REQ-44。ADR-0013 決定2・ADR-0015 決定5）。

送信ゲートが、機器へ送るコマンドと確認の質問への答えから、人が画面で見た文字と機器が受け取る文字を食い違わせる文字を見つけるための小さな部品。
断る文字は Unicode の種類で決める。

- 書式の文字（Cf。幅のない空白 U+200B・U+200C・U+200D・U+FEFF、文字の向きを変える U+202A〜202E・U+2066〜2069、タグ文字など）
- 行区切り（Zl。U+2028）・段落区切り（Zp。U+2029）
- 対になっていないサロゲート（Cs）
- ふつうの空白（U+0020）以外の空白（Zs。全角空白 U+3000・NBSP U+00A0 など）

制御文字（Cc）は、ゲートの別の検査の担当なので、ここでは扱わない（タブの扱いも変わらない）。私有領域（Co）と未割り当て（Cn）は断らない。
日本語などふつうの文字（L・M・N・P・S の種類）も断らない。

返すのは ``\\uNNNN`` の形の文字列で、文字そのものは返さない（止めた理由の文に、見えない文字を出さないため）。
画面の承認の文で文字を見えるようにする仕組み（``cli/render_gate.py``）とは、一覧を共有しない（中核は CLI に頼らない。ADR-0004）。
"""

from __future__ import annotations

import unicodedata
from typing import Final

HIDDEN_CATEGORIES: Final = frozenset({"Cf", "Zl", "Zp", "Cs", "Zs"})


def is_hidden(char: str) -> bool:
    """この1文字が、断る見えない文字か。ふつうの空白 U+0020 は断らない。"""
    return char != " " and unicodedata.category(char) in HIDDEN_CATEGORIES


def escape(char: str) -> str:
    """1文字を ``\\uNNNN`` の形にする（U+FFFF より大きい文字は ``\\UNNNNNNNN``）。0x100 より小さい文字も4桁で書く。"""
    code = ord(char)
    return f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}"


def find_hidden(text: str) -> tuple[str, ...]:
    """見つかった見えない文字を、出てきた順に、重なりなく ``\\uNNNN`` の形で返す。無ければ空の組。"""
    found: list[str] = []
    for char in text:
        if is_hidden(char):
            shown = escape(char)
            if shown not in found:
                found.append(shown)
    return tuple(found)
