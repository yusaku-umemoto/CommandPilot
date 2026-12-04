"""監査ログの鎖（ConvoyPilot の tests/evidence/test_audit.py のうち、写した部分を JSONL の形に直したもの。REQ-24）。

写し元は SQLite の表に書く作りだったので、保存は追記だけの JSONL（1行1件）に変わった。鎖のハッシュの計算式・正準形・
「書き換え・削除・入れ替えを見つける」「最後の行を消した場合は expect_head で補う」は写し元と同じ。値はすべて架空。
写さなかったもの：トランザクション・巻き戻し・not_in_transaction（SQLite のもの）、answer_sha256 の2件（自由入力の答えの kind が無いため）、
列と JSON の食い違い（表現が1つになったため）。
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from commandpilot.safety.audit import AuditError, AuditLog, audit_head, verify_audit_log

JST = timezone(timedelta(hours=9))
UUID4 = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
FINGERPRINT = "SHA256:" + "A" * 43


class FakeClock:
    def __init__(self) -> None:
        self.moment = datetime(2026, 11, 1, 10, 0, 0, tzinfo=JST)

    def __call__(self) -> datetime:
        return self.moment

    def advance(self, seconds: float) -> None:
        self.moment += timedelta(seconds=seconds)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "data" / "audit" / "audit.jsonl"


@pytest.fixture
def gui(path: Path, clock: FakeClock) -> AuditLog:
    return AuditLog(path, entrance="gui", now=clock, os_user=lambda: "tester")


def _expected_hash(prev_hash: str, record: dict) -> tuple[str, str]:
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return canonical, hashlib.sha256(prev_hash.encode("ascii") + canonical.encode("utf-8")).hexdigest()


def _write_records(log: AuditLog, clock: FakeClock, n: int = 5) -> list:
    records = []
    for i in range(n):
        records.append(log.record("host_key_accepted", target=f"192.0.2.{i + 1}:22", key_type="ssh-ed25519",
                                  fingerprint=FINGERPRINT, device=f"sw-{i + 1}"))
        clock.advance(1.5)
    return records


def _lines(path: Path) -> list[str]:
    return path.read_bytes().decode("utf-8").split("\n")[:-1]


def _put(path: Path, lines: list[str]) -> None:
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


def test_chain_follows_the_formula(gui, clock, path):
    # source は REQ-32（設定の取り込みで足した記録）で足した、省ける欄。書かなくても行の形をそろえるため null で持つ
    payload = {"target": "192.0.2.1:22", "key_type": "ssh-ed25519", "fingerprint": FINGERPRINT, "device": None, "source": None}
    first = gui.record("host_key_accepted", target="192.0.2.1:22", key_type="ssh-ed25519", fingerprint=FINGERPRINT)
    clock.advance(0.25)
    second = gui.record("host_key_accepted", target="192.0.2.1:22", key_type="ssh-ed25519", fingerprint=FINGERPRINT,
                        task_id="7b1e4f0a-2c3d-4e5f-8a9b-0c1d2e3f4a5b")

    record1 = {
        "seq": "1",
        "record_id": first.record_id,
        "at": "2026-11-01T10:00:00.000+09:00",
        "kind": "host_key_accepted",
        "actor": {"os_user": "tester", "entrance": "gui"},
        "task_id": None,
        "payload": payload,
    }
    canonical1, hash1 = _expected_hash("0" * 64, record1)
    assert UUID4.match(first.record_id)
    assert first.seq == 1
    assert first.prev_hash == "0" * 64
    assert first.record_json == canonical1
    assert '"task_id":null' in first.record_json
    assert first.hash == hash1

    record2 = {
        "seq": "2",
        "record_id": second.record_id,
        "at": "2026-11-01T10:00:00.250+09:00",
        "kind": "host_key_accepted",
        "actor": {"os_user": "tester", "entrance": "gui"},
        "task_id": "7b1e4f0a-2c3d-4e5f-8a9b-0c1d2e3f4a5b",
        "payload": payload,
    }
    canonical2, hash2 = _expected_hash(hash1, record2)
    assert second.seq == 2
    assert second.prev_hash == hash1
    assert second.record_json == canonical2
    assert second.hash == hash2

    # ファイルには、記録の正準形の項目に prev_hash と hash を足した1行が、そのまま書かれている
    lines = _lines(path)
    assert len(lines) == 2
    assert json.loads(lines[0]) == {**record1, "prev_hash": "0" * 64, "hash": hash1}
    assert json.loads(lines[1]) == {**record2, "prev_hash": hash1, "hash": hash2}
    assert lines[0] == first.line and lines[1] == second.line


def test_list_values_are_kept_in_payload(gui, path):
    record = gui.record("protected_setting_changed", place="config.toml", setting="llm_profiles",
                        before=("a", "b"), after=["a"])
    assert record.payload["before"] == ["a", "b"]
    assert '"before":["a","b"]' in record.record_json
    assert verify_audit_log(path).status == "ok"


def test_audit_head(gui, clock, path):
    assert audit_head(path) is None
    records = _write_records(gui, clock, 3)
    head = audit_head(path)
    assert (head.seq, head.hash) == (3, records[-1].hash)


def test_verify_ok_and_expect_head(gui, clock, path):
    records = _write_records(gui, clock)
    result = verify_audit_log(path)
    assert (result.status, result.records, result.first_broken_line, result.broken_kind, result.expect_found) == (
        "ok", 5, None, None, None,
    )
    assert verify_audit_log(path, expect_head="sha256:" + records[2].hash).expect_found is True
    assert verify_audit_log(path, expect_head=records[4].hash).expect_found is True
    assert verify_audit_log(path, expect_head="sha256:" + "f" * 64).expect_found is False


def test_verify_empty_chain(path):
    assert verify_audit_log(path).status == "ok"  # ファイルが無い
    path.parent.mkdir(parents=True)
    path.write_bytes(b"")
    result = verify_audit_log(path)
    assert (result.status, result.records, result.first_broken_line) == ("ok", 0, None)


@pytest.fixture
def tampered(gui, clock, path):
    """監査ログを5行書いたファイル（行を書き換えて試す）と、書いた記録を返す。"""
    return path, _write_records(gui, clock)


def test_line_rewrite_is_hash_mismatch(tampered):
    path, records = tampered
    lines = _lines(path)
    lines[3] = lines[3].replace("sw-4", "sw-9")  # 値を1つ書き換える
    _put(path, lines)
    result = verify_audit_log(path, expect_head="sha256:" + "e" * 64)
    assert (result.status, result.first_broken_line, result.broken_kind) == ("broken", 4, "hash_mismatch")
    assert result.expect_found is False
    assert result.records == 5


def test_rewrite_with_the_hash_recomputed_is_prev_hash_mismatch_on_the_next_line(tampered):
    """書き換えた行の hash も計算し直されると、その行は合う。次の行の prev_hash とつながらない。"""
    path, _ = tampered
    lines = _lines(path)
    obj = json.loads(lines[1])
    obj["payload"]["device"] = "sw-x"
    record = {k: v for k, v in obj.items() if k not in ("prev_hash", "hash")}
    canonical, digest = _expected_hash(obj["prev_hash"], record)
    obj["hash"] = digest
    lines[1] = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    _put(path, lines)
    result = verify_audit_log(path)
    assert (result.status, result.first_broken_line, result.broken_kind) == ("broken", 3, "prev_hash_mismatch")


def test_deleted_line_is_seq_gap(tampered):
    path, _ = tampered
    lines = _lines(path)
    del lines[2]
    _put(path, lines)
    result = verify_audit_log(path)
    assert (result.status, result.first_broken_line, result.broken_kind) == ("broken", 3, "seq_gap")
    assert result.records == 4


def test_swapped_lines_are_detected(tampered):
    path, _ = tampered
    lines = _lines(path)
    lines[1], lines[2] = lines[2], lines[1]
    _put(path, lines)
    result = verify_audit_log(path)
    assert result.status == "broken"
    assert result.first_broken_line == 2
    assert result.broken_kind in ("seq_gap", "prev_hash_mismatch", "hash_mismatch")


def test_rejected_record_is_not_written(path, clock):
    cli = AuditLog(path, entrance="pilot_call", now=clock, os_user=lambda: "tester")
    with pytest.raises(AuditError) as caught:  # フォルダを移した記録は画面と CLI だけ（REQ-30・REQ-34）。シリーズの他のソフト（pilot_call）の入口からは書けない
        cli.record("folder_moved", old_path="東京/本社", new_path="大阪/本社")
    assert caught.value.code == "entrance_not_allowed"
    assert not path.exists()
