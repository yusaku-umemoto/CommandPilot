"""コマンドの分類の上書き（REQ-84）を、読んで見せる（読むだけ。何も書かない）。

画面のコマンドの分類ルールの窓（gui/bridge.py）と CLI（``rules overrides``。cli/rules_cmd.py）が使う。上書きを変える口は、ここにはない
（変える計画は safety/protected/operations.py の ``plan_rule_override``、書く口は change.py だけ）。そのため、この部品は change.py を import せず、
CLI の読むだけのファイルからも使える（効く値を読む guard.py と同じ扱い）。

- ``rule_row``：機種と識別子から、今の一覧の項目を引き直す（承認の画面の「パターン」ボタン。画面から受けるのは、この2つだけ）
- ``rule_search``：コマンドを実際に分類して、当たった項目を出す（コマンドが空なら、一覧の最初の部分）
- ``rule_overrides_state``：その機種の上書きの一覧（効いているもの・確かめ待ち・使えないもの）
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from commandpilot.safety.classify import RuleFormatError, Rules, classify, load_rules
from commandpilot.safety.classify.decision import decide
from commandpilot.safety.classify.loader import SUPPORTED_OS
from commandpilot.safety.classify.overrides import (
    OVERRIDES_LABEL,
    RuleOverride,
    RuleRef,
    category_label,
    find_ref,
    list_refs,
    refs_for_reasons,
)
from commandpilot.safety.protected import guard
from commandpilot.safety.protected.guard import ProtectedPaths
from commandpilot.settings.config import ConfigError
from commandpilot.settings.devices.store import DevicesFileError

SECTION_LABELS = {"read": "参照系", "read_with_target": "参照系（宛先つき）", "unisonpilot_read.words": "参照系（語）", "change": "変更", "danger": "危険"}


class RulesViewError(Exception):
    """見せられない。``code`` は理由の種類（``change.ChangeError`` と同じ名前）、文は利用者向け。"""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


def rules_dir(paths: ProtectedPaths):  # noqa: ANN201
    return paths.overrides_file.parent if paths.overrides_file is not None else None


def load_base_rules(paths: ProtectedPaths, os_kind: str, overrides: Sequence[RuleOverride] = ()) -> Rules:
    """一覧を読む（``overrides`` は当てるもの。渡さなければ、上書きを当てる前の一覧）。"""
    if os_kind not in SUPPORTED_OS:
        raise RulesViewError("invalid_input", f"この機種の一覧はありません（使えるのは {'・'.join(SUPPORTED_OS)}）")
    try:
        return load_rules(os_kind, user_rules_dir=rules_dir(paths), overrides=overrides)
    except (RuleFormatError, ModuleNotFoundError) as exc:
        raise RulesViewError("rules_error", f"コマンドの分類の一覧を読めません：{exc}") from None


def load_effective(paths: ProtectedPaths) -> guard.Effective:
    try:
        return guard.load_effective(paths)
    except (ConfigError, DevicesFileError) as exc:
        raise RulesViewError("config_error", f"設定ファイルを読めません：{exc}") from None


def rule_row_view(ref: RuleRef) -> dict[str, Any]:
    """開いた行（ファイル・区分・項目・説明・条件・今の分類・元の分類）を返す形。"""
    return {**ref.to_dict(), "section_label": SECTION_LABELS.get(ref.section, ref.section)}


def rule_row(paths: ProtectedPaths, os_kind: str, ident: str) -> dict[str, Any]:
    """機種と識別子から、今の一覧の項目を引き直して返す。無ければ ``RulesViewError(not_found)``。"""
    effective = load_effective(paths)
    active = effective.rule_overrides(os_kind)
    rules = load_base_rules(paths, os_kind, active)
    ref = find_ref(rules, ident, active)
    if ref is None:
        raise RulesViewError("not_found", "その項目は、今の一覧にありません（同梱の一覧が改訂されたか、識別子が違います）")
    return rule_row_view(ref)


def rule_search(paths: ProtectedPaths, os_kind: str, command: str, limit: int = 60) -> dict[str, Any]:
    """コマンド（空なら一覧全体）に当たる項目を探す。コマンドを入れたときは、実際に分類して、当たった項目だけを出す。"""
    effective = load_effective(paths)
    active = effective.rule_overrides(os_kind)
    rules = load_base_rules(paths, os_kind, active)
    text = command.strip()
    if text:
        result = classify(text, rules=rules)
        refs = refs_for_reasons(rules, [reason.entry_id for reason in result.reasons if reason.entry_id], active)
        decision = decide(result)
        return {"os": os_kind, "command": text, "rows": [rule_row_view(ref) for ref in refs[:limit]], "category": result.category.value,
                "category_label": result.category.label, "decision": decision.kind, "decision_label": decision.label, "truncated": False}
    refs = list_refs(rules, active)
    return {"os": os_kind, "command": "", "rows": [rule_row_view(ref) for ref in refs[:limit]], "truncated": len(refs) > limit, "total": len(refs)}


def rule_overrides_state(paths: ProtectedPaths, os_kind: str) -> dict[str, Any]:
    """その機種の上書きの一覧：効いているもの・確かめ待ち（手で書き足した軽くする上書きなど）・使えないもの（対象が見つからない・元の分類が違う）。"""
    effective = load_effective(paths)
    active = effective.rule_overrides(os_kind)
    rules = load_base_rules(paths, os_kind, active)
    applied = {item.ident for item in rules.applied_overrides}
    rows = [
        {"ident": item.ident, "file": item.file, "item": item.item, "original": item.original, "original_label": category_label(item.original),
         "new": item.new, "new_label": category_label(item.new), "weakens": item.weakens,
         "state": "effective" if item.ident in applied else "unusable"}
        for item in active
    ]
    pending = [{"text": row.text(), "ident": row.override.ident, "item": row.override.item, "action": row.action}
               for row in effective.rule_overrides_pending(os_kind)]
    errors = [error.to_dict() for error in (*effective.rules_file_errors, *(e for e in rules.user_errors if e.file == OVERRIDES_LABEL))]
    return {"os": os_kind, "overrides": rows, "pending": pending, "errors": errors, "count": len(applied),
            "weakening_count": sum(1 for item in rules.applied_overrides if item.weakens)}
