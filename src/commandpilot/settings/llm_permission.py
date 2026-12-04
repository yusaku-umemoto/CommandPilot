"""LLM の許可の値の型（ADR-0017 決定2。REQ-70 で「すべてのプロファイル」と全体の既定を足した）。

フォルダの「使ってよい LLM プロファイル」と、全体の既定（``config.toml`` の ``[safety] llm_profiles_default``）が同じ型を使う。
``settings/config.py`` と ``settings/devices/model.py`` の両方から読み込めるように、どちらにも頼らない場所に置く
（読み込みの輪を作らないため）。``model.py`` は、ここの名前を今までどおり出し直す。

種類（mode）：
- ``inherit``：親のフォルダを引き継ぐ（フォルダだけ。全体の既定には書けない）
- ``none``：許可しない
- ``list``：選んだプロファイルの ID の並び（1件以上）
- ``all``：すべてのプロファイル（今あるものと、あとから追加したものも許す）
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from commandpilot.settings.llm_profiles import is_profile_id

INHERIT: Final = "inherit"  # 親を引き継ぐ（llm_profiles・must_approve の値の書き方）
NO_PERMISSION: Final = "none"  # 許可なし（llm_profiles の明示）
LIST_MODE: Final = "list"  # ID の一覧
ALL_MODE: Final = "all"  # すべてのプロファイル（あとから追加したものも許す）

MODES: Final = (INHERIT, NO_PERMISSION, LIST_MODE, ALL_MODE)


@dataclass(frozen=True)
class LlmPermission:
    """使ってよい LLM プロファイル。mode は inherit・none・list（ID の一覧）・all（すべて）。"""

    mode: str
    profile_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ValueError(f"mode が違う: {self.mode!r}")
        if self.mode == LIST_MODE:
            if not self.profile_ids:
                raise ValueError("ID の一覧は1件以上にする（許可なしは none）")
        elif self.profile_ids:
            raise ValueError("ID の一覧は mode が list のときだけ持てる")

    @property
    def is_all(self) -> bool:
        return self.mode == ALL_MODE

    def allows(self, profile_id: str) -> bool:
        """そのプロファイルを許すか（all はすべて、list は並びにあるもの）。inherit・none は許さない。"""
        return self.mode == ALL_MODE or (self.mode == LIST_MODE and profile_id in self.profile_ids)

    @property
    def any(self) -> bool:
        """どれか1つでも許すか。"""
        return self.mode in (ALL_MODE, LIST_MODE)


PERMISSION_INHERIT: Final = LlmPermission(INHERIT)
PERMISSION_NONE: Final = LlmPermission(NO_PERMISSION)
PERMISSION_ALL: Final = LlmPermission(ALL_MODE)


def permission_of(profile_ids: tuple[str, ...] | list[str]) -> LlmPermission:
    """ID の一覧から作る（空は許可なし）。"""
    ids = tuple(profile_ids)
    return LlmPermission(LIST_MODE, ids) if ids else PERMISSION_NONE


def ids_valid(ids: object) -> bool:
    """ID の一覧の形（1件以上・重ならない・ID の形）。"""
    return (
        isinstance(ids, (list, tuple))
        and bool(ids)
        and all(is_profile_id(item) for item in ids)
        and len(set(ids)) == len(ids)
    )


__all__ = [
    "ALL_MODE",
    "INHERIT",
    "LIST_MODE",
    "MODES",
    "NO_PERMISSION",
    "PERMISSION_ALL",
    "PERMISSION_INHERIT",
    "PERMISSION_NONE",
    "LlmPermission",
    "ids_valid",
    "permission_of",
]
