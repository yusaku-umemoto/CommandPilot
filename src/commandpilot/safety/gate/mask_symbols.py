"""伏せ字の記号を、文字の中から探す（CommandPilot が書いた。DriftPilot からの写しではない。REQ-37、ADR-0013 決定2・ADR-0017）。

LLM が返したコマンドに、伏せ字の部品が LLM へ送る文字へ入れる記号（``<secret:3>`` など）がそのまま入っていたら、実際の値ではなく記号を
機器へ打つことになる（パスワードを ``<secret:1>`` に変えてしまう、など）。送信ゲートはその行を送らずに止める。このファイルは見つけるだけ。
（伏せ字の部品のフォルダ ``safety/masking/`` は DriftPilot からの写しの置き場で、写したファイル以外を置かない決まり（試験が見る）なので、ここに置く）

探す記号は、伏せ字の部品（``apply.py``・``masking.py``・``fold.py``）が LLM へ送る文字に入れる次の形。``<`` のふつうのリダイレクト（``cat < f``）には当たらない。
- ``<secret:N>``（N は数）
- ``<既知の秘密>``
- ``<値>``（伏せた値の場所を示す書き方）
- ``<長い語>``
- ``<折り返しの続きがある秘密の行>``
- ``<見えない文字のある行>``
- ``<num>``・``<ipv4>``・``<mac>``・``<range>``・``<hash>``（「形の印」で、数・アドレス・範囲・ハッシュを畳んだ記号）
- ``…``（U+2026。秘密の値を消した場所の印。行の途中の ``Authorization: …``・パスワードのハッシュの ``$6$…``・形の印の秘密語より後ろ）。
  機器へ送るコマンドに「…」が要る場面はほとんどなく、止めた場合も人に回るか AI が案を作り直すだけなので、止める（決定者の決定）
- ``<名前>``：名前が、伏せ字の部品が秘密語として使う一覧（``normalize_words()`` の初期値。設定で足した語は呼ぶ側が ``extra_secret_words`` で渡す）か、
  XML の専用名（``value``）に当たるもの。大文字・小文字の扱いは部品の判定と同じ（完全に同じ文字）。``<name>`` のような一般の語は止めない
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final

from commandpilot.safety.masking.mask_patterns import XML_SECRET_NAMES
from commandpilot.safety.masking.masking import normalize_words

ELLIPSIS: Final = "…"

SYMBOL_PATTERNS: Final = (
    r"<secret:\d+>",
    "<既知の秘密>",
    "<値>",
    "<長い語>",
    "<折り返しの続きがある秘密の行>",
    "<見えない文字のある行>",
    # 「形の印」で数・アドレス・ハッシュを畳んだ記号（masking/fold.py の fold_word が作る）。bash では ``<num>`` が入力の切り替えに読まれる
    "<num>",
    "<ipv4>",
    "<mac>",
    "<range>",
    "<hash>",
    ELLIPSIS,
)
_SYMBOLS: Final = re.compile("|".join(pattern if pattern.startswith("<secret") else re.escape(pattern) for pattern in SYMBOL_PATTERNS))
# 伏せ字の部品が作る XML のタグの形（``<名前>``。masking.py の ``f"<{name}>"``）
_TAG: Final = re.compile(r"<([A-Za-z][\w-]*)>")


def _tag_names(extra_secret_words: Iterable[str]) -> frozenset[str]:
    return frozenset(normalize_words(extra_secret_words)) | XML_SECRET_NAMES


def find_mask_symbols(text: str, extra_secret_words: Iterable[str] = ()) -> tuple[str, ...]:
    """文字の中の伏せ字の記号を、出てきた順に（重複を除いて）返す。無ければ空。"""
    hits: list[tuple[int, str]] = [(match.start(), match.group(0)) for match in _SYMBOLS.finditer(text)]
    names = _tag_names(extra_secret_words)
    hits += [(match.start(), match.group(0)) for match in _TAG.finditer(text) if match.group(1) in names]
    found: list[str] = []
    for _, symbol in sorted(hits):
        if symbol not in found:
            found.append(symbol)
    return tuple(found)


def has_mask_symbol(text: str, extra_secret_words: Iterable[str] = ()) -> bool:
    return bool(find_mask_symbols(text, extra_secret_words))
