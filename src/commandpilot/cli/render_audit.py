"""``audit verify`` と ``audit list`` の出力を書き出す。文と JSON の形だけを持ち、確かめる処理は持たない（REQ-24）。

記録の中の文字（機器の名前など）で端末を操作されないよう、人向けの表示では制御文字を ``\\xNN`` の形で出す。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from commandpilot.cli.render import _dump

if TYPE_CHECKING:  # 型の注釈だけ。監査ログの部品は、このコマンドを使うときだけ読み込む（main.py の _audit）
    from commandpilot.safety.audit import AuditChainResult, AuditEntry

NO_FILE = "監査ログはまだありません"
NO_MATCH = "該当する記録はありません"
_CONTROL = re.compile("[\\x00-\\x1f\\x7f-\\x9f\\u2028\\u2029\\ud800-\\udfff]")  # 対になっていないサロゲートは端末に書けないので逃がす
_REASONS = {
    "unreadable": "読めない行",
    "not_canonical": "書き方が記録と違う。書き換えられた",
    "seq_gap": "番号が続かない。行が消された・入れ替えられた",
    "hash_mismatch": "ハッシュが合わない。書き換えられた",
    "prev_hash_mismatch": "前の行とつながらない",
    "incomplete": "最後の行が途中で終わっている",
}


def safe(text: str) -> str:
    """制御文字を \\xNN（2桁に収まらない文字は \\uNNNN）にする。"""
    return _CONTROL.sub(lambda m: f"\\x{ord(m.group()):02x}" if ord(m.group()) < 0x100 else f"\\u{ord(m.group()):04x}", text)


# ---- verify ----
def render_verify(result: AuditChainResult, path: Path) -> str:
    if result.status == "ok":
        return f"監査ログの鎖は正しく続いています（{result.records} 行）: {safe(str(path))}"
    reason = _REASONS.get(result.broken_kind or "", result.broken_kind or "")
    return f"監査ログの鎖が {result.first_broken_line} 行目で切れています（{reason}）: {safe(str(path))}"


def render_verify_missing(path: Path) -> str:
    return f"{NO_FILE}: {safe(str(path))}"


def render_verify_json(result: AuditChainResult | None, path: Path) -> str:
    """result が None のときは、ファイルが無い。"""
    if result is None:
        return _dump({"path": str(path), "status": "missing", "records": 0, "broken_line": None, "reason": None})
    return _dump({"path": str(path), "status": result.status, "records": result.records,
                  "broken_line": result.first_broken_line, "reason": result.broken_kind})


def render_verify_failed_json(path: Path, message: str) -> str:
    return _dump({"path": str(path), "status": "read_failed", "records": 0, "broken_line": None, "reason": message})


# ---- list ----
def _value(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(safe(str(item)) for item in value) + "]"
    return safe(str(value))


def render_list(entries: Sequence[AuditEntry]) -> str:
    """1件ごとに1行：番号・日時・種類・入口・ユーザー・欄=値。"""
    if not entries:
        return NO_MATCH
    lines = []
    for entry in entries:
        fields = " ".join(f"{safe(name)}={_value(value)}" for name, value in entry.payload.items())
        head = f"{entry.seq}  {safe(entry.at)}  {safe(entry.kind)}  {safe(entry.entrance)}  {safe(entry.os_user)}"
        lines.append(f"{head}  {fields}".rstrip())
    return "\n".join(lines)


def render_list_missing(path: Path) -> str:
    return f"{NO_FILE}: {safe(str(path))}"


def render_list_json(entries: Sequence[AuditEntry], path: Path) -> str:
    """ファイルの1行と同じ形（ハッシュを除く）に、ファイルの行の番号 line を足す。"""
    records = [
        {
            "line": entry.line,
            "seq": str(entry.seq),
            "record_id": entry.record_id,
            "at": entry.at,
            "kind": entry.kind,
            "actor": {"os_user": entry.os_user, "entrance": entry.entrance},
            "task_id": entry.task_id,
            "payload": dict(entry.payload),
        }
        for entry in entries
    ]
    return _dump({"path": str(path), "records": records})


def unreadable_notice(path: Path, lines: Sequence[int]) -> str:
    return "\n".join(f"{safe(str(path))}: {number} 行目が読めません" for number in lines)
