"""分類を「何が決めたか」で言い直す（REQ-84。承認の画面の各コマンドの横のラベル「変更・パターン」に使う。計算だけ）。

決めたものは5つ：
- ``llm``（LLM）：LLM の判定で参照系にした行
- ``allowlist``（許可リスト）：常に許可（覚えたもの）に当たった行
- ``pattern``（パターン）：最後の分類と同じ区分の一覧の項目に当たった行。その項目の識別子も返す（部分が複数ある行は、いちばん重い区分の項目だけ）
- ``unmatched``（該当なし）：一覧のどれにも当たらないことだけが理由の「分類不明」
- ``rule``（規則）：それ以外。リダイレクト・``$`` の展開・パイプの右・内容を判定できない実行など、コードの決まりで決まった行

分類・印は変えない（読むだけ）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from commandpilot.safety.classify.types import Category, Classification

KIND_LLM: Final = "llm"
KIND_ALLOWLIST: Final = "allowlist"
KIND_PATTERN: Final = "pattern"
KIND_UNMATCHED: Final = "unmatched"
KIND_RULE: Final = "rule"
KIND_LABELS: Final = {
    KIND_LLM: "LLM",
    KIND_ALLOWLIST: "許可リスト",
    KIND_PATTERN: "パターン",
    KIND_UNMATCHED: "該当なし",
    KIND_RULE: "規則",
}
# 理由の区分の名前 → 分類（一覧の項目に当たった理由の区分。承認の画面・rules check と同じ名前）
SECTION_CATEGORY: Final = {
    "参照系": Category.READ,
    "変更": Category.CHANGE,
    "危険": Category.DANGER,
    "分類不明（上書き）": Category.UNKNOWN,
}


@dataclass(frozen=True)
class PatternRef:
    """当たった一覧の項目（識別子・項目の文・ファイル名・区分）。"""

    ident: str
    item: str
    source: str
    section: str


@dataclass(frozen=True)
class Decision:
    """分類を決めたもの。``patterns`` は ``kind`` が ``pattern`` のときだけ入る。"""

    kind: str
    patterns: tuple[PatternRef, ...] = ()

    @property
    def label(self) -> str:
        return KIND_LABELS[self.kind]


def decide(line: Classification) -> Decision:
    """1行の分類を、何が決めたかに言い直す。"""
    if line.llm_judgment is not None:
        return Decision(KIND_LLM)
    if line.standing is not None and line.category is Category.READ:
        return Decision(KIND_ALLOWLIST)
    patterns: list[PatternRef] = []
    for reason in line.reasons:
        if reason.entry_id and SECTION_CATEGORY.get(reason.section) is line.category:
            ref = PatternRef(reason.entry_id, reason.item, reason.source, reason.section)
            if all(known.ident != ref.ident for known in patterns):
                patterns.append(ref)
    if patterns:
        return Decision(KIND_PATTERN, tuple(patterns))
    if line.unmatched and line.category is Category.UNKNOWN:
        return Decision(KIND_UNMATCHED)
    return Decision(KIND_RULE)
