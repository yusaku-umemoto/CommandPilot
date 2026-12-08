"""監査ログ：フォルダの移動の記録（``folder_moved``）の ``requested_by``（REQ-98）。AI から頼まれたフォルダの移動の記録だけに印（ai）が付く。値はすべて架空。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.safety.audit import AuditError, AuditLog, read_audit_log, verify_audit_log

MOVED = {"old_path": "東京/本社", "new_path": "大阪/本社"}


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "data" / "audit" / "audit.jsonl"


def make(path: Path, entrance: str = "gui") -> AuditLog:
    return AuditLog(path, entrance=entrance)


def test_folder_moved_accepts_the_ai_mark_and_does_not_create_the_field_without_it(path: Path):
    log = make(path)
    plain = log.record("folder_moved", **MOVED)
    assert plain.payload == MOVED and "requested_by" not in plain.payload  # 省けば欄は作らない
    by_ai = log.record("folder_moved", **MOVED, requested_by="ai")
    assert by_ai.payload == {**MOVED, "requested_by": "ai"}
    assert verify_audit_log(path).status == "ok" and verify_audit_log(path).records == 2  # 印のある記録と無い記録が混ざっても、鎖はつながる
    assert [row.payload.get("requested_by") for row in read_audit_log(path).entries] == [None, "ai"]


def test_old_folder_moved_records_without_the_field_still_verify(path: Path):
    log = make(path)
    log.record("folder_moved", **MOVED)
    log.record("device_placed", device="sw-1", folder="東京", source="screen")
    log.record("folder_moved", **MOVED, requested_by="ai")
    first = json.loads(path.read_text("utf-8").splitlines()[0])
    assert "requested_by" not in first["payload"]  # 昔の形のまま
    assert verify_audit_log(path).status == "ok"


@pytest.mark.parametrize("value", [1, ["ai"], True])
def test_the_mark_of_folder_moved_must_be_text_or_null(path: Path, value):
    with pytest.raises(AuditError) as caught:
        make(path).record("folder_moved", **MOVED, requested_by=value)
    assert caught.value.code == "payload_invalid"
    assert not path.exists() or path.read_bytes() == b""


@pytest.mark.parametrize("entrance, ok", [("gui", True), ("cli", True), ("pilot_call", False)])
def test_the_entrances_for_folder_moved_do_not_change_with_the_mark(path: Path, entrance: str, ok: bool):
    if ok:
        assert make(path, entrance).record("folder_moved", **MOVED, requested_by="ai").payload["requested_by"] == "ai"
    else:
        with pytest.raises(AuditError) as caught:
            make(path, entrance).record("folder_moved", **MOVED, requested_by="ai")
        assert caught.value.code == "entrance_not_allowed"


def test_the_mark_is_still_refused_for_kinds_that_do_not_take_it(path: Path):
    fields = {"file": "backup.cpconf", "contents": ["devices", "credentials"], "encrypted": True}
    make(path).record("config_exported", **fields)  # 印が無ければ通る（欄の例は正しい）
    with pytest.raises(AuditError) as caught:
        make(path).record("config_exported", **fields, requested_by="ai")
    assert caught.value.code == "payload_invalid"
