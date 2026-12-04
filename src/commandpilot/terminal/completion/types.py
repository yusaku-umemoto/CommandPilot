"""プロンプトの照合が使う型（写し元：ConvoyPilot 2e09088 の core/engine/types.py のうち3つの型と初期値だけ）。

写したのは `PromptMatch`・`PromptState`・`INITIAL_PROMPT_STATE`・`HostnameCandidate` だけ（中身は写し元のまま）。
写し元の残り（行の結果・待ち受けの種類・規則の型など）は、CommandPilot では使わないので写さない。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True)
class PromptMatch:
    privilege: str
    mode: str | None
    truncated: bool


@dataclass(frozen=True)
class PromptState:
    """機器ごとにエンジンが持つ状態（ADR-0003 決定4）。大元・終わりの文字の集合・特権の記号・直前のモード部分。"""

    base: str | None
    terminators: frozenset[str]
    privilege: str | None
    mode: str | None

    def __post_init__(self) -> None:
        if not isinstance(self.terminators, frozenset) or not {">", "#"} <= self.terminators:
            raise ValueError(f"terminators は > と # を含む frozenset にします: {self.terminators!r}")

    def observed(self, match: PromptMatch) -> PromptState:
        """特権の記号とモード部分だけを置き換えた写し。切り詰めた形で一致しても大元は上書きしない（決定5）。"""
        return PromptState(base=self.base, terminators=self.terminators, privilege=match.privilege,
                           mode=match.mode)


INITIAL_PROMPT_STATE: Final = PromptState(base=None, terminators=frozenset({">", "#"}), privilege=None, mode=None)


@dataclass(frozen=True)
class HostnameCandidate:
    base: str
    mode: str | None
    privilege: str
    prefix_excluded: bool
