"""分類の上書きの変更を、行ごとに比べる（REQ-84。計算だけ。何も書かない）。

前の並びと後の並びを、項目の識別子で突き合わせて、足す（add）・変える（change）・消す（remove）の行にする。
各行は「前の分類 → 後の分類」を持つ。前の分類は、上書きが無ければ元の分類。**分類が軽くなる向きなら弱める行**
（危険 → 分類不明 → 変更 → 参照系の順に軽い）。弱める行が1つでもあれば、確認の窓と監査ログの確認が要る変更になる。
上書きを消して元の分類に戻す行も、元の分類のほうが軽ければ弱める行。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from commandpilot.safety.classify.overrides import CATEGORY_KEYS, RuleOverride, category_label

ADD: Final = "add"
CHANGE: Final = "change"
REMOVE: Final = "remove"
ACTION_LABELS: Final = {ADD: "足す", CHANGE: "変える", REMOVE: "消す"}


@dataclass(frozen=True)
class RuleChange:
    """変更の1行。``override`` は、足す・変えるなら新しい上書き、消すなら消す上書き。"""

    action: str
    override: RuleOverride
    before: str  # 変更の前の分類の鍵（上書きが無ければ元の分類）
    after: str  # 変更の後の分類の鍵

    @property
    def weakening(self) -> bool:
        return CATEGORY_KEYS[self.after].weight < CATEGORY_KEYS[self.before].weight

    def row(self) -> dict[str, Any]:
        """監査ログの ``changes`` の1行（名前 → 文字・真偽）。項目の文は画面に出すものと同じ。"""
        item = self.override
        return {"action": self.action, "file": item.file, "section": item.section, "item": item.item, "original": item.original,
                "new": self.after, "ident": item.ident, "weakening": self.weakening}

    def text(self) -> str:
        item = self.override
        return f"{ACTION_LABELS[self.action]}：{item.item}（{item.file}）　{category_label(self.before)} → {category_label(self.after)}"


def diff(before: Sequence[RuleOverride], after: Sequence[RuleOverride]) -> tuple[RuleChange, ...]:
    """前の並びから後の並びへの変更の行（識別子の順。同じ項目で中身が同じなら行にしない）。"""
    old = {item.ident: item for item in before}
    new = {item.ident: item for item in after}
    rows: list[RuleChange] = []
    for ident in sorted({*old, *new}):
        was, now = old.get(ident), new.get(ident)
        if was is not None and now is not None:
            if was.new != now.new or was.original != now.original:
                rows.append(RuleChange(CHANGE, now, was.new, now.new))
        elif now is not None:
            rows.append(RuleChange(ADD, now, now.original, now.new))
        elif was is not None:
            rows.append(RuleChange(REMOVE, was, was.new, was.original))
    return tuple(rows)


def weakening(changes: Sequence[RuleChange]) -> tuple[RuleChange, ...]:
    return tuple(change for change in changes if change.weakening)
