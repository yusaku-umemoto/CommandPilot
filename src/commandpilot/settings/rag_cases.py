"""機器のフォルダに結ぶ「RAG で検索する案件」の値の型と、案件の名前の確かめ（ADR-0039 決定3。REQ-75）。

AI が PartsPilot-rag で検索してよい案件は、機器のフォルダに結んだ案件だけ。結ぶ値は、識別子が使える PartsPilot（PartsPilot-rag 0.2.7〜）では
案件の識別子（英小文字と数字の32文字）、古い PartsPilot では案件の名前（決定者 2026-11-28）。この型は、どちらも「案件の値」の文字として持つ
（以下の ``names`` は、識別子か名前の並び）。保存した値は勝手に書き換えない。
フォルダの設定は ``RagCases``（mode は ``inherit``＝親のフォルダを引き継ぐ・``none``＝なし・``list``＝案件の値の並び）。
いちばん上まで引き継ぐなら「なし」（全体の既定は「なし」で固定。設定項目は作らない）。

案件の値の形の確かめは、このファイルの1か所だけ（``valid_case_name``。識別子も名前として使える形）。PartsPilot-rag の呼び出し（pilot_call/rag.py）も、これを使う。
1つのフォルダに結べる案件は ``MAX_CASES`` 件まで。同じ値は重ねて持てない。値は設定ファイルから来るので、使う前に必ず確かめる。

確認の画面・取り込みの確認・機器を動かす表に出す文では、識別子だけを出さず、案件の名前も出す（``case_label``）。名前は、画面が案件の一覧
（rag-status）を読んだときに ``remember_case_names`` で覚える（メモリの中だけ。ファイルには書かない）。
"""

from __future__ import annotations

import re
import threading
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

INHERIT: Final = "inherit"  # 親のフォルダを引き継ぐ
NONE_MODE: Final = "none"  # 結ばない（検索しない）
LIST_MODE: Final = "list"  # 案件の名前の並び（1件以上）
MODES: Final = (INHERIT, NONE_MODE, LIST_MODE)

MAX_CASES: Final = 20  # 1つのフォルダに結べる案件の数（Claude の判断。決定者に未確認）
MAX_CASE_NAME: Final = 240
_BAD_CATEGORIES: Final = ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")


def valid_case_name(name: object) -> bool:
    """案件の名前として使えるか（240 文字まで・空でない・/ と \\ と制御文字を含まない・. か _ で始まらない）。"""
    if not isinstance(name, str) or not name.strip() or len(name) > MAX_CASE_NAME:
        return False
    if "/" in name or "\\" in name or name.startswith((".", "_")):
        return False
    return all(unicodedata.category(ch) not in _BAD_CATEGORIES for ch in name)


def check_case_names(names: object) -> tuple[str, ...]:
    """案件の値（識別子か名前）の並びを確かめる（1〜``MAX_CASES`` 件・重ならない・名前として使える形）。違えば ``ValueError``（文に値は入れない）。"""
    if not isinstance(names, (list, tuple)) or not names:
        raise ValueError("案件の値（識別子か名前）の並びは1件以上にしてください（結ばないときは none）")
    if len(names) > MAX_CASES:
        raise ValueError(f"1つのフォルダに結べる案件は{MAX_CASES}件までです")
    for item in names:
        if not valid_case_name(item):
            raise ValueError("案件の名前が使えません（240 文字まで・/ や \\ や制御文字を含まない・. か _ で始まらない）")
    if len(set(names)) != len(names):
        raise ValueError("案件の名前が重なっています")
    return tuple(str(item) for item in names)


@dataclass(frozen=True)
class RagCases:
    """フォルダに結んだ案件。mode は inherit・none・list。list のときだけ names（結んだ順）を持つ。"""

    mode: str
    names: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ValueError(f"mode が違う: {self.mode!r}")
        if self.mode == LIST_MODE:
            check_case_names(self.names)
        elif self.names:
            raise ValueError("案件の値の並びは mode が list のときだけ持てる")

    @property
    def any(self) -> bool:
        return self.mode == LIST_MODE


