"""最後に画面で保存した値を、監査ログから読む（REQ-25。ADR-0005 決定4）。

- 設定の値：``protected_setting_changed`` の「後の値」。読むのは入口が画面か CLI の行だけ（CLI は、人が TTY で確かめたあとにだけ書く。取り込みと REQ-34。
  TTY でない CLI・AI・pilot_call は、この種類を書けない）。鎖が切れたときは、どちらの記録も信用しない
- 分類の上書き（REQ-84）：``rule_override_changed`` の「後の値」（入口が画面か CLI の行だけ。``protected_setting_changed`` と同じ扱い）
- 機器の置き場所：``device_placed``（入口は画面か CLI の取り込み）と、機器の ``folder`` の ``protected_setting_changed`` のうち、
  新しいほう（行の順で後ろのほう）
- 先に監査ログの鎖を確かめる。**鎖が切れていたら記録を信用せず**、すべて組み込みの初期値を「保存した値」とする（``problem`` に理由）。
  読めないときも同じ
- ``protected_setting_manual_edit_found`` は保存した値ではない。まだ画面で確かめていない「見つけた書き換え」として、
  同じ内容を何度も書かないために覚える（画面で確かめて ``protected_setting_changed`` が書かれたら忘れる）
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from commandpilot.safety.audit import AuditError, read_audit_log, verify_audit_log
from commandpilot.safety.audit.kinds import CLI, GUI
from commandpilot.safety.protected import values
from commandpilot.safety.protected.values import Key, Value

CHAIN_BROKEN_TEXT = "監査ログの鎖が切れているので、画面で保存した記録を信用せず、安全の設定は組み込みの初期値で動きます"
UNREADABLE_TEXT = "監査ログを読めないので、画面で保存した記録を使えず、安全の設定は組み込みの初期値で動きます"


@dataclass(frozen=True)
class SavedState:
    """最後に画面で保存した値の表。記録の無い欄は初期値。"""

    recorded: dict[Key, Value] = field(default_factory=dict)
    problem: str = ""  # 鎖が切れている・読めない（そのとき recorded は空）
    reported: dict[Key, tuple[Value, Value]] = field(default_factory=dict)  # 見つけて記録した書き換え（保存した値, 見つけた値）

    def get(self, place: str, setting: str) -> Value:
        key = values.key_of(place, setting)
        if key in self.recorded:
            return self.recorded[key]
        return values.default_value(place, setting)

    def has(self, place: str, setting: str) -> bool:
        return values.key_of(place, setting) in self.recorded


def read_saved(audit_file: Path | None) -> SavedState:
    """監査ログから、最後に画面で保存した値を読む。ファイルが無ければ記録なし（すべて初期値）。"""
    if audit_file is None:
        return SavedState()
    try:
        chain = verify_audit_log(audit_file)
        if chain.status != "ok":
            return SavedState(problem=CHAIN_BROKEN_TEXT)
        reading = read_audit_log(audit_file)
    except AuditError:
        return SavedState(problem=UNREADABLE_TEXT)
    if reading.unreadable_lines:
        return SavedState(problem=CHAIN_BROKEN_TEXT)
    recorded: dict[Key, Value] = {}
    reported: dict[Key, tuple[Value, Value]] = {}
    for entry in reading.entries:
        payload = entry.payload
        # 入口 CLI は、設定の取り込みを人が TTY で確かめたあとの記録（REQ-32）。ほかの口は CLI から書かない（tests/test_protected_rules.py が見張る）
        if entry.kind == "protected_setting_changed" and entry.entrance in (GUI, CLI):
            key = values.key_of(str(payload.get("place")), str(payload.get("setting")))
            recorded[key] = payload.get("after")
            reported.pop(key, None)
        elif entry.kind == "rule_override_changed" and entry.entrance in (GUI, CLI):  # REQ-84：分類の上書き。「後」を保存した値として読む
            key = values.key_of(str(payload.get("place")), str(payload.get("setting")))
            recorded[key] = payload.get("after")
            reported.pop(key, None)
        elif entry.kind == "device_placed" and entry.entrance in (GUI, CLI):
            key = values.key_of(values.device_place(str(payload.get("device"))), values.D_FOLDER)
            recorded[key] = payload.get("folder")
            reported.pop(key, None)
        elif entry.kind == "protected_setting_manual_edit_found":
            key = values.key_of(str(payload.get("place")), str(payload.get("setting")))
            reported[key] = (payload.get("saved"), payload.get("found"))
    return SavedState(recorded=recorded, reported=reported)
