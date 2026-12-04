"""ID はコードが付ける（ADR-0020 決定3）。

完了の条件・手順・事実などの ID は必ずコードが付ける。LLM には一覧を「1. …」「2. …」と番号付きで見せ、番号で答えさせる。
LLM の答えの番号から ID に直すのはコード（このファイルの ``ids_from_numbers``）。

- 番号は1から。範囲外・0・負の数・数でないものは誤り（部品は ``PartStopped``（番号が一覧に無い）で止まる）
- 同じ番号が重なったら1つにする（最初に出た順を保つ）
- 一覧の文に利用者の文が入ることがある。1行にそろえ（行頭の「2. 」のような偽の番号を作れないように）、
  信用しないデータの区切りの中に入れて渡す（``numbered_block``）
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from commandpilot.llm.gateway import DataBlock, Value
from commandpilot.parts.runtime import STOP_BAD_NUMBER, PartStopped

_DIGITS = re.compile(r"[0-9]+")


def _one_line(text: str) -> str:
    return " ".join(text.split())


def numbered_text(items: Sequence[tuple[str, str]]) -> str:
    """(ID, 文) の一覧を、番号付きの文にする。ID は見せない（LLM は番号で答える）。"""
    return "\n".join(f"{number}. {_one_line(text)}" for number, (_id, text) in enumerate(items, start=1))


def numbered_pieces(items: Sequence[tuple[str, str]]) -> list[str | Value]:
    """番号付きの一覧を、整形の文（「1. 」と改行）と値（元の文のまま。1行にそろえるのは関所が伏せ字の後にする）に分けた並びにする。

    関所は値を、番号を付ける前の形で伏せ字にかける（行頭から探す規則が、「1. 」の後ろでは当たらないため）。
    """
    pieces: list[str | Value] = []
    for number, (_id, text) in enumerate(items, start=1):
        if number > 1:
            pieces.append("\n")
        pieces.extend((f"{number}. ", Value(text)))
    return pieces


def numbered_block(source: str, items: Sequence[tuple[str, str]]) -> DataBlock:
    """番号付きの一覧を、信用しないデータの区切りに入れる形にする（値は関所が整形の前に伏せ字にかける）。"""
    return DataBlock.of_pieces(source, numbered_pieces(items))


def ids_from_numbers(numbers: Sequence[object], items: Sequence[tuple[str, str]]) -> list[str]:
    """LLM の答えの番号を ID に直す。誤りがあれば ``PartStopped``（番号が一覧に無い）。"""
    ids: list[str] = []
    for value in numbers:
        number = _as_number(value)
        if number is None:
            raise PartStopped(STOP_BAD_NUMBER, detail="番号が数ではありません")
        if not 1 <= number <= len(items):
            raise PartStopped(STOP_BAD_NUMBER, detail=f"番号 {number} は一覧（1〜{len(items)}）にありません")
        picked = items[number - 1][0]
        if picked not in ids:
            ids.append(picked)
    return ids


def _as_number(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and _DIGITS.fullmatch(value.strip()):
        return int(value.strip())
    return None
