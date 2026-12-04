"""``rules check`` の出力を書き出す。表と JSON の形だけを持ち、分類する処理は持たない（REQ-36）。"""

from __future__ import annotations

import json
from collections.abc import Sequence

from commandpilot.cli.render_audit import safe
from commandpilot.safety.classify import Classification, UserRuleError
from commandpilot.safety.classify.decision import decide


def _dump(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _marks_text(result: Classification) -> str:
    return "・".join(mark.label for mark in result.marks) if result.marks else "なし"


def _details(result: Classification, indent: str) -> list[str]:
    lines = []
    if result.shell_changes:
        lines.append(f"{indent}シェルが変わるコマンド: はい（コマンドの終わりは、プロンプトで判定します）")
    if result.opaque:
        lines.append(f"{indent}中身の見えない実行: はい（LLM に聞かず「わからない」にします）")
    if result.danger_words:
        lines.append(f"{indent}危険のコマンド名が後ろにある: {safe('・'.join(result.danger_words))}（LLM に聞かず「わからない」にします）")
    if result.llm_judgment is not None:
        lines.append(f"{indent}LLM の判定: {safe(result.llm_judgment.text())}")
    if result.reasons:
        lines.append(f"{indent}理由:")
        for reason in result.reasons:
            lines.append(f"{indent}  - {safe(reason.text)}  [{safe(reason.source)} / {safe(reason.section)} / {safe(reason.item)}]")
    if result.never_ends_examples:
        lines.append(f"{indent}終わらない形は、回数や時間を付けて打ち直します（例）:")
        for example in result.never_ends_examples:
            lines.append(f"{indent}  {safe(example.before)}  →  {safe(example.after)}")
    lines += _decision(result, indent)
    return lines


def _decision(result: Classification, indent: str) -> list[str]:
    """分類を決めたもの（REQ-84）。パターンのときは、当たった項目の識別子・ファイル・区分も（config rule-override で上書きするときの識別子）。"""
    decision = decide(result)
    lines = [f"{indent}決めたもの: {decision.label}"]
    for pattern in decision.patterns:
        lines.append(f"{indent}  パターン {safe(pattern.ident)}  [{safe(pattern.source)} / {safe(pattern.section)} / {safe(pattern.item)}]")
    return lines


def _decision_json(result: Classification) -> dict[str, object]:
    decision = decide(result)
    return {"kind": decision.kind, "label": decision.label,
            "patterns": [{"ident": pattern.ident, "file": pattern.source, "section": pattern.section, "item": pattern.item} for pattern in decision.patterns]}


def render_overrides(state: dict[str, object]) -> str:
    """``rules overrides`` の表（効いているもの・確かめ待ち・使えないもの・誤り）。"""
    lines = [f"機種: {safe(str(state['os']))}（効いている上書き {state['count']} 件。うち軽くするもの {state['weakening_count']} 件）"]
    for row in state["overrides"]:  # type: ignore[union-attr]
        mark = "効いています" if row["state"] == "effective" else "使えません（対象が見つからない・元の分類が今と違う）"
        lines.append(f"  {safe(row['ident'])}  {safe(row['item'])}（{safe(row['file'])}）: {row['original_label']} → {row['new_label']}  {mark}")
    for row in state["pending"]:  # type: ignore[union-attr]
        lines.append(f"  確かめ待ち（効いていません。config adopt・revert か画面で確かめます）: {safe(row['text'])}")
    for error in state["errors"]:  # type: ignore[union-attr]
        lines.append(f"  誤り: {safe(str(error.get('location') or ''))} {safe(str(error['message']))}".rstrip())
    if len(lines) == 1:
        lines.append("  上書きはありません")
    return "\n".join(lines)


def render_overrides_json(state: dict[str, object]) -> str:
    return _dump(state)


def render_one(result: Classification) -> str:
    lines = [f"コマンド: {safe(result.command)}", f"分類: {result.category.label}", f"印: {_marks_text(result)}"]
    lines += _details(result, "")
    return "\n".join(lines)


def render_file(results: Sequence[tuple[int, Classification]]) -> str:
    if not results:
        return "分類するコマンドがありません（空の行と # で始まる行は飛ばします）"
    blocks = []
    for number, result in results:
        head = f"{number}行目  {result.category.label}  印: {_marks_text(result)}  {safe(result.command)}"
        blocks.append("\n".join([head, *_details(result, "    ")]))
    return "\n".join(blocks)


def render_one_json(result: Classification, errors: Sequence[UserRuleError]) -> str:
    return _dump({**result.to_dict(), "decision": _decision_json(result), "user_rule_errors": [error.to_dict() for error in errors]})


def render_file_json(results: Sequence[tuple[int, Classification]], errors: Sequence[UserRuleError]) -> str:
    return _dump(
        {
            "results": [{"line": number, **result.to_dict(), "decision": _decision_json(result)} for number, result in results],
            "user_rule_errors": [error.to_dict() for error in errors],
        }
    )


def render_user_rule_errors(errors: Sequence[UserRuleError]) -> str:
    """利用者の追加の誤り（標準エラーへ）。そのファイルだけを使わず、既定の一覧は効いたまま。"""
    lines = ["利用者の追加（user-rules）に誤りがあります。誤りのあるファイルは使っていません（既定の一覧は効いています）:"]
    lines += [f"  - {safe(error.text())}" for error in errors]
    return "\n".join(lines)