CASES_INHERIT: Final = RagCases(INHERIT)
CASES_NONE: Final = RagCases(NONE_MODE)


def cases_of(names: Sequence[str]) -> RagCases:
    """名前の並びから作る（空は「なし」）。名前は確かめる（違えば ``ValueError``）。"""
    checked = check_case_names(list(names)) if names else ()
    return RagCases(LIST_MODE, checked) if checked else CASES_NONE


_CASE_ID: Final = re.compile(r"[a-z0-9]{32}")
_NAMES_LOCK = threading.Lock()
_NAMES: dict[str, str] = {}  # 最後に読んだ案件の一覧の、識別子 → 名前（メモリの中だけ）
_NAMES_LOADED = False


def is_case_id(value: object) -> bool:
    """案件の識別子の形か（英小文字と数字の32文字）。"""
    return isinstance(value, str) and _CASE_ID.fullmatch(value) is not None


def remember_case_names(names_by_id: Mapping[str, str]) -> None:
    """案件の一覧（rag-status）を読んだとき、識別子 → 名前を覚える（前に覚えたものは置き換える）。"""
    global _NAMES_LOADED  # noqa: PLW0603
    with _NAMES_LOCK:
        _NAMES.clear()
        _NAMES.update({key: name for key, name in names_by_id.items() if is_case_id(key)})
        _NAMES_LOADED = True


def case_label(value: str) -> str:
    """確認の画面などに出す案件の文。名前の形の値はそのまま。識別子は「名前（識別子 頭8文字…）」にする。
    一覧に無い識別子は「識別子 頭8文字…（PartsPilot の一覧に見つかりません）」、まだ一覧を読んでいないときは「識別子 頭8文字…（名前は未取得）」。"""
    if not is_case_id(value):
        return value
    short = f"識別子 {value[:8]}…"
    with _NAMES_LOCK:
        name = _NAMES.get(value)
        loaded = _NAMES_LOADED
    if name:
        return f"{name}（{short}）"
    return f"{short}（PartsPilot の一覧に見つかりません）" if loaded else f"{short}（名前は未取得）"


def case_labels(values: Sequence[str]) -> list[str]:
    return [case_label(item) for item in values]


def cases_value(cases: RagCases) -> str | list[str]:
    """保存・監査ログ・画面の値の形：``"inherit"``・``"none"``・名前の並び。"""
    return list(cases.names) if cases.mode == LIST_MODE else cases.mode


def cases_from_value(value: object) -> RagCases:
    """保存した値・ファイルの値から作る。読めない値は「引き継ぐ」（初期値）。"""
    if isinstance(value, str) and value == NONE_MODE:
        return CASES_NONE
    if isinstance(value, list) and value and all(isinstance(item, str) for item in value):
        try:
            return RagCases(LIST_MODE, check_case_names(value))
        except ValueError:
            return CASES_INHERIT
    return CASES_INHERIT


def common_names(first: Sequence[str], second: Sequence[str]) -> tuple[str, ...]:
    """両方にある名前（first の順）。ファイルの値と保存した値の共通部分を決める。"""
    return tuple(name for name in first if name in set(second))


def widened(before: Sequence[str], after: Sequence[str]) -> bool:
    """after に、before に無い案件が入るか（案件を足す・「なし」から変える＝結びつけが広がる）。"""
    return any(name not in set(before) for name in after)


__all__ = [
    "CASES_INHERIT",
    "CASES_NONE",
    "INHERIT",
    "LIST_MODE",
    "MAX_CASES",
    "MAX_CASE_NAME",
    "MODES",
    "NONE_MODE",
    "RagCases",
    "cases_from_value",
    "cases_of",
    "cases_value",
    "case_label",
    "case_labels",
    "check_case_names",
    "is_case_id",
    "remember_case_names",
    "common_names",
    "valid_case_name",
    "widened",
]
